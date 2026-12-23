"""Compile a Chimera shot (all variations) into ONE QUA program with the sweep inside it.

Strategy ("the QM way"): the structure of the shot (which operation happens on which channel, in
which order) must be the same for every variation. Everything numeric - segment durations,
amplitude scales, frequencies, chirp rates - is pre-computed on the host for every variation.
Quantities that are the same in every variation become compile-time literals; the others become
QUA registers loaded from a per-variation QUA array at the start of each variation. The QUA program
therefore does no arithmetic inside a shot, and one compile covers the whole scan.

Every shot starts from the static state: channels the script never touches keep their static
values. Sticky outputs (rf_sticky / dc) are reset with ramp_to_zero and set to their static level
before each shot (outside the timed region), so no fixed-point error accumulates between shots.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any

from chimera_qm.hardware import (
    MAX_SLICE_CC,
    MIN_PULSE_CC,
    NS_PER_CC,
    RAMP_BASE_CC,
    Channel,
    Hardware,
)
from chimera_qm.shot import FREQ_OPS, RAMP_OPS, Command, Shot, mhz_to_hz, ms_to_cc
from chimera_qm.static import StaticState

SET_CC = MIN_PULSE_CC  # a sticky level step occupies one 4-cc pulse
CHIRP_UNITS = "mHz/nsec"


# --------------------------------------------------------------------------- #
# Per-variation quantities -> literals or registers
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Ref:
    """A literal (``reg is None``) or a register index into CompiledShot.quantities."""

    literal: float | int | None = None
    reg: int | None = None


@dataclass
class Quantity:
    kind: str  # "int" | "fixed"
    values: list[float | int]
    label: str


class _QTable:
    def __init__(self) -> None:
        self.items: list[Quantity] = []
        self._index: dict[tuple[str, tuple], int] = {}

    def ref(self, kind: str, values: list[float | int], label: str) -> Ref:
        if all(v == values[0] for v in values):
            return Ref(literal=values[0])
        key = (kind, tuple(values))
        if key not in self._index:
            self._index[key] = len(self.items)
            self.items.append(Quantity(kind, list(values), label))
        return Ref(reg=self._index[key])


@dataclass(frozen=True)
class Op:
    """One QUA statement on one element.

    kind: wait | play | chirp | set | ramp | freq
    dur:  list of duration refs (consecutive chunks) for wait/play, single ref for chirp/ramp
    amp:  amplitude-scale ref (play on analog / chirp / set / ramp)
    freq: frequency ref (Hz) for 'freq'; chirp rate ref (mHz/ns) for 'chirp'
    """

    kind: str
    dur: tuple[Ref, ...] = ()
    amp: Ref | None = None
    freq: Ref | None = None
    keep_phase: bool = True


@dataclass(frozen=True)
class Event:
    """Timeline record for reports/tests: what an element does, from when, for how long (per variation)."""

    kind: str
    start_cc: tuple[int, ...]
    dur_cc: tuple[int, ...]
    detail: str = ""


@dataclass
class CompiledShot:
    hw: Hardware
    static: StaticState
    n_var: int
    reps: int
    shot_cc: list[int]
    quantities: list[Quantity]
    ops: dict[str, list[Op]]
    events: dict[str, list[Event]]
    warnings: list[str] = field(default_factory=list)

    @property
    def shot_ms(self) -> list[float]:
        return [c * NS_PER_CC / 1e6 for c in self.shot_cc]

    def summary(self) -> dict[str, Any]:
        return {
            "variations": self.n_var,
            "reps": self.reps,
            "shot_ms": self.shot_ms,
            "registers": len(self.quantities),
            "warnings": list(self.warnings),
        }


class CompileError(ValueError):
    pass


# --------------------------------------------------------------------------- #
# Duration splitting
# --------------------------------------------------------------------------- #
def _chunk_literal(total: int) -> list[int]:
    chunks: list[int] = []
    rem = total
    while rem > MAX_SLICE_CC:
        step = rem // 2 if rem - MAX_SLICE_CC < MIN_PULSE_CC else MAX_SLICE_CC
        chunks.append(step)
        rem -= step
    if rem:
        chunks.append(rem)
    return chunks


def _split_duration(q: _QTable, values: list[int], label: str) -> tuple[Ref, ...]:
    """Split per-variation durations into refs, each 4 cc .. MAX_SLICE_CC in every variation.

    A variable duration gets a literal head of (min - 4) cc so the register dispatch of the variable
    tail is hidden behind a constant chunk (avoids gaps from back-to-back variable statements).
    """
    lo = min(values)
    if lo < MIN_PULSE_CC:
        raise CompileError(f"{label}: duration {lo * NS_PER_CC} ns is shorter than {MIN_PULSE_CC * NS_PER_CC} ns")
    if all(v == values[0] for v in values):
        return tuple(Ref(literal=c) for c in _chunk_literal(values[0]))
    # k variable pieces, each >= 4 cc in the shortest variation and <= MAX_SLICE_CC in the longest.
    hi = max(values)
    k = 1
    while (hi - lo) + MIN_PULSE_CC * k > k * MAX_SLICE_CC:
        k += 1
    head = lo - MIN_PULSE_CC * k
    if head < MIN_PULSE_CC:
        head = 0
    refs = [Ref(literal=c) for c in _chunk_literal(head)] if head else []
    tail = [v - head for v in values]
    k = max(k, math.ceil(max(tail) / MAX_SLICE_CC))
    for j in range(k):
        part = [t // k + (1 if j < t % k else 0) for t in tail]
        if min(part) < MIN_PULSE_CC:
            raise CompileError(
                f"{label}: scanned duration range too wide to split into <=67 ms pieces "
                f"(min {lo * NS_PER_CC / 1e6:g} ms, max {max(values) * NS_PER_CC / 1e6:g} ms)"
            )
        refs.append(q.ref("int", part, f"{label} [{j + 1}/{k}]"))
    return tuple(refs)


# --------------------------------------------------------------------------- #
# Channel compilation
# --------------------------------------------------------------------------- #
@dataclass
class _Ev:
    cmd: Command
    t: list[int]
    dur: list[int] | None
    vals: dict[str, list[float]]


class _ChannelCompiler:
    def __init__(self, ch: Channel, static: StaticState, q: _QTable, n_var: int, warnings: list[str]):
        self.ch = ch
        self.q = q
        self.n = n_var
        self.warnings = warnings
        self.ops: list[Op] = []
        self.events: list[Event] = []
        self.cur = [0] * n_var
        s = static.channels[ch.name]
        self.amp = [s.amp_v] * n_var
        self.freq = [s.freq_hz] * n_var
        self.level = [(s.amp_v if ch.is_rf else s.value_v)] * n_var
        self.on = s.on

    # ---- helpers -------------------------------------------------------
    def _scale_ref(self, volts: list[float], label: str) -> Ref:
        return self.q.ref("fixed", [self.ch.scale(v) for v in volts], label)

    def _record(self, kind: str, start: list[int], dur: list[int], detail: str = "") -> None:
        self.events.append(Event(kind, tuple(start), tuple(dur), detail))

    def _hold(self, until: list[int], why: str) -> None:
        gap = [u - c for u, c in zip(until, self.cur)]
        if min(gap) < 0:
            raise CompileError(
                f"{self.ch.name}: {why} happens before the previous operation finished "
                f"(overlap {-min(gap) * NS_PER_CC} ns) - check ramp durations / command times"
            )
        if max(gap) == 0:
            return
        if min(gap) == 0:
            raise CompileError(
                f"{self.ch.name}: {why} coincides with the previous operation in some variations but "
                f"not others; the sequence structure must be the same in every variation"
            )
        label = f"{self.ch.name} hold before {why}"
        dur = _split_duration(self.q, gap, label)
        c = self.ch
        if c.type == "rf" and any(a != 0.0 for a in self.amp):
            self.ops.append(Op("play", dur=dur, amp=self._scale_ref(self.amp, f"{c.name} amplitude")))
            self._record("rf_on", self.cur, gap, f"amp={self.amp[0]:g} V f={self.freq[0] / 1e6:g} MHz")
        elif c.type == "digital" and self.on:
            self.ops.append(Op("play", dur=dur))
            self._record("on", self.cur, gap)
        else:
            self.ops.append(Op("wait", dur=dur))
            if c.sticky and any(lv != 0.0 for lv in self.level):
                self._record("level", self.cur, gap, f"{self.level[0]:g} V")
        self.cur = list(until)

    def _emit_freq(self, new: list[int], why: str) -> None:
        for f in new:
            self.ch.check_freq_hz(f, where=why)
        if new != self.freq:
            self.ops.append(Op("freq", freq=self.q.ref("int", new, f"{self.ch.name} frequency")))
            self.freq = list(new)

    # ---- instants ------------------------------------------------------
    def apply(self, instant: list[_Ev]) -> None:
        c = self.ch
        first = instant[0].cmd
        self._hold(instant[0].t, first.where())
        ramp = [e for e in instant if e.cmd.op in RAMP_OPS]
        if len(ramp) > 1 or (ramp and instant[-1] is not ramp[0]):
            raise CompileError(
                f"{c.name}: at most one ramp per instant and it must be the last command at that time "
                f"({ramp[0].cmd.where()})"
            )
        if c.type == "digital":
            for e in instant:
                self.on = e.cmd.op == "on"
            return
        if c.type == "rf":
            self._apply_rf(instant, ramp[0] if ramp else None)
        else:
            self._apply_sticky(instant, ramp[0] if ramp else None)

    def _apply_rf(self, instant: list[_Ev], ramp: _Ev | None) -> None:
        c = self.ch
        new_freq = list(self.freq)
        for e in instant:
            if e.cmd.op == "amp":
                self.amp = e.vals["v"]
                for v in self.amp:
                    c.check_value(v, where=e.cmd.where())
            elif e.cmd.op == "freq":
                new_freq = [mhz_to_hz(f) for f in e.vals["f"]]
        if ramp is None:
            self._emit_freq(new_freq, instant[-1].cmd.where())
            return
        where = ramp.cmd.where()
        a = [mhz_to_hz(f) for f in ramp.vals["a"]]
        b = [mhz_to_hz(f) for f in ramp.vals["b"]]
        dur = ramp.dur
        assert dur is not None
        if max(dur) > MAX_SLICE_CC:
            raise CompileError(f"{where}: frequency ramps longer than {MAX_SLICE_CC * NS_PER_CC / 1e6:g} ms are not supported")
        if min(dur) < MIN_PULSE_CC:
            raise CompileError(f"{where}: ramp duration must be >= {MIN_PULSE_CC * NS_PER_CC} ns")
        self._emit_freq(a, where)
        rates = []
        for i in range(self.n):
            dur_ns = dur[i] * NS_PER_CC
            rate = round((b[i] - a[i]) * 1000 / dur_ns)
            end = a[i] + rate * dur_ns / 1000
            if abs(end - b[i]) > 1.0:
                msg = (f"{where}: ramp rate rounded to {rate} mHz/ns, so the chirp ends at {end / 1e6:.6f} MHz "
                       f"before the jump to {b[i] / 1e6:g} MHz (choose dMHz/ms with an integer mHz/ns)")
                if msg not in self.warnings:
                    self.warnings.append(msg)
            rates.append(rate)
            c.check_freq_hz(b[i], where=where)
        self.ops.append(
            Op(
                "chirp",
                dur=(self.q.ref("int", dur, f"{c.name} freqramp duration"),),
                amp=self._scale_ref(self.amp, f"{c.name} amplitude"),
                freq=self.q.ref("int", rates, f"{c.name} chirp rate"),
            )
        )
        self._record("chirp", self.cur, dur, f"{a[0] / 1e6:g} -> {b[0] / 1e6:g} MHz")
        self.cur = [x + d for x, d in zip(self.cur, dur)]
        self.freq = a  # NCO returns to the pre-chirp frequency after a chirped play ...
        self._emit_freq(b, where)  # ... so jump (phase-continuously) to the ramp end frequency

    def _apply_sticky(self, instant: list[_Ev], ramp: _Ev | None) -> None:
        c = self.ch
        target = list(self.level)
        new_freq = list(self.freq)
        for e in instant:
            if e.cmd.op in {"amp", "dac"}:
                target = e.vals["v"]
            elif e.cmd.op == "freq":
                new_freq = [mhz_to_hz(f) for f in e.vals["f"]]
        if c.is_rf:
            self._emit_freq(new_freq, instant[-1].cmd.where())
        if ramp is not None:
            target = ramp.vals["a"]
        where = (ramp or instant[-1]).cmd.where()
        for v in target:
            c.check_value(v, where=where)
        delta = [t - lv for t, lv in zip(target, self.level)]
        stepped = any(d != 0.0 for d in delta)
        if stepped:
            self.ops.append(Op("set", amp=self._scale_ref(delta, f"{c.name} level step")))
            self._record("step", self.cur, [SET_CC] * self.n, f"-> {target[0]:g} V")
            self.cur = [x + SET_CC for x in self.cur]
        self.level = list(target)
        if ramp is None:
            return
        assert ramp.dur is not None
        b = ramp.vals["b"]
        for v in b:
            c.check_value(v, where=where)
        ramp_cc = [d - (SET_CC if stepped else 0) for d in ramp.dur]
        if min(ramp_cc) < RAMP_BASE_CC:
            raise CompileError(f"{where}: ramp duration must be >= {RAMP_BASE_CC * NS_PER_CC / 1000:g} us")
        if max(ramp_cc) > MAX_SLICE_CC:
            raise CompileError(f"{where}: ramps longer than {MAX_SLICE_CC * NS_PER_CC / 1e6:g} ms are not supported")
        self.ops.append(
            Op(
                "ramp",
                dur=(self.q.ref("int", ramp_cc, f"{c.name} ramp duration"),),
                amp=self._scale_ref([bb - aa for aa, bb in zip(target, b)], f"{c.name} ramp height"),
            )
        )
        self._record("ramp", self.cur, ramp_cc, f"{target[0]:g} -> {b[0]:g} V")
        self.cur = [x + d for x, d in zip(self.cur, ramp_cc)]
        self.level = list(b)

    def finish(self, end: list[int]) -> None:
        self._hold(end, "end of shot")


# --------------------------------------------------------------------------- #
# Shot compilation
# --------------------------------------------------------------------------- #
def compile_shot(hw: Hardware, shot: Shot, static: StaticState) -> CompiledShot:
    n = shot.n_var
    warnings = shot.warnings
    q = _QTable()
    rows = shot.variations

    evs: dict[str, list[_Ev]] = {name: [] for name in hw.names}
    for cmd in shot.commands:
        t = [ms_to_cc(cmd.t.eval_ms(r), warnings, cmd.where()) for r in rows]
        if min(t) < 0:
            raise CompileError(f"{cmd.where()}: negative time")
        dur = [ms_to_cc(cmd.dur.eval_ms(r), warnings, cmd.where()) for r in rows] if cmd.dur else None
        vals = {k: [v.eval(r) for r in rows] for k, v in cmd.values.items()}
        evs[cmd.ch].append(_Ev(cmd, t, dur, vals))
    end = [ms_to_cc(shot.end.eval_ms(r), warnings, "end of shot") for r in rows]

    ops: dict[str, list[Op]] = {}
    events: dict[str, list[Event]] = {}
    for name, ch in hw.channels.items():
        ce = _ChannelCompiler(ch, static, q, n, warnings)
        chan_evs = sorted(evs[name], key=lambda e: (e.t[0], e.cmd.index))
        for a, b in zip(chan_evs, chan_evs[1:]):
            if any(ta > tb for ta, tb in zip(a.t, b.t)):
                raise CompileError(
                    f"{name}: {a.cmd.where()} and {b.cmd.where()} swap order between variations; "
                    "the sequence structure must be the same in every variation"
                )
        instants: list[list[_Ev]] = []
        for e in chan_evs:
            if instants and instants[-1][0].t == e.t:
                instants[-1].append(e)
            else:
                instants.append([e])
        for inst in instants:
            ce.apply(inst)
        ce.finish(end)
        ops[name] = ce.ops
        events[name] = ce.events

    if n > 1 and q.items:
        total = sum(len(x.values) for x in q.items)
        if total > 50_000:
            warnings.append(f"{len(q.items)} swept registers x {n} variations = {total} values; "
                            "very large scans may exceed OPX memory")
    return CompiledShot(hw, static, n, shot.reps, end, q.items, ops, events, warnings)


# --------------------------------------------------------------------------- #
# QUA emission
# --------------------------------------------------------------------------- #
def build_program(cs: CompiledShot, *, progress_stream: str = "shots", rep_first: bool = True):
    """Emit the QUA program: every variation x ``reps`` shots, in Chimera's repetition-first or variation-first order."""
    from qm.qua import (
        align,
        amp,
        assign,
        declare,
        declare_stream,
        fixed,
        for_,
        play,
        program,
        ramp_to_zero,
        save,
        stream_processing,
        update_frequency,
        wait,
        wait_for_trigger,
    )

    hw = cs.hw
    names = hw.names
    with program() as prog:
        var = declare(int)
        rep = declare(int)
        n_done = declare(int, value=0)
        done_stream = declare_stream()
        regs: list[Any] = []
        arrays: list[Any] = []
        for qn in cs.quantities:
            t = int if qn.kind == "int" else fixed
            vals = [int(v) for v in qn.values] if t is int else [float(v) for v in qn.values]
            arrays.append(declare(t, value=vals))
            regs.append(declare(t))

        def val(r: Ref | None) -> Any:
            assert r is not None
            return regs[r.reg] if r.reg is not None else r.literal

        for n in hw.sticky_names:
            ramp_to_zero(n, MIN_PULSE_CC)

        def load_registers() -> None:
            for i, _ in enumerate(cs.quantities):
                assign(regs[i], arrays[i][var])

        def shot() -> None:
            # Pre-shot (untimed): every channel back to its static state.
            for name, ch in hw.channels.items():
                s = cs.static.channels[name]
                if ch.is_rf:
                    update_frequency(name, s.freq_hz)
                if ch.sticky:
                    ramp_to_zero(name, MIN_PULSE_CC)
                    level = s.amp_v if ch.is_rf else s.value_v
                    if level != 0.0:
                        play("on" * amp(ch.scale(level)), name, duration=MIN_PULSE_CC)
            align(*names)
            if hw.sync.enabled:
                wait_for_trigger(hw.digital_names[0])
                align(*names)
            # Timed shot: every element runs its own pre-computed op list.
            for name, ch in hw.channels.items():
                for op in cs.ops[name]:
                    if op.kind == "wait":
                        for d in op.dur:
                            wait(val(d), name)
                    elif op.kind == "play":
                        pulse = "on" * amp(val(op.amp)) if op.amp is not None else "on"
                        for d in op.dur:
                            play(pulse, name, duration=val(d))
                    elif op.kind == "chirp":
                        play("on" * amp(val(op.amp)), name, duration=val(op.dur[0]),
                             chirp=(val(op.freq), CHIRP_UNITS))
                    elif op.kind == "set":
                        play("on" * amp(val(op.amp)), name, duration=SET_CC)
                    elif op.kind == "ramp":
                        play("ramp" * amp(val(op.amp)), name, duration=val(op.dur[0]))
                    elif op.kind == "freq":
                        update_frequency(name, val(op.freq), keep_phase=op.keep_phase)
                    else:  # pragma: no cover
                        raise AssertionError(op.kind)
            align(*names)
            assign(n_done, n_done + 1)
            save(n_done, done_stream)

        if rep_first:  # Chimera's 'repetition first': all reps of a variation, then the next variation
            with for_(var, 0, var < cs.n_var, var + 1):
                load_registers()
                with for_(rep, 0, rep < cs.reps, rep + 1):
                    shot()
        else:  # every variation once, then the next repetition
            with for_(rep, 0, rep < cs.reps, rep + 1):
                with for_(var, 0, var < cs.n_var, var + 1):
                    load_registers()
                    shot()

        align(*names)
        for n in hw.sticky_names:
            ramp_to_zero(n, MIN_PULSE_CC)

        with stream_processing():
            done_stream.save(progress_stream)
    return prog
