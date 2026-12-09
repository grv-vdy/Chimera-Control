"""QM master hardware file: channel types, ports, limits, and the OPX1000 QUA config.

Channel types
-------------
``rf``         Non-sticky RF tone. Its only controls are amplitude (0 V = fully off) and frequency.
               Supports ``amp:``, ``freq:`` and ``freqramp:`` (linear chirp).
``rf_sticky``  Sticky RF tone (holds its envelope level). Supports ``amp:``, ``ampramp:`` and ``freq:``.
``dc``         Plain DC voltage (IF = 0, sticky). ``gain`` is an external amplifier gain: script and panel
               values are the voltage *at the device*, the LF-FEM outputs ``value / gain``.
``digital``    Digital output. Supports ``on:`` / ``off:``.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

DEFAULT_HARDWARE_PATH = Path(__file__).resolve().parents[2] / "qm_hardware.json"

CHANNEL_TYPES = ("rf", "rf_sticky", "dc", "digital")
STICKY_TYPES = frozenset({"rf_sticky", "dc"})
RF_TYPES = frozenset({"rf", "rf_sticky"})
ANALOG_TYPES = frozenset({"rf", "rf_sticky", "dc"})

ALLOWED_LF_FEM_SLOTS = frozenset(range(1, 9))
MAX_CORES_PER_FEM = 16
MAX_AO_PORT = 8
MAX_DO_PORT = 8
MAX_DI_PORT = 2
MAX_AMPLITUDE_V: dict[str, float] = {"direct": 0.5, "amplified": 2.5}
IF_MIN_HZ = 0
IF_MAX_HZ = 350_000_000

NS_PER_CC = 4
MIN_PULSE_CC = 4  # 16 ns minimum pulse / wait
BASE_PULSE_NS = MIN_PULSE_CC * NS_PER_CC
STICKY_RAMP_TO_ZERO_NS = 16
RAMP_TO_ZERO_WALL_CC = 8  # ramp_to_zero(el, 4) occupies 8 cc on LF-FEM (4 ramp + 4 reset)
RAMP_BASE_NS = 1_000  # arbitrary 0 -> full-scale ramp pulse, stretched with duration=...
RAMP_BASE_CC = RAMP_BASE_NS // NS_PER_CC
MAX_SLICE_CC = 16_000_000  # keep every single wait/play < 2^24 cc (~67 ms)


@dataclass(frozen=True)
class Channel:
    name: str
    type: str
    fem: int
    port: int
    frequency_mhz: float = 0.0
    output_mode: str = "direct"
    upsampling_mode: str = "mw"
    gain: float = 1.0
    delay_ns: int = 0
    buffer_ns: int = 0

    @property
    def sticky(self) -> bool:
        return self.type in STICKY_TYPES

    @property
    def is_rf(self) -> bool:
        return self.type in RF_TYPES

    @property
    def is_analog(self) -> bool:
        return self.type in ANALOG_TYPES

    @property
    def max_output_v(self) -> float:
        return MAX_AMPLITUDE_V[self.output_mode]

    @property
    def max_value_v(self) -> float:
        """Largest |value| a script/panel may request (volts at the device for DC)."""
        return self.max_output_v * (self.gain if self.type == "dc" else 1.0)

    def scale(self, value_v: float) -> float:
        """amp() factor applied to the full-scale constant / ramp pulse for ``value_v``."""
        return value_v / self.max_value_v

    def check_value(self, value_v: float, *, where: str) -> None:
        if self.is_rf:
            if not (0.0 <= value_v <= self.max_value_v):
                raise ValueError(
                    f"{where}: {self.name} RF amplitude {value_v:g} V outside 0..{self.max_value_v:g} V "
                    f"({self.output_mode} mode)"
                )
        elif self.type == "dc":
            if abs(value_v) > self.max_value_v + 1e-12:
                raise ValueError(
                    f"{where}: {self.name} DC value {value_v:g} V outside +/-{self.max_value_v:g} V "
                    f"(+/-{self.max_output_v:g} V output x gain {self.gain:g})"
                )

    def check_freq_hz(self, freq_hz: int, *, where: str) -> None:
        if not (IF_MIN_HZ <= freq_hz <= IF_MAX_HZ):
            raise ValueError(
                f"{where}: {self.name} frequency {freq_hz / 1e6:g} MHz outside "
                f"{IF_MIN_HZ / 1e6:g}..{IF_MAX_HZ / 1e6:g} MHz"
            )

    @property
    def default_freq_hz(self) -> int:
        return round(self.frequency_mhz * 1e6)


@dataclass(frozen=True)
class SyncConfig:
    enabled: bool = False
    fem: int = 1
    di_port: int = 1
    threshold_v: float = 0.5
    polarity: str = "RISING"
    deadtime_ns: int = 4


@dataclass(frozen=True)
class Hardware:
    host: str
    cluster_name: str
    controller: str
    lf_fem_slots: tuple[int, ...]
    sync: SyncConfig
    channels: dict[str, Channel]

    def __getitem__(self, name: str) -> Channel:
        try:
            return self.channels[name]
        except KeyError:
            raise ValueError(f"unknown QM channel {name!r}") from None

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self.channels)

    def of_type(self, *types: str) -> tuple[str, ...]:
        return tuple(n for n, c in self.channels.items() if c.type in types)

    @property
    def sticky_names(self) -> tuple[str, ...]:
        return tuple(n for n, c in self.channels.items() if c.sticky)

    def validate(self) -> None:
        if not self.controller:
            raise ValueError("controller must be a non-empty string")
        fems = set(self.lf_fem_slots)
        if not fems or not fems <= ALLOWED_LF_FEM_SLOTS:
            raise ValueError(f"lf_fem_slots must be a non-empty subset of 1..8, got {self.lf_fem_slots}")
        used_ao: dict[tuple[int, int], str] = {}
        used_do: dict[tuple[int, int], str] = {}
        cores: Counter[int] = Counter()
        for name, ch in self.channels.items():
            if name != name.lower() or not name.replace("_", "").isalnum():
                raise ValueError(f"channel name {name!r} must be lower-case letters, digits and _")
            if ch.type not in CHANNEL_TYPES:
                raise ValueError(f"{name}: type must be one of {CHANNEL_TYPES}, got {ch.type!r}")
            if ch.fem not in fems:
                raise ValueError(f"{name}: fem {ch.fem} not in lf_fem_slots {sorted(fems)}")
            if ch.type == "digital":
                if not 1 <= ch.port <= MAX_DO_PORT:
                    raise ValueError(f"{name}: digital port must be 1..{MAX_DO_PORT}, got {ch.port}")
                if (ch.fem, ch.port) in used_do:
                    raise ValueError(f"duplicate DO port FEM{ch.fem} DO{ch.port} ({used_do[(ch.fem, ch.port)]}, {name})")
                used_do[(ch.fem, ch.port)] = name
                if ch.delay_ns < 0 or ch.buffer_ns < 0:
                    raise ValueError(f"{name}: delay_ns / buffer_ns must be >= 0")
            else:
                if not 1 <= ch.port <= MAX_AO_PORT:
                    raise ValueError(f"{name}: analog port must be 1..{MAX_AO_PORT}, got {ch.port}")
                if (ch.fem, ch.port) in used_ao:
                    raise ValueError(f"duplicate AO port FEM{ch.fem} AO{ch.port} ({used_ao[(ch.fem, ch.port)]}, {name})")
                used_ao[(ch.fem, ch.port)] = name
                if ch.output_mode not in MAX_AMPLITUDE_V:
                    raise ValueError(f"{name}: output_mode must be one of {sorted(MAX_AMPLITUDE_V)}")
                if ch.is_rf:
                    if ch.upsampling_mode not in {"mw", "pulse"}:
                        raise ValueError(f"{name}: upsampling_mode must be 'mw' or 'pulse'")
                    ch.check_freq_hz(ch.default_freq_hz, where="hardware file")
                if ch.type == "dc" and not ch.gain > 0:
                    raise ValueError(f"{name}: gain must be > 0")
            cores[ch.fem] += 1
        for fem, n in cores.items():
            if n > MAX_CORES_PER_FEM:
                raise ValueError(f"LF-FEM slot {fem} uses {n} cores (> {MAX_CORES_PER_FEM})")
        if self.sync.enabled:
            if self.sync.fem not in fems or not 1 <= self.sync.di_port <= MAX_DI_PORT:
                raise ValueError("sync: fem / di_port invalid")
            if self.sync.polarity not in {"RISING", "FALLING"}:
                raise ValueError("sync.polarity must be RISING or FALLING")
            if not self.digital_names:
                raise ValueError("sync needs at least one digital channel to wait on")

    @property
    def digital_names(self) -> tuple[str, ...]:
        return self.of_type("digital")


def load_hardware(path: str | Path | None = None) -> Hardware:
    p = Path(path) if path else DEFAULT_HARDWARE_PATH
    raw = json.loads(p.read_text(encoding="utf-8"))
    return hardware_from_dict(raw)


def hardware_from_dict(raw: dict[str, Any]) -> Hardware:
    opx = raw.get("opx", {})
    s = raw.get("sync", {})
    channels: dict[str, Channel] = {}
    for name, spec in raw["channels"].items():
        t = str(spec["type"])
        channels[name] = Channel(
            name=name,
            type=t,
            fem=int(spec["fem"]),
            port=int(spec["port"]),
            frequency_mhz=float(spec.get("frequency_mhz", 0.0)),
            output_mode=str(spec.get("output_mode", "amplified" if t == "dc" else "direct")),
            upsampling_mode=str(spec.get("upsampling_mode", "mw" if t in RF_TYPES else "pulse")),
            gain=float(spec.get("gain", 1.0)),
            delay_ns=int(spec.get("delay_ns", 0)),
            buffer_ns=int(spec.get("buffer_ns", 0)),
        )
    hw = Hardware(
        host=str(opx.get("host", "")),
        cluster_name=str(opx.get("cluster_name", "")),
        controller=str(raw.get("controller", "con1")),
        lf_fem_slots=tuple(int(x) for x in raw["lf_fem_slots"]),
        sync=SyncConfig(
            enabled=bool(s.get("enabled", False)),
            fem=int(s.get("fem", 1)),
            di_port=int(s.get("di_port", 1)),
            threshold_v=float(s.get("threshold_v", 0.5)),
            polarity=str(s.get("polarity", "RISING")),
            deadtime_ns=int(s.get("deadtime_ns", 4)),
        ),
        channels=channels,
    )
    hw.validate()
    return hw


def build_qua_config(hw: Hardware) -> dict[str, Any]:
    """OPX1000 QUA configuration: one element (and core) per channel."""
    fems: dict[int, dict[str, Any]] = {
        slot: {"type": "LF", "analog_outputs": {}, "digital_outputs": {}} for slot in hw.lf_fem_slots
    }
    if hw.sync.enabled:
        fems[hw.sync.fem]["digital_inputs"] = {
            hw.sync.di_port: {
                "threshold": float(hw.sync.threshold_v),
                "polarity": hw.sync.polarity,
                "deadtime": int(hw.sync.deadtime_ns),
            }
        }
    pulses: dict[str, Any] = {
        "ttl_high": {"operation": "control", "length": BASE_PULSE_NS, "digital_marker": "ON"},
    }
    waveforms: dict[str, Any] = {}
    for mode, ceiling in MAX_AMPLITUDE_V.items():
        waveforms[f"const_{mode}_wf"] = {"type": "constant", "sample": ceiling}
        pulses[f"const_{mode}_pulse"] = {
            "operation": "control",
            "length": BASE_PULSE_NS,
            "waveforms": {"single": f"const_{mode}_wf"},
        }
        waveforms[f"ramp_{mode}_wf"] = {
            "type": "arbitrary",
            "samples": [ceiling * (i + 1) / RAMP_BASE_NS for i in range(RAMP_BASE_NS)],
        }
        pulses[f"ramp_{mode}_pulse"] = {
            "operation": "control",
            "length": RAMP_BASE_NS,
            "waveforms": {"single": f"ramp_{mode}_wf"},
        }

    elements: dict[str, Any] = {}
    for name, ch in hw.channels.items():
        if ch.type == "digital":
            fems[ch.fem]["digital_outputs"][ch.port] = {}
            elements[name] = {
                "digitalInputs": {
                    "ttl": {
                        "port": (hw.controller, ch.fem, ch.port),
                        "delay": ch.delay_ns,
                        "buffer": ch.buffer_ns,
                    }
                },
                "operations": {"on": "ttl_high"},
                "core": name,
            }
            continue
        fems[ch.fem]["analog_outputs"][ch.port] = {
            "offset": 0.0,
            "sampling_rate": 1e9,
            "output_mode": ch.output_mode,
            "upsampling_mode": ch.upsampling_mode,
        }
        el: dict[str, Any] = {
            "singleInput": {"port": (hw.controller, ch.fem, ch.port)},
            "intermediate_frequency": ch.default_freq_hz if ch.is_rf else 0,
            "operations": {"on": f"const_{ch.output_mode}_pulse"},
            "core": name,
        }
        if ch.sticky:
            el["sticky"] = {"analog": True, "duration": STICKY_RAMP_TO_ZERO_NS}
            el["operations"]["ramp"] = f"ramp_{ch.output_mode}_pulse"
        elements[name] = el

    return {
        "controllers": {hw.controller: {"type": "opx1000", "fems": fems}},
        "elements": elements,
        "pulses": pulses,
        "waveforms": waveforms,
        "digital_waveforms": {"ON": {"samples": [(1, 0)]}},
    }
