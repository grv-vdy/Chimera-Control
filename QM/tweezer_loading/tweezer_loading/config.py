"""JSON configuration loader, validator, and QUA config builder for tweezer loading."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "tweezer_loading.json"

RF_CHANNEL_NAMES: tuple[str, ...] = (
    "blue2dmot",
    "blue3dmot",
    "greenmot",
    "pushbeam",
    "greencool",
    "nrlattice",
    "latarm_pos",
    "latarm_neg",
    "blueimg",
    "blueswitch",
)
# Plain DC voltages (intermediate_frequency = 0). All DC outputs are sticky.
DC_CHANNEL_NAMES: tuple[str, ...] = (
    "aod517",
    "galvo1",
    "galvo2",
    "bias1",
    "bias2",
    "biasz",
)
# DC channels set once per job (before the first shot) and held, like a Chimera DAC
# that keeps its value between experiments. They are not part of the per-shot timeline.
STATIC_DC_CHANNELS: frozenset[str] = frozenset({"bias1", "bias2", "biasz"})
# Lattice-arm RF channels that perform the frequency-chirp lattice move.
LATTICE_ARM_CHANNELS: tuple[str, ...] = ("latarm_pos", "latarm_neg")
STICKY_RF_CHANNELS: frozenset[str] = frozenset({"nrlattice"})
# Every analog channel whose output holds its last value (needs ramp_to_zero to return to 0 V).
STICKY_CHANNELS: frozenset[str] = STICKY_RF_CHANNELS | frozenset(DC_CHANNEL_NAMES)
ANALOG_CHANNEL_NAMES: tuple[str, ...] = RF_CHANNEL_NAMES + DC_CHANNEL_NAMES
DIGITAL_CHANNEL_NAMES: tuple[str, ...] = (
    "nrshutter",
    "scopetrigger",
    "blueimgshutter",
    "pixis_trg",
    "mako2",
    "imagepulse",
)
# Elements driven by the per-shot timeline (static DC channels are excluded).
ALL_ELEMENTS: tuple[str, ...] = (
    RF_CHANNEL_NAMES
    + tuple(n for n in DC_CHANNEL_NAMES if n not in STATIC_DC_CHANNELS)
    + DIGITAL_CHANNEL_NAMES
)
CONFIG_ELEMENTS: tuple[str, ...] = RF_CHANNEL_NAMES + DC_CHANNEL_NAMES + DIGITAL_CHANNEL_NAMES

SWEEPABLE_TIMINGS: tuple[str, ...] = (
    "coreshellloadtime_ms",
    "cooltime_ms",
    "overlaptime_ms",
    "lattice_move_ms",
    "tweezerramptime_ms",
    "hold_time_ms",
    "blueimgtime_ms",
    "bg_tweezer_ramp_ms",
    "galvo_ramp_ms",
)

ALLOWED_LF_FEM_SLOTS: frozenset[int] = frozenset({1, 2})
MAX_CORES_PER_FEM = 16
MAX_AO_PORT = 8
MAX_DO_PORT = 8
MAX_DI_PORT = 2
MAX_AMPLITUDE_V: dict[str, float] = {"direct": 0.5, "amplified": 2.5}
IF_MIN_HZ = 1_000_000
IF_MAX_HZ = 350_000_000
NS_PER_CC = 4
MIN_PULSE_CC = 4  # 16 ns minimum pulse/wait
BASE_PULSE_NS = MIN_PULSE_CC * NS_PER_CC
STICKY_RAMP_TO_ZERO_NS = 16
# On OPX1000 LF-FEM, ramp_to_zero(el, 4) occupies 8 clock cycles (4 ramp + 4 reset).
RAMP_TO_ZERO_WALL_CC = 8
# Variable-duration arbitrary-waveform stretcher pipeline lead in timestamp_stream.
ARB_WAVEFORM_PIPELINE_LEAD_CC = 17
RAMP_BASE_NS = 1_000  # 1000 ns arbitrary ramp pulse (stretched via duration=...)
RAMP_BASE_CC = RAMP_BASE_NS // NS_PER_CC
MAX_SINGLE_PLAY_CC = (1 << 24) - 4  # ~67.108 ms hardware single-play ceiling


def ms_to_cc(duration_ms: float, *, field_name: str, allow_zero: bool = False) -> int:
    """Convert milliseconds to 4-ns clock cycles, enforcing exact 4-ns grid alignment."""
    val = float(duration_ms)
    if val < 0.0:
        raise ValueError(f"{field_name} must be >= 0 ms, got {duration_ms}")
    if val == 0.0:
        if allow_zero:
            return 0
        raise ValueError(f"{field_name} must be > 0 ms, got {duration_ms}")
    ns_float = val * 1_000_000.0
    ns_int = round(ns_float)
    if abs(ns_float - ns_int) > 1e-6:
        raise ValueError(f"{field_name}={duration_ms} ms is not an integer number of ns")
    if ns_int % NS_PER_CC != 0:
        raise ValueError(f"{field_name}={duration_ms} ms ({ns_int} ns) must be a multiple of 4 ns")
    cc = ns_int // NS_PER_CC
    if cc < MIN_PULSE_CC:
        raise ValueError(
            f"{field_name}={duration_ms} ms ({ns_int} ns) must be at least {BASE_PULSE_NS} ns"
        )
    return cc


@dataclass(frozen=True)
class SyncConfig:
    enabled: bool = False
    fem: int = 1
    di_port: int = 1
    threshold_v: float = 0.5
    polarity: str = "RISING"
    deadtime_ns: int = 4

    def validate(self, valid_fems: set[int]) -> None:
        if self.fem not in valid_fems:
            raise ValueError(f"sync.fem={self.fem} is not in configured lf_fem_slots {sorted(valid_fems)}")
        if not (1 <= self.di_port <= MAX_DI_PORT):
            raise ValueError(f"sync.di_port must be in 1..{MAX_DI_PORT}, got {self.di_port}")
        if self.polarity not in {"RISING", "FALLING"}:
            raise ValueError(f"sync.polarity must be 'RISING' or 'FALLING', got {self.polarity!r}")
        if self.deadtime_ns < 4 or self.deadtime_ns % 4 != 0:
            raise ValueError(f"sync.deadtime_ns must be >= 4 and a multiple of 4, got {self.deadtime_ns}")


@dataclass(frozen=True)
class RfChannelConfig:
    name: str
    fem: int
    ao_port: int
    frequency_hz: int
    amplitude_v: float
    output_mode: str = "direct"
    upsampling_mode: str = "mw"

    @property
    def max_amplitude_v(self) -> float:
        return MAX_AMPLITUDE_V[self.output_mode]

    def validate(self, valid_fems: set[int]) -> None:
        if self.fem not in valid_fems:
            raise ValueError(
                f"rf_channels.{self.name}.fem={self.fem} is not in lf_fem_slots {sorted(valid_fems)}"
            )
        if not (1 <= self.ao_port <= MAX_AO_PORT):
            raise ValueError(f"rf_channels.{self.name}.ao_port must be in 1..{MAX_AO_PORT}, got {self.ao_port}")
        if self.output_mode not in MAX_AMPLITUDE_V:
            raise ValueError(
                f"rf_channels.{self.name}.output_mode must be one of {sorted(MAX_AMPLITUDE_V)}, got {self.output_mode!r}"
            )
        if self.upsampling_mode not in {"mw", "pulse"}:
            raise ValueError(
                f"rf_channels.{self.name}.upsampling_mode must be 'mw' or 'pulse', got {self.upsampling_mode!r}"
            )
        if not (IF_MIN_HZ <= int(self.frequency_hz) <= IF_MAX_HZ):
            raise ValueError(
                f"rf_channels.{self.name}.frequency_hz must be in {IF_MIN_HZ}..{IF_MAX_HZ} Hz, got {self.frequency_hz}"
            )
        ceiling = MAX_AMPLITUDE_V[self.output_mode]
        if not (0.0 < float(self.amplitude_v) <= ceiling):
            raise ValueError(
                f"rf_channels.{self.name}.amplitude_v must be in (0, {ceiling}] V for "
                f"output_mode={self.output_mode!r}, got {self.amplitude_v}"
            )


@dataclass(frozen=True)
class DcChannelConfig:
    """Plain DC output (IF = 0, sticky). ``value_v`` is the level the channel is set to."""

    name: str
    fem: int
    ao_port: int
    value_v: float
    output_mode: str = "amplified"
    enabled: bool = True

    @property
    def max_amplitude_v(self) -> float:
        return MAX_AMPLITUDE_V[self.output_mode]

    @property
    def scale(self) -> float:
        """amp() factor applied to the full-scale constant / ramp pulses (0 when disabled)."""
        return (self.value_v / self.max_amplitude_v) if self.enabled else 0.0

    def validate(self, valid_fems: set[int]) -> None:
        if self.fem not in valid_fems:
            raise ValueError(
                f"dc_channels.{self.name}.fem={self.fem} is not in lf_fem_slots {sorted(valid_fems)}"
            )
        if not (1 <= self.ao_port <= MAX_AO_PORT):
            raise ValueError(f"dc_channels.{self.name}.ao_port must be in 1..{MAX_AO_PORT}, got {self.ao_port}")
        if self.output_mode not in MAX_AMPLITUDE_V:
            raise ValueError(
                f"dc_channels.{self.name}.output_mode must be one of {sorted(MAX_AMPLITUDE_V)}, got {self.output_mode!r}"
            )
        ceiling = MAX_AMPLITUDE_V[self.output_mode]
        if self.enabled and abs(float(self.value_v)) > ceiling:
            raise ValueError(
                f"dc_channels.{self.name}.value_v={self.value_v} V exceeds +/-{ceiling} V for "
                f"output_mode={self.output_mode!r} (set enabled=false to leave it on the NI DAC)"
            )


@dataclass(frozen=True)
class LatticeMoveConfig:
    """Trapezoid frequency-chirp move on the two lattice arms (replaces the Siglent FM profile).

    ``latarm_pos`` goes center -> center + deviation -> center, ``latarm_neg`` the mirror image.
    Each edge is a linear QUA chirp lasting ``rise_ms``; the flat (hold at full deviation) time is
    solved from the requested distance with the same convention as exotic_wave_bin.py:
        distance = wavelength * deviation * (rise + flat)
    """

    deviation_hz: int
    rise_ms: float
    distance_cm: float
    wavelength_nm: float
    start_offset_ms: float = 0.0

    @property
    def chirp_rate_mhz_per_ns(self) -> int:
        """Chirp rate in QUA 'mHz/nsec' units (must be an exact integer)."""
        rise_ns = round(self.rise_ms * 1_000_000)
        return (int(self.deviation_hz) * 1000) // rise_ns

    def flat_ms_exact(self) -> float:
        area_s = (self.distance_cm / 100.0) / (self.wavelength_nm * 1e-9 * self.deviation_hz)
        return area_s * 1e3 - self.rise_ms

    def flat_cc(self) -> int:
        return round(self.flat_ms_exact() * 1_000_000 / NS_PER_CC)

    def rise_cc(self) -> int:
        return ms_to_cc(self.rise_ms, field_name="lattice_move.rise_ms")

    def start_offset_cc(self) -> int:
        return ms_to_cc(self.start_offset_ms, field_name="lattice_move.start_offset_ms", allow_zero=True)

    def total_cc(self) -> int:
        """Offset + ramp out + flat + ramp back, in clock cycles."""
        return self.start_offset_cc() + 2 * self.rise_cc() + self.flat_cc()

    def actual_distance_cm(self) -> float:
        rise_s = self.rise_cc() * NS_PER_CC * 1e-9
        flat_s = self.flat_cc() * NS_PER_CC * 1e-9
        dev_hz = self.chirp_rate_mhz_per_ns * 1e-3 * self.rise_cc() * NS_PER_CC
        return self.wavelength_nm * 1e-9 * dev_hz * (rise_s + flat_s) * 100.0

    def validate(self, *, lattice_move_ms: float, rf_channels: dict[str, "RfChannelConfig"]) -> None:
        if self.deviation_hz <= 0:
            raise ValueError(f"lattice_move.deviation_hz must be > 0, got {self.deviation_hz}")
        rise_ns = self.rise_cc() * NS_PER_CC
        if (int(self.deviation_hz) * 1000) % rise_ns != 0:
            raise ValueError(
                f"lattice_move: deviation_hz ({self.deviation_hz}) / rise ({rise_ns} ns) must be an exact "
                f"integer number of mHz/ns so the chirp ends exactly on center +/- deviation"
            )
        if self.flat_ms_exact() < 0:
            raise ValueError(
                f"lattice_move: rise_ms ({self.rise_ms}) is too long for distance_cm ({self.distance_cm}) "
                f"at deviation_hz ({self.deviation_hz}); flat time would be {self.flat_ms_exact():.4f} ms"
            )
        if 0 < self.flat_cc() < MIN_PULSE_CC:
            raise ValueError(f"lattice_move: flat time ({self.flat_cc()} cc) must be 0 or >= {MIN_PULSE_CC} cc")
        window_cc = ms_to_cc(lattice_move_ms, field_name="lattice_move_ms")
        if self.total_cc() > window_cc:
            raise ValueError(
                f"lattice_move ({self.total_cc() * NS_PER_CC / 1e6:.4f} ms incl. offset) does not fit inside "
                f"timings_ms.lattice_move_ms ({lattice_move_ms} ms)"
            )
        for arm, sign in (("latarm_pos", 1), ("latarm_neg", -1)):
            f_end = int(rf_channels[arm].frequency_hz) + sign * int(self.deviation_hz)
            if not (IF_MIN_HZ <= f_end <= IF_MAX_HZ):
                raise ValueError(f"lattice_move: {arm} would chirp to {f_end} Hz, outside {IF_MIN_HZ}..{IF_MAX_HZ} Hz")


@dataclass(frozen=True)
class DigitalChannelConfig:
    name: str
    fem: int
    do_port: int
    delay_ns: int = 0
    buffer_ns: int = 0

    def validate(self, valid_fems: set[int]) -> None:
        if self.fem not in valid_fems:
            raise ValueError(
                f"digital_channels.{self.name}.fem={self.fem} is not in lf_fem_slots {sorted(valid_fems)}"
            )
        if not (1 <= self.do_port <= MAX_DO_PORT):
            raise ValueError(
                f"digital_channels.{self.name}.do_port must be in 1..{MAX_DO_PORT}, got {self.do_port}"
            )
        if self.delay_ns < 0 or self.buffer_ns < 0:
            raise ValueError(f"digital_channels.{self.name} delay_ns and buffer_ns must be >= 0")


@dataclass(frozen=True)
class TimingsConfig:
    init_delay_ms: float
    settle_ms: float
    coreshellloadtime_ms: float
    post_load_gap_ms: float
    cooltime_ms: float
    overlaptime_ms: float
    release_to_move_ms: float
    blueshellback_ms: float
    lattice_move_ms: float
    tweezerramptime_ms: float
    post_transfer_hold_ms: float
    hold_time_ms: float
    shutter_open_ms: float
    blueimgtime_ms: float
    post_img_gap_ms: float
    camera_readout_ms: float
    bg_tweezer_ramp_ms: float
    bg_pre_hold_ms: float
    reset_wait_ms: float
    end_pad_ms: float
    galvo_ramp_ms: float

    def validate(self, *, arb_ramp_comp_cc: int = 0) -> None:
        for field_name in (
            "init_delay_ms",
            "settle_ms",
            "coreshellloadtime_ms",
            "post_load_gap_ms",
            "cooltime_ms",
            "overlaptime_ms",
            "release_to_move_ms",
            "lattice_move_ms",
            "tweezerramptime_ms",
            "post_transfer_hold_ms",
            "hold_time_ms",
            "shutter_open_ms",
            "blueimgtime_ms",
            "post_img_gap_ms",
            "camera_readout_ms",
            "bg_tweezer_ramp_ms",
            "bg_pre_hold_ms",
            "reset_wait_ms",
            "end_pad_ms",
            "galvo_ramp_ms",
        ):
            ms_to_cc(getattr(self, field_name), field_name=field_name)

        ms_to_cc(self.blueshellback_ms, field_name="blueshellback_ms", allow_zero=True)
        if self.blueshellback_ms > self.lattice_move_ms:
            raise ValueError(
                f"blueshellback_ms ({self.blueshellback_ms}) must be <= lattice_move_ms ({self.lattice_move_ms})"
            )

        for ramp_field in ("tweezerramptime_ms", "bg_tweezer_ramp_ms", "galvo_ramp_ms"):
            ramp_cc = ms_to_cc(getattr(self, ramp_field), field_name=ramp_field)
            if ramp_cc < RAMP_BASE_CC:
                raise ValueError(
                    f"{ramp_field} must be >= {RAMP_BASE_NS / 1_000_000.0} ms ({RAMP_BASE_NS} ns) "
                    f"because the arbitrary ramp pulse can only be stretched"
                )
            if ramp_cc > MAX_SINGLE_PLAY_CC:
                raise ValueError(
                    f"{ramp_field} ({ramp_cc} cc) exceeds single runtime play ceiling {MAX_SINGLE_PLAY_CC} cc"
                )

        bg_total_window_ms = self.bg_pre_hold_ms + self.hold_time_ms
        if bg_total_window_ms < self.bg_tweezer_ramp_ms:
            raise ValueError(
                f"bg_pre_hold_ms + hold_time_ms ({bg_total_window_ms} ms) must be >= "
                f"bg_tweezer_ramp_ms ({self.bg_tweezer_ramp_ms} ms) so the 2nd-image aod517 ramp completes"
            )
        if bg_total_window_ms > self.bg_tweezer_ramp_ms:
            ms_to_cc(
                bg_total_window_ms - self.bg_tweezer_ramp_ms,
                field_name="bg_pre_hold_ms + hold_time_ms - bg_tweezer_ramp_ms",
            )

        # Ensure every pre-ramp segment has enough wait cycles to absorb arb_ramp_comp_cc.
        aod_pre_ramp1_cc = ms_to_cc(
            self.post_load_gap_ms + self.cooltime_ms + self.overlaptime_ms + self.release_to_move_ms + self.lattice_move_ms,
            field_name="aod517_pre_ramp1",
        )
        # In-trap imaging: aod517 stays on through image 1 and turns off at its end.
        aod_pre_ramp2_cc = ms_to_cc(
            self.post_img_gap_ms + self.camera_readout_ms,
            field_name="aod517_pre_ramp2",
        )
        galvo_pre_ramp_cc = ms_to_cc(self.init_delay_ms, field_name="galvo_pre_ramp")
        nrlat_pre_ramp_cc = ms_to_cc(
            self.overlaptime_ms + self.release_to_move_ms + self.lattice_move_ms,
            field_name="nrlattice_pre_ramp",
        )
        min_pre_ramp_cc = min(aod_pre_ramp1_cc, aod_pre_ramp2_cc, nrlat_pre_ramp_cc, galvo_pre_ramp_cc)
        if self.galvo_ramp_ms > self.reset_wait_ms + self.end_pad_ms:
            raise ValueError(
                f"galvo_ramp_ms ({self.galvo_ramp_ms}) must fit inside reset_wait_ms + end_pad_ms "
                f"({self.reset_wait_ms + self.end_pad_ms} ms) so the galvos are back at 0 V by shot end"
            )
        if arb_ramp_comp_cc + 3 * MIN_PULSE_CC > min_pre_ramp_cc:
            raise ValueError(
                f"arb_ramp_comp_cc ({arb_ramp_comp_cc}) exceeds available pre-ramp wait ({min_pre_ramp_cc} cc)"
            )


@dataclass(frozen=True)
class TweezerLoadingSettings:
    controller: str
    lf_fem_slots: tuple[int, ...]
    arb_ramp_comp_cc: int
    sync: SyncConfig
    rf_channels: dict[str, RfChannelConfig]
    dc_channels: dict[str, DcChannelConfig]
    digital_channels: dict[str, DigitalChannelConfig]
    timings: TimingsConfig
    lattice_move: LatticeMoveConfig

    def analog_max_v(self, name: str) -> float:
        ch = self.rf_channels.get(name) or self.dc_channels[name]
        return ch.max_amplitude_v

    def analog_scale(self, name: str) -> float:
        """Default amp() factor for an analog channel (RF amplitude or signed DC level)."""
        if name in self.rf_channels:
            ch = self.rf_channels[name]
            return ch.amplitude_v / ch.max_amplitude_v
        return self.dc_channels[name].scale

    def validate(self) -> None:
        if not self.controller:
            raise ValueError("controller must be a non-empty string")
        if int(self.arb_ramp_comp_cc) < 0:
            raise ValueError(f"arb_ramp_comp_cc must be >= 0, got {self.arb_ramp_comp_cc}")
        valid_fems = set(self.lf_fem_slots)
        if not valid_fems or not valid_fems.issubset(ALLOWED_LF_FEM_SLOTS):
            raise ValueError(
                f"lf_fem_slots must be a non-empty subset of {sorted(ALLOWED_LF_FEM_SLOTS)}, got {self.lf_fem_slots}"
            )
        if set(self.rf_channels) != set(RF_CHANNEL_NAMES):
            missing = sorted(set(RF_CHANNEL_NAMES) - set(self.rf_channels))
            extra = sorted(set(self.rf_channels) - set(RF_CHANNEL_NAMES))
            raise ValueError(f"rf_channels mismatch (missing={missing}, extra={extra})")
        if set(self.dc_channels) != set(DC_CHANNEL_NAMES):
            missing = sorted(set(DC_CHANNEL_NAMES) - set(self.dc_channels))
            extra = sorted(set(self.dc_channels) - set(DC_CHANNEL_NAMES))
            raise ValueError(f"dc_channels mismatch (missing={missing}, extra={extra})")
        if set(self.digital_channels) != set(DIGITAL_CHANNEL_NAMES):
            missing = sorted(set(DIGITAL_CHANNEL_NAMES) - set(self.digital_channels))
            extra = sorted(set(self.digital_channels) - set(DIGITAL_CHANNEL_NAMES))
            raise ValueError(f"digital_channels mismatch (missing={missing}, extra={extra})")

        self.sync.validate(valid_fems)
        self.timings.validate(arb_ramp_comp_cc=int(self.arb_ramp_comp_cc))
        self.lattice_move.validate(lattice_move_ms=self.timings.lattice_move_ms, rf_channels=self.rf_channels)

        used_ao: dict[tuple[int, int], str] = {}
        used_do: dict[tuple[int, int], str] = {}
        cores_per_fem: Counter[int] = Counter()

        for name in RF_CHANNEL_NAMES:
            ch = self.rf_channels[name]
            ch.validate(valid_fems)
            key = (ch.fem, ch.ao_port)
            if key in used_ao:
                raise ValueError(f"Duplicate AO port FEM{ch.fem} AO{ch.ao_port} ({used_ao[key]} and {name})")
            used_ao[key] = name
            cores_per_fem[ch.fem] += 1

        for name in DC_CHANNEL_NAMES:
            ch = self.dc_channels[name]
            ch.validate(valid_fems)
            key = (ch.fem, ch.ao_port)
            if key in used_ao:
                raise ValueError(f"Duplicate AO port FEM{ch.fem} AO{ch.ao_port} ({used_ao[key]} and {name})")
            used_ao[key] = name
            cores_per_fem[ch.fem] += 1

        for name in DIGITAL_CHANNEL_NAMES:
            ch = self.digital_channels[name]
            ch.validate(valid_fems)
            key = (ch.fem, ch.do_port)
            if key in used_do:
                raise ValueError(f"Duplicate DO port FEM{ch.fem} DO{ch.do_port} ({used_do[key]} and {name})")
            used_do[key] = name
            cores_per_fem[ch.fem] += 1

        for fem, count in cores_per_fem.items():
            if count > MAX_CORES_PER_FEM:
                raise ValueError(f"LF-FEM slot {fem} uses {count} cores, exceeds limit {MAX_CORES_PER_FEM}")


def load_settings(path: str | Path | None = None) -> TweezerLoadingSettings:
    """Load and validate tweezer loading settings from a JSON file."""
    cfg_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    raw = json.loads(cfg_path.read_text(encoding="utf-8"))

    sync_raw = raw.get("sync", {})
    sync = SyncConfig(
        enabled=bool(sync_raw.get("enabled", False)),
        fem=int(sync_raw.get("fem", 1)),
        di_port=int(sync_raw.get("di_port", 1)),
        threshold_v=float(sync_raw.get("threshold_v", 0.5)),
        polarity=str(sync_raw.get("polarity", "RISING")),
        deadtime_ns=int(sync_raw.get("deadtime_ns", 4)),
    )

    rf_channels: dict[str, RfChannelConfig] = {}
    for name, spec in raw["rf_channels"].items():
        rf_channels[name] = RfChannelConfig(
            name=name,
            fem=int(spec["fem"]),
            ao_port=int(spec["ao_port"]),
            frequency_hz=int(spec["frequency_hz"]),
            amplitude_v=float(spec["amplitude_v"]),
            output_mode=str(spec.get("output_mode", "direct")),
            upsampling_mode=str(spec.get("upsampling_mode", "mw")),
        )

    dc_channels: dict[str, DcChannelConfig] = {}
    for name, spec in raw["dc_channels"].items():
        dc_channels[name] = DcChannelConfig(
            name=name,
            fem=int(spec["fem"]),
            ao_port=int(spec["ao_port"]),
            value_v=float(spec["value_v"]),
            output_mode=str(spec.get("output_mode", "amplified")),
            enabled=bool(spec.get("enabled", True)),
        )

    digital_channels: dict[str, DigitalChannelConfig] = {}
    for name, spec in raw["digital_channels"].items():
        digital_channels[name] = DigitalChannelConfig(
            name=name,
            fem=int(spec["fem"]),
            do_port=int(spec["do_port"]),
            delay_ns=int(spec.get("delay_ns", 0)),
            buffer_ns=int(spec.get("buffer_ns", 0)),
        )

    t_raw = raw["timings_ms"]
    timings = TimingsConfig(
        init_delay_ms=float(t_raw["init_delay_ms"]),
        settle_ms=float(t_raw["settle_ms"]),
        coreshellloadtime_ms=float(t_raw["coreshellloadtime_ms"]),
        post_load_gap_ms=float(t_raw["post_load_gap_ms"]),
        cooltime_ms=float(t_raw["cooltime_ms"]),
        overlaptime_ms=float(t_raw["overlaptime_ms"]),
        release_to_move_ms=float(t_raw["release_to_move_ms"]),
        blueshellback_ms=float(t_raw["blueshellback_ms"]),
        lattice_move_ms=float(t_raw["lattice_move_ms"]),
        tweezerramptime_ms=float(t_raw["tweezerramptime_ms"]),
        post_transfer_hold_ms=float(t_raw["post_transfer_hold_ms"]),
        hold_time_ms=float(t_raw["hold_time_ms"]),
        shutter_open_ms=float(t_raw["shutter_open_ms"]),
        blueimgtime_ms=float(t_raw["blueimgtime_ms"]),
        post_img_gap_ms=float(t_raw["post_img_gap_ms"]),
        camera_readout_ms=float(t_raw["camera_readout_ms"]),
        bg_tweezer_ramp_ms=float(t_raw["bg_tweezer_ramp_ms"]),
        bg_pre_hold_ms=float(t_raw["bg_pre_hold_ms"]),
        reset_wait_ms=float(t_raw["reset_wait_ms"]),
        end_pad_ms=float(t_raw["end_pad_ms"]),
        galvo_ramp_ms=float(t_raw["galvo_ramp_ms"]),
    )

    lm_raw = raw["lattice_move"]
    lattice_move = LatticeMoveConfig(
        deviation_hz=int(lm_raw["deviation_hz"]),
        rise_ms=float(lm_raw["rise_ms"]),
        distance_cm=float(lm_raw["distance_cm"]),
        wavelength_nm=float(lm_raw["wavelength_nm"]),
        start_offset_ms=float(lm_raw.get("start_offset_ms", 0.0)),
    )

    settings = TweezerLoadingSettings(
        controller=str(raw["controller"]),
        lf_fem_slots=tuple(int(s) for s in raw["lf_fem_slots"]),
        arb_ramp_comp_cc=int(raw.get("arb_ramp_comp_cc", 0)),
        sync=sync,
        rf_channels=rf_channels,
        dc_channels=dc_channels,
        digital_channels=digital_channels,
        timings=timings,
        lattice_move=lattice_move,
    )
    settings.validate()
    return settings


def build_qua_config(settings: TweezerLoadingSettings | None = None) -> dict[str, Any]:
    """Build the OPX1000 QUA configuration dictionary for the tweezer loading module."""
    cfg = settings if settings is not None else load_settings()
    cfg.validate()

    fems: dict[int, dict[str, Any]] = {
        slot: {
            "type": "LF",
            "analog_outputs": {},
            "digital_outputs": {},
        }
        for slot in cfg.lf_fem_slots
    }

    if cfg.sync.enabled:
        fems[cfg.sync.fem]["digital_inputs"] = {
            cfg.sync.di_port: {
                "threshold": float(cfg.sync.threshold_v),
                "polarity": cfg.sync.polarity,
                "deadtime": int(cfg.sync.deadtime_ns),
            }
        }

    elements: dict[str, dict[str, Any]] = {}
    pulses: dict[str, dict[str, Any]] = {
        "ttl_high": {
            "operation": "control",
            "length": BASE_PULSE_NS,
            "digital_marker": "ON",
        },
        "zero_pulse": {
            "operation": "control",
            "length": BASE_PULSE_NS,
            "waveforms": {"single": "zero_wf"},
        },
    }
    waveforms: dict[str, dict[str, Any]] = {
        "zero_wf": {"type": "constant", "sample": 0.0},
    }

    for mode, ceiling_v in MAX_AMPLITUDE_V.items():
        const_wf = f"const_{mode}_wf"
        const_pulse = f"const_{mode}_pulse"
        waveforms[const_wf] = {"type": "constant", "sample": ceiling_v}
        pulses[const_pulse] = {
            "operation": "control",
            "length": BASE_PULSE_NS,
            "waveforms": {"single": const_wf},
        }
        ramp_wf = f"ramp_1000ns_{mode}_wf"
        ramp_pulse = f"ramp_1000ns_{mode}_pulse"
        waveforms[ramp_wf] = {
            "type": "arbitrary",
            "samples": [ceiling_v * (i + 1) / RAMP_BASE_NS for i in range(RAMP_BASE_NS)],
        }
        pulses[ramp_pulse] = {
            "operation": "control",
            "length": RAMP_BASE_NS,
            "waveforms": {"single": ramp_wf},
        }

    for name in RF_CHANNEL_NAMES:
        ch = cfg.rf_channels[name]
        fems[ch.fem]["analog_outputs"][ch.ao_port] = {
            "offset": 0.0,
            "sampling_rate": 1e9,
            "output_mode": ch.output_mode,
            "upsampling_mode": ch.upsampling_mode,
        }
        elem: dict[str, Any] = {
            "singleInput": {"port": (cfg.controller, ch.fem, ch.ao_port)},
            "intermediate_frequency": int(ch.frequency_hz),
            "operations": {"on": f"const_{ch.output_mode}_pulse"},
            "core": name,
        }
        if name in STICKY_RF_CHANNELS:
            elem["sticky"] = {"analog": True, "duration": STICKY_RAMP_TO_ZERO_NS}
            elem["operations"]["ramp_arb"] = f"ramp_1000ns_{ch.output_mode}_pulse"
            elem["operations"]["stamp"] = "zero_pulse"
        elements[name] = elem

    for name in DC_CHANNEL_NAMES:
        ch = cfg.dc_channels[name]
        fems[ch.fem]["analog_outputs"][ch.ao_port] = {
            "offset": 0.0,
            "sampling_rate": 1e9,
            "output_mode": ch.output_mode,
            "upsampling_mode": "pulse",
        }
        elements[name] = {
            "singleInput": {"port": (cfg.controller, ch.fem, ch.ao_port)},
            "intermediate_frequency": 0,
            "operations": {
                "on": f"const_{ch.output_mode}_pulse",
                "ramp_arb": f"ramp_1000ns_{ch.output_mode}_pulse",
                "stamp": "zero_pulse",
            },
            "sticky": {"analog": True, "duration": STICKY_RAMP_TO_ZERO_NS},
            "core": name,
        }

    for name in DIGITAL_CHANNEL_NAMES:
        ch = cfg.digital_channels[name]
        fems[ch.fem]["digital_outputs"][ch.do_port] = {}
        elements[name] = {
            "digitalInputs": {
                "ttl": {
                    "port": (cfg.controller, ch.fem, ch.do_port),
                    "delay": int(ch.delay_ns),
                    "buffer": int(ch.buffer_ns),
                }
            },
            "operations": {"on": "ttl_high"},
            "core": name,
        }

    return {
        "controllers": {
            cfg.controller: {
                "type": "opx1000",
                "fems": fems,
            }
        },
        "elements": elements,
        "pulses": pulses,
        "waveforms": waveforms,
        "digital_waveforms": {
            "ON": {"samples": [(1, 0)]},
        },
    }
