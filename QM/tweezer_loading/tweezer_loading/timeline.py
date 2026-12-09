"""Sweep-ready chronological 8-stage mScript timeline builder and QUA emitter."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from qm.qua import (
    align,
    amp,
    assign,
    declare,
    fixed,
    play,
    ramp_to_zero,
    update_frequency,
    wait,
    wait_for_trigger,
)

from tweezer_loading.config import (
    ALL_ELEMENTS,
    CONFIG_ELEMENTS,
    DC_CHANNEL_NAMES,
    DIGITAL_CHANNEL_NAMES,
    LATTICE_ARM_CHANNELS,
    MIN_PULSE_CC,
    NS_PER_CC,
    RAMP_TO_ZERO_WALL_CC,
    RF_CHANNEL_NAMES,
    STATIC_DC_CHANNELS,
    STICKY_CHANNELS,
    SWEEPABLE_TIMINGS,
    LatticeMoveConfig,
    TimingsConfig,
    TweezerLoadingSettings,
    ms_to_cc,
)

MAX_SLICE_CC = 16_000_000  # Keep compile-time literal slices below 24-bit (~67.1 ms)
SegmentKind = Literal["off", "on", "ramp_up", "ramp_down", "chirp_up", "dev_hold", "chirp_down"]
# Analog elements that the per-shot timeline drives (RF + non-static DC), each with an amp() register.
TIMELINE_ANALOG: tuple[str, ...] = RF_CHANNEL_NAMES + tuple(
    n for n in DC_CHANNEL_NAMES if n not in STATIC_DC_CHANNELS
)
TIMELINE_STICKY: tuple[str, ...] = tuple(n for n in TIMELINE_ANALOG if n in STICKY_CHANNELS)


def build_schedule(
    settings: TweezerLoadingSettings,
    *,
    sweep_timings: tuple[str, ...] = SWEEPABLE_TIMINGS,
) -> SequenceSchedule:
    """Build the 8-stage schedule chronologically matching docs/tweezerloading.mScript.

    Mirrors Configurations/YbTests/tweezerloading.mScript in Chimera with the QM channel model:
    AOM DAC+TTL pairs become one RF output (amplitude + on/off), latmove1/2 triggers become a
    frequency chirp on the two lattice-arm RF outputs, and aod517/galvos are plain DC outputs.
    bias1/bias2/biasz are static DC (set once per job), so they do not appear here.
    """
    settings.validate()
    tl = _TimelineBuilder(settings.timings, sweep_timings=sweep_timings)

    # 1. Initial settings (0 -> 101 ms)
    tl.wait("init_delay_ms")
    tl.on("blue2dmot", "nrshutter", "aod517", "blueimg", "blueswitch", *LATTICE_ARM_CHANNELS)
    tl.ramp_up("galvo1", "galvo_ramp_ms")
    tl.ramp_up("galvo2", "galvo_ramp_ms")
    tl.wait("settle_ms")

    # 2. MOT load (101 -> 102 + L ms)
    tl.on("pushbeam", "greenmot", "blue3dmot", "nrlattice")
    tl.wait("coreshellloadtime_ms")
    tl.off("aod517")
    tl.wait("post_load_gap_ms")
    tl.off("pushbeam", "blue3dmot", "nrlattice")

    # 3. Cooling and lattice overlap (102 + L -> 102 + L + C + O ms)
    tl.wait("cooltime_ms")
    tl.on("nrlattice")
    tl.wait("overlaptime_ms")

    # 4. MOT release and lattice move (-> 146.001 + L + C + O ms)
    tl.off("greenmot")
    tl.wait("release_to_move_ms")
    tl.on("scopetrigger")
    tl.lattice_move(settings.lattice_move)
    tl.wait("lattice_move_ms")

    # 5. Transfer from lattice to tweezer, green cooling during hold (-> 150.001 + K + H ms)
    tl.ramp_up("aod517", "tweezerramptime_ms")
    tl.ramp_down("nrlattice", "tweezerramptime_ms")
    tl.wait("tweezerramptime_ms")
    tl.on("greencool")
    tl.wait("post_transfer_hold_ms")
    tl.off("nrlattice", "nrshutter")
    tl.wait("hold_time_ms")
    tl.off("greencool")

    # 6. First image, in trap: aod517 stays on until the image ends (-> 254.001 + K + H + I ms)
    tl.on("pixis_trg", "mako2", "blueimgshutter")
    tl.off("blueimg", "blueswitch")
    tl.wait("shutter_open_ms")
    tl.on("blueimg", "blueswitch", "imagepulse")
    tl.off("scopetrigger")
    tl.wait("blueimgtime_ms")
    tl.off("blueimg", "blueswitch", "imagepulse", "mako2", "pixis_trg", "blueimgshutter", "aod517")
    tl.wait("post_img_gap_ms")
    tl.wait("camera_readout_ms")

    # 7. Second (background) image, in trap (-> 266.001 + K + 2H + 2I ms)
    tl.ramp_up("aod517", "bg_tweezer_ramp_ms")
    tl.wait("bg_pre_hold_ms")
    tl.wait("hold_time_ms")
    tl.on("pixis_trg", "mako2", "blueimgshutter")
    tl.wait("shutter_open_ms")
    tl.on("blueimg", "blueswitch", "imagepulse")
    tl.wait("blueimgtime_ms")
    tl.off("blueimg", "blueswitch", "imagepulse", "mako2", "pixis_trg", "blueimgshutter", "aod517")

    # 8. Reset (-> 308.001 + K + 2H + 2I ms)
    tl.wait("post_img_gap_ms")
    tl.on("blueimg", "blueswitch")
    tl.ramp_down("galvo1", "galvo_ramp_ms")
    tl.ramp_down("galvo2", "galvo_ramp_ms")
    tl.wait("reset_wait_ms")
    tl.on("nrshutter")
    tl.wait("end_pad_ms")

    return tl.finish()


# --------------------------------------------------------------------------- #
# Symbolic linear clock-cycle expressions & schedule types
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class DurationExpr:
    """Linear clock-cycle expression: ``const_cc + sum(coeff * timing_key)``."""

    const_cc: int = 0
    terms: tuple[tuple[str, int], ...] = ()

    @classmethod
    def const(cls, cc: int) -> DurationExpr:
        return cls(const_cc=int(cc))

    @classmethod
    def var(cls, name: str) -> DurationExpr:
        return cls(const_cc=0, terms=((name, 1),))

    @property
    def is_const(self) -> bool:
        return len(self.terms) == 0

    def __add__(self, other: DurationExpr) -> DurationExpr:
        merged: dict[str, int] = dict(self.terms)
        for k, v in other.terms:
            merged[k] = merged.get(k, 0) + v
        clean = tuple((k, v) for k, v in merged.items() if v != 0)
        return DurationExpr(self.const_cc + other.const_cc, clean)

    def __sub__(self, other: DurationExpr) -> DurationExpr:
        merged: dict[str, int] = dict(self.terms)
        for k, v in other.terms:
            merged[k] = merged.get(k, 0) - v
        clean = tuple((k, v) for k, v in merged.items() if v != 0)
        return DurationExpr(self.const_cc - other.const_cc, clean)

    def sub_cc(self, cc: int) -> DurationExpr:
        return DurationExpr(self.const_cc - int(cc), self.terms)

    def eval_cc(self, timings: TimingsConfig) -> int:
        total = self.const_cc
        for k, coeff in self.terms:
            total += coeff * ms_to_cc(getattr(timings, k), field_name=k, allow_zero=True)
        return total

    def to_qua(self, timings_cc: Mapping[str, Any]) -> Any:
        if self.is_const:
            return self.const_cc
        pos = [(k, c) for k, c in self.terms if c > 0]
        neg = [(k, -c) for k, c in self.terms if c < 0]
        acc: Any = None
        for k, c in pos:
            term = timings_cc[k] if c == 1 else c * timings_cc[k]
            acc = term if acc is None else acc + term
        if acc is None:
            acc = self.const_cc
        elif self.const_cc > 0:
            acc = acc + self.const_cc
        elif self.const_cc < 0:
            acc = acc - (-self.const_cc)
        for k, c in neg:
            term = timings_cc[k] if c == 1 else c * timings_cc[k]
            acc = acc - term
        return acc


@dataclass(frozen=True)
class ChannelSegment:
    """One contiguous state interval on a single QUA element."""

    kind: SegmentKind
    start: DurationExpr
    end: DurationExpr

    @property
    def duration(self) -> DurationExpr:
        return self.end - self.start

    def start_cc(self, timings: TimingsConfig) -> int:
        return self.start.eval_cc(timings)

    def end_cc(self, timings: TimingsConfig) -> int:
        return self.end.eval_cc(timings)

    def duration_cc(self, timings: TimingsConfig) -> int:
        return self.duration.eval_cc(timings)


@dataclass(frozen=True)
class SequenceSchedule:
    """Symbolic 8-stage schedule across every per-shot OPX element."""

    total: DurationExpr
    channels: dict[str, tuple[ChannelSegment, ...]]
    sweep_timings: tuple[str, ...]
    default_timings: TimingsConfig

    def total_cc(self, timings: TimingsConfig | None = None) -> int:
        return self.total.eval_cc(timings or self.default_timings)

    def total_ms(self, timings: TimingsConfig | None = None) -> float:
        return (self.total_cc(timings) * NS_PER_CC) / 1_000_000.0


class _TimelineBuilder:
    """Records mScript-style cursor commands into symbolic ChannelSegment tuples."""

    def __init__(self, timings: TimingsConfig, *, sweep_timings: tuple[str, ...]) -> None:
        self._timings = timings
        self._sweep_set = frozenset(sweep_timings)
        self._sweep_timings = tuple(sweep_timings)
        for k in sweep_timings:
            if not hasattr(timings, k):
                raise ValueError(f"Unknown timing field in sweep_timings: {k!r}")
        self.cursor = DurationExpr.const(0)
        self._state: dict[str, SegmentKind] = {el: "off" for el in ALL_ELEMENTS}
        self._since: dict[str, DurationExpr] = {el: self.cursor for el in ALL_ELEMENTS}
        self._ramp_end: dict[str, DurationExpr | None] = {el: None for el in ALL_ELEMENTS}
        self._segs: dict[str, list[ChannelSegment]] = {el: [] for el in ALL_ELEMENTS}

    def _step_expr(self, timing_field: str) -> DurationExpr:
        cc = ms_to_cc(getattr(self._timings, timing_field), field_name=timing_field)
        return DurationExpr.var(timing_field) if timing_field in self._sweep_set else DurationExpr.const(cc)

    def wait(self, timing_field: str) -> None:
        self.cursor = self.cursor + self._step_expr(timing_field)

    def on(self, *channels: str) -> None:
        for ch in channels:
            self._set_state(ch, "on")

    def off(self, *channels: str) -> None:
        for ch in channels:
            self._set_state(ch, "off")

    def ramp_up(self, channel: str, timing_field: str) -> None:
        self._start_ramp(channel, "ramp_up", timing_field)

    def ramp_down(self, channel: str, timing_field: str) -> None:
        self._start_ramp(channel, "ramp_down", timing_field)

    def lattice_move(self, move: LatticeMoveConfig) -> None:
        """Split the (on) lattice-arm segments into chirp out / hold at deviation / chirp back.

        Durations are compile-time constants (not sweepable). The caller must then wait at least
        ``move.total_cc()`` before touching the arms again (enforced by settings validation).
        """
        t0 = self.cursor + DurationExpr.const(move.start_offset_cc())
        t1 = t0 + DurationExpr.const(move.rise_cc())
        t2 = t1 + DurationExpr.const(move.flat_cc())
        t3 = t2 + DurationExpr.const(move.rise_cc())
        for arm in LATTICE_ARM_CHANNELS:
            self._flush_ramp(arm, self.cursor)
            if self._state[arm] != "on":
                raise ValueError(f"{arm} must be on before the lattice move")
            self._append(arm, ChannelSegment("on", self._since[arm], t0))
            self._append(arm, ChannelSegment("chirp_up", t0, t1))
            self._append(arm, ChannelSegment("dev_hold", t1, t2))
            self._append(arm, ChannelSegment("chirp_down", t2, t3))
            self._since[arm] = t3

    def finish(self) -> SequenceSchedule:
        for ch in ALL_ELEMENTS:
            self._flush_ramp(ch, self.cursor)
            self._append(ch, ChannelSegment(self._state[ch], self._since[ch], self.cursor))
        return SequenceSchedule(
            total=self.cursor,
            channels={ch: tuple(self._segs[ch]) for ch in ALL_ELEMENTS},
            sweep_timings=self._sweep_timings,
            default_timings=self._timings,
        )

    def _append(self, ch: str, seg: ChannelSegment) -> None:
        if seg.duration.eval_cc(self._timings) <= 0:
            return
        buf = self._segs[ch]
        if buf and buf[-1].kind == seg.kind and buf[-1].end == seg.start:
            buf[-1] = ChannelSegment(seg.kind, buf[-1].start, seg.end)
        else:
            buf.append(seg)

    def _flush_ramp(self, ch: str, up_to: DurationExpr) -> None:
        end = self._ramp_end[ch]
        if end is not None and end.eval_cc(self._timings) <= up_to.eval_cc(self._timings):
            self._append(ch, ChannelSegment(self._state[ch], self._since[ch], end))
            self._state[ch] = "on" if self._state[ch] == "ramp_up" else "off"
            self._since[ch] = end
            self._ramp_end[ch] = None

    def _set_state(self, ch: str, target: Literal["on", "off"]) -> None:
        self._flush_ramp(ch, self.cursor)
        if self._ramp_end[ch] is not None:
            raise ValueError(f"{ch}: state change interrupts active ramp")
        if self._state[ch] != target:
            self._append(ch, ChannelSegment(self._state[ch], self._since[ch], self.cursor))
            self._state[ch] = target
            self._since[ch] = self.cursor

    def _start_ramp(self, ch: str, kind: Literal["ramp_up", "ramp_down"], timing_field: str) -> None:
        dur = self._step_expr(timing_field)
        self._flush_ramp(ch, self.cursor)
        self._append(ch, ChannelSegment(self._state[ch], self._since[ch], self.cursor))
        self._state[ch] = kind
        self._since[ch] = self.cursor
        self._ramp_end[ch] = self.cursor + dur


# --------------------------------------------------------------------------- #
# Unified ShotParams QUA register struct & zero-inline-ALU emitter
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class _PlannedOp:
    op: Literal["wait", "on", "stamp", "r2z", "ramp_up", "ramp_down", "chirp_up", "dev_hold", "chirp_down"]
    dur: DurationExpr
    stamp: bool = False


def _plan_channel_ops(
    element: str,
    segments: tuple[ChannelSegment, ...],
    settings: TweezerLoadingSettings,
    *,
    with_ts: bool,
) -> list[_PlannedOp]:
    """Lower symbolic segments for one element into concrete QUA operations."""
    ops: list[_PlannedOp] = []
    if element not in STICKY_CHANNELS:
        for seg in segments:
            if seg.duration.eval_cc(settings.timings) < MIN_PULSE_CC:
                raise ValueError(f"{element} segment ({seg.kind}) < {MIN_PULSE_CC} cc")
            op = "wait" if seg.kind == "off" else seg.kind
            ops.append(_PlannedOp(op, seg.duration, stamp=with_ts and seg.kind != "off"))
        return ops

    active = False
    comp_cc = int(settings.arb_ramp_comp_cc)
    for idx, seg in enumerate(segments):
        next_is_ramp = idx + 1 < len(segments) and segments[idx + 1].kind in {"ramp_up", "ramp_down"}
        dur = seg.duration.sub_cc(comp_cc) if next_is_ramp and comp_cc else seg.duration
        if dur.eval_cc(settings.timings) < MIN_PULSE_CC:
            raise ValueError(f"{element} segment {idx} ({seg.kind}) < {MIN_PULSE_CC} cc")

        if seg.kind == "off":
            if active:
                ops.append(_PlannedOp("r2z", DurationExpr.const(MIN_PULSE_CC)))
                used = RAMP_TO_ZERO_WALL_CC
                if with_ts:
                    ops.append(_PlannedOp("stamp", DurationExpr.const(MIN_PULSE_CC), stamp=True))
                    used += MIN_PULSE_CC
                rem = dur.sub_cc(used)
                if rem.eval_cc(settings.timings) > 0:
                    ops.append(_PlannedOp("wait", rem))
                active = False
            else:
                ops.append(_PlannedOp("wait", dur))
        elif seg.kind == "on":
            if not active:
                ops.append(_PlannedOp("on", DurationExpr.const(MIN_PULSE_CC), stamp=with_ts))
                ops.append(_PlannedOp("wait", dur.sub_cc(MIN_PULSE_CC)))
                active = True
            elif with_ts:
                ops.append(_PlannedOp("stamp", DurationExpr.const(MIN_PULSE_CC), stamp=True))
                ops.append(_PlannedOp("wait", dur.sub_cc(MIN_PULSE_CC)))
            else:
                ops.append(_PlannedOp("wait", dur))
        else:
            ops.append(_PlannedOp(seg.kind, dur, stamp=with_ts))
            active = True
    return ops


def _split_expr_for_qua(expr: DurationExpr) -> tuple[int, list[str], DurationExpr | None]:
    """Split a DurationExpr into (compile_const_cc, single_var_keys, residual_expr).

    Keeping each runtime wait/play <= 67.1 ms avoids 24-bit duration wraparound on OPX1000,
    and emitting compile-time constant chunks first hides runtime register dispatch latency.
    """
    if expr.is_const:
        return expr.const_cc, [], None
    has_neg = expr.const_cc < 0 or any(c < 0 for _, c in expr.terms)
    if has_neg:
        # e.g. cooltime_ms - 8 cc or bg_pre_hold_ms + hold_time_ms - bg_tweezer_ramp_ms (< 67.1 ms)
        return 0, [], expr
    var_keys: list[str] = []
    for k, coeff in expr.terms:
        var_keys.extend([k] * coeff)
    return expr.const_cc, var_keys, None


def _needs_scratch_reg(expr: DurationExpr) -> bool:
    _, _, residual = _split_expr_for_qua(expr)
    return residual is not None


@dataclass(frozen=True)
class ShotParams:
    """QUA registers for sweeping timings, RF amplitudes, and RF frequencies in one job."""

    timings_cc: dict[str, Any]
    amp_scale: dict[str, Any]
    rf_freq_hz: dict[str, Any]
    down_scale: dict[str, Any]
    arm_dev_freq_hz: dict[str, Any]
    seg_dur_cc: dict[DurationExpr, Any]

    def set_amp_v(self, channel: str, volts_expr: Any, settings: TweezerLoadingSettings) -> None:
        """Assign ``channel`` RF amplitude / DC level in volts (Python float or QUA fixed expression)."""
        inv_ceiling = 1.0 / settings.analog_max_v(channel)
        assign(self.amp_scale[channel], volts_expr * inv_ceiling)

    def resolve_dur(self, expr: DurationExpr) -> Any:
        if expr.is_const:
            return expr.const_cc
        if not _needs_scratch_reg(expr):
            return self.timings_cc[expr.terms[0][0]]
        return self.seg_dur_cc[expr]


def declare_shot_params(
    settings: TweezerLoadingSettings,
    schedule: SequenceSchedule,
    *,
    enable_timestamp_stream: bool = False,
) -> ShotParams:
    """Declare QUA registers initialized from ``settings`` JSON defaults."""
    timings_cc = {
        k: declare(int, value=ms_to_cc(getattr(settings.timings, k), field_name=k))
        for k in schedule.sweep_timings
    }
    amp_scale = {name: declare(fixed, value=settings.analog_scale(name)) for name in TIMELINE_ANALOG}
    rf_freq_hz = {
        name: declare(int, value=int(settings.rf_channels[name].frequency_hz))
        for name in RF_CHANNEL_NAMES
    }
    seg_dur_cc: dict[DurationExpr, Any] = {}
    for el in ALL_ELEMENTS:
        for op in _plan_channel_ops(el, schedule.channels[el], settings, with_ts=enable_timestamp_stream):
            if _needs_scratch_reg(op.dur) and op.dur not in seg_dur_cc:
                seg_dur_cc[op.dur] = declare(int)
    return ShotParams(
        timings_cc=timings_cc,
        amp_scale=amp_scale,
        rf_freq_hz=rf_freq_hz,
        down_scale={name: declare(fixed) for name in TIMELINE_STICKY},
        arm_dev_freq_hz={name: declare(int) for name in LATTICE_ARM_CHANNELS},
        seg_dur_cc=seg_dur_cc,
    )


def _chunk_cc(total_cc: int) -> list[int]:
    if total_cc <= 0:
        return []
    chunks: list[int] = []
    rem = total_cc
    while rem > MAX_SLICE_CC:
        step = rem // 2 if rem - MAX_SLICE_CC < MIN_PULSE_CC else MAX_SLICE_CC
        chunks.append(step)
        rem -= step
    chunks.append(rem)
    return chunks


def _split_const_slots(const_cc: int, n_vars: int) -> list[int]:
    """Split ``const_cc`` across ``n_vars + 1`` interleaving slots (>= MIN_PULSE_CC each)."""
    if const_cc <= 0:
        return []
    n_slots = min(n_vars + 1, const_cc // MIN_PULSE_CC)
    if n_slots <= 1:
        return [const_cc]
    base, rem = divmod(const_cc, n_slots)
    return [base + (1 if i < rem else 0) for i in range(n_slots)]


def _emit_wait_expr(element: str, expr: DurationExpr, params: ShotParams) -> None:
    const_cc, var_keys, residual = _split_expr_for_qua(expr)
    if residual is not None:
        wait(params.seg_dur_cc[residual], element)
        return
    if not var_keys:
        for chunk in _chunk_cc(const_cc):
            wait(chunk, element)
        return
    slots = _split_const_slots(const_cc, len(var_keys))
    for i, k in enumerate(var_keys):
        if i < len(slots):
            for chunk in _chunk_cc(slots[i]):
                wait(chunk, element)
        wait(params.timings_cc[k], element)
    if len(slots) > len(var_keys):
        for chunk in _chunk_cc(slots[-1]):
            wait(chunk, element)


def _emit_play_expr(
    pulse_expr: Any,
    element: str,
    expr: DurationExpr,
    params: ShotParams,
    ts_stream: str | None,
) -> None:
    const_cc, var_keys, residual = _split_expr_for_qua(expr)
    if residual is not None:
        play(pulse_expr, element, duration=params.seg_dur_cc[residual], timestamp_stream=ts_stream)
        return
    stamped = False
    if not var_keys:
        for chunk in _chunk_cc(const_cc):
            play(pulse_expr, element, duration=chunk, timestamp_stream=ts_stream if not stamped else None)
            stamped = True
        return
    slots = _split_const_slots(const_cc, len(var_keys))
    for i, k in enumerate(var_keys):
        if i < len(slots):
            for chunk in _chunk_cc(slots[i]):
                play(pulse_expr, element, duration=chunk, timestamp_stream=ts_stream if not stamped else None)
                stamped = True
        play(pulse_expr, element, duration=params.timings_cc[k], timestamp_stream=ts_stream if not stamped else None)
        stamped = True
    if len(slots) > len(var_keys):
        for chunk in _chunk_cc(slots[-1]):
            play(pulse_expr, element, duration=chunk, timestamp_stream=ts_stream if not stamped else None)
            stamped = True


def emit_shot_qua(
    settings: TweezerLoadingSettings,
    schedule: SequenceSchedule,
    params: ShotParams,
    *,
    enable_timestamp_stream: bool = False,
) -> None:
    """Emit one full shot with pre-align parameter evaluation and +0 cc shot execution."""
    dev_hz = int(settings.lattice_move.chirp_rate_mhz_per_ns * settings.lattice_move.rise_cc() * NS_PER_CC // 1000)
    for name in RF_CHANNEL_NAMES:
        update_frequency(name, params.rf_freq_hz[name])
    for name in TIMELINE_STICKY:
        assign(params.down_scale[name], -params.amp_scale[name])
    assign(params.arm_dev_freq_hz["latarm_pos"], params.rf_freq_hz["latarm_pos"] + dev_hz)
    assign(params.arm_dev_freq_hz["latarm_neg"], params.rf_freq_hz["latarm_neg"] - dev_hz)
    for expr, reg in params.seg_dur_cc.items():
        assign(reg, expr.to_qua(params.timings_cc))

    align(*ALL_ELEMENTS)
    if settings.sync.enabled:
        wait_for_trigger(DIGITAL_CHANNEL_NAMES[0])
        align(*ALL_ELEMENTS)

    rate = int(settings.lattice_move.chirp_rate_mhz_per_ns)
    arm_sign = {"latarm_pos": 1, "latarm_neg": -1}
    for name in ALL_ELEMENTS:
        ts_base = f"ts_{name}" if enable_timestamp_stream else None
        is_analog = name in TIMELINE_ANALOG
        for op in _plan_channel_ops(name, schedule.channels[name], settings, with_ts=enable_timestamp_stream):
            ts = ts_base if op.stamp else None
            if op.op == "wait":
                _emit_wait_expr(name, op.dur, params)
            elif op.op == "r2z":
                ramp_to_zero(name, MIN_PULSE_CC)
            elif op.op == "stamp":
                play("stamp", name, duration=MIN_PULSE_CC, timestamp_stream=ts)
            elif op.op in ("on", "dev_hold"):
                pulse = "on" * amp(params.amp_scale[name]) if is_analog else "on"
                _emit_play_expr(pulse, name, op.dur, params, ts)
            elif op.op == "ramp_up":
                play("ramp_arb" * amp(params.amp_scale[name]), name, duration=params.resolve_dur(op.dur), timestamp_stream=ts)
            elif op.op == "ramp_down":
                play("ramp_arb" * amp(params.down_scale[name]), name, duration=params.resolve_dur(op.dur), timestamp_stream=ts)
            elif op.op in ("chirp_up", "chirp_down"):
                # Linear chirp away from (up) or back to (down) the arm's center frequency. The NCO
                # frequency reverts after a chirped play, so the new hold frequency is set with
                # keep_phase=True to keep the RF phase continuous (verify on a scope!).
                sign = arm_sign[name] * (1 if op.op == "chirp_up" else -1)
                play(
                    "on" * amp(params.amp_scale[name]),
                    name,
                    duration=params.resolve_dur(op.dur),
                    chirp=(sign * rate, "mHz/nsec"),
                    timestamp_stream=ts,
                )
                target = params.arm_dev_freq_hz[name] if op.op == "chirp_up" else params.rf_freq_hz[name]
                update_frequency(name, target, keep_phase=True)

    align(*ALL_ELEMENTS)


def emit_cleanup_qua() -> None:
    """Safely return every sticky output (sticky RF + all DC, static included) to 0 V."""
    align(*CONFIG_ELEMENTS)
    for name in sorted(STICKY_CHANNELS):
        ramp_to_zero(name, MIN_PULSE_CC)
    align(*CONFIG_ELEMENTS)


def emit_static_dc_qua(settings: TweezerLoadingSettings) -> None:
    """Set the static DC channels (bias coils) once; sticky outputs then hold them for the job.

    Call only right after ``emit_cleanup_qua()`` (sticky plays add to the held level).
    """
    for name in sorted(STATIC_DC_CHANNELS):
        scale = settings.dc_channels[name].scale
        if scale != 0.0:
            play("on" * amp(scale), name, duration=MIN_PULSE_CC)
    align(*CONFIG_ELEMENTS)
