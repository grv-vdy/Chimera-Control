"""Shot description exchanged between Chimera and the QM bridge (see PROTOCOL.md).

A shot is a list of timed commands whose times and values may depend on *expressions*. Chimera
evaluates every expression for every variation with its own parameter system and sends the numbers;
the bridge never needs to know the variable names. This mirrors Chimera's ``timeType``: a time is a
constant (ms) plus a sum of expressions (ms).

    {
      "exprs": ["coreshellloadtime", "(44-blueshellback)"],      # text, for logs/errors only
      "variations": [[5000, 36], [6000, 36]],                    # one row per variation
      "reps": 3,
      "commands": [
        {"op": "amp", "ch": "blue2dmot", "t": {"ms": 1}, "v": 0.2},
        {"op": "dacramp", "ch": "galvo1", "t": {"ms": 1}, "a": 0, "b": {"x": 4}, "dur": {"ms": 10}},
        {"op": "on", "ch": "nrshutter", "t": {"ms": 101, "x": [0]}}
      ],
      "end": {"ms": 308.001, "x": [0, 1]}
    }
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from chimera_qm.hardware import NS_PER_CC, Hardware

# op -> (channel types allowed, value fields, has duration)
OPS: dict[str, tuple[frozenset[str], tuple[str, ...], bool]] = {
    "on": (frozenset({"digital"}), (), False),
    "off": (frozenset({"digital"}), (), False),
    "amp": (frozenset({"rf", "rf_sticky"}), ("v",), False),
    "ampramp": (frozenset({"rf_sticky"}), ("a", "b"), True),
    "freq": (frozenset({"rf", "rf_sticky"}), ("f",), False),
    "freqramp": (frozenset({"rf"}), ("a", "b"), True),
    "dac": (frozenset({"dc"}), ("v",), False),
    "dacramp": (frozenset({"dc"}), ("a", "b"), True),
}
FREQ_OPS = frozenset({"freq", "freqramp"})
RAMP_OPS = frozenset({"ampramp", "freqramp", "dacramp"})


@dataclass(frozen=True)
class TimeRef:
    ms: float = 0.0
    x: tuple[int, ...] = ()

    def eval_ms(self, row: list[float]) -> float:
        return self.ms + sum(row[i] for i in self.x)


@dataclass(frozen=True)
class ValueRef:
    c: float = 0.0
    x: int | None = None

    def eval(self, row: list[float]) -> float:
        return row[self.x] if self.x is not None else self.c


@dataclass(frozen=True)
class Command:
    index: int
    op: str
    ch: str
    t: TimeRef
    values: dict[str, ValueRef]
    dur: TimeRef | None = None
    line: int | None = None  # source line, for error messages

    def where(self) -> str:
        loc = f" (script line {self.line})" if self.line else ""
        return f"command #{self.index} '{self.op}: {self.ch}'{loc}"


@dataclass
class Shot:
    exprs: list[str]
    variations: list[list[float]]
    reps: int
    commands: list[Command]
    end: TimeRef
    warnings: list[str] = field(default_factory=list)

    @property
    def n_var(self) -> int:
        return len(self.variations)


def _time_ref(raw: Any, n_expr: int, what: str) -> TimeRef:
    if isinstance(raw, (int, float)):
        return TimeRef(float(raw))
    x = tuple(int(i) for i in raw.get("x", ()))
    for i in x:
        if not 0 <= i < n_expr:
            raise ValueError(f"{what}: expression index {i} out of range")
    return TimeRef(float(raw.get("ms", 0.0)), x)


def _value_ref(raw: Any, n_expr: int, what: str) -> ValueRef:
    if isinstance(raw, (int, float)):
        return ValueRef(float(raw))
    if "x" in raw:
        i = int(raw["x"])
        if not 0 <= i < n_expr:
            raise ValueError(f"{what}: expression index {i} out of range")
        return ValueRef(x=i)
    return ValueRef(float(raw.get("c", 0.0)))


def shot_from_dict(raw: dict[str, Any], hw: Hardware) -> Shot:
    exprs = [str(e) for e in raw.get("exprs", [])]
    n_expr = len(exprs)
    variations = [[float(v) for v in row] for row in raw.get("variations", [[]])]
    if not variations:
        variations = [[]]
    for i, row in enumerate(variations):
        if len(row) != n_expr:
            raise ValueError(f"variation {i} has {len(row)} values, expected {n_expr}")
    reps = int(raw.get("reps", 1))
    if reps < 1:
        raise ValueError(f"reps must be >= 1, got {reps}")
    cmds: list[Command] = []
    for i, c in enumerate(raw.get("commands", [])):
        op = str(c["op"]).lower()
        ch = str(c["ch"]).lower()
        if op not in OPS:
            raise ValueError(f"command #{i}: unknown op {op!r} (known: {', '.join(OPS)})")
        types, fields, has_dur = OPS[op]
        chan = hw[ch]
        what = f"command #{i} '{op}: {ch}'"
        if chan.type not in types:
            hint = ""
            if op in {"on", "off"} and chan.is_rf:
                hint = " - RF channels have no on/off; use 'amp: ch 0' to turn the tone off"
            elif op == "dac" and chan.is_rf:
                hint = " - use 'amp:' for RF amplitude"
            elif op == "ampramp" and chan.type == "rf":
                hint = " - amplitude ramps need a channel of type rf_sticky in qm_hardware.json"
            elif op == "freqramp" and chan.type == "rf_sticky":
                hint = " - frequency ramps need a channel of type rf in qm_hardware.json"
            raise ValueError(f"{what}: not allowed on {chan.type} channel{hint}")
        values = {f: _value_ref(c[f], n_expr, what) for f in fields}
        dur = _time_ref(c["dur"], n_expr, what) if has_dur else None
        cmds.append(
            Command(
                index=i,
                op=op,
                ch=ch,
                t=_time_ref(c["t"], n_expr, what),
                values=values,
                dur=dur,
                line=c.get("line"),
            )
        )
    return Shot(
        exprs=exprs,
        variations=variations,
        reps=reps,
        commands=cmds,
        end=_time_ref(raw["end"], n_expr, "end"),
    )


def ms_to_cc(ms: float, warnings: list[str] | None, what: str) -> int:
    """Convert ms to 4 ns clock cycles (rounded), warning when off the 4 ns grid."""
    cc_f = ms * 1e6 / NS_PER_CC
    cc = round(cc_f)
    if warnings is not None and abs(cc_f - cc) > 1e-6:
        msg = f"{what}: {ms:g} ms is not a multiple of 4 ns; rounded to {cc * NS_PER_CC} ns"
        if msg not in warnings:
            warnings.append(msg)
    return cc


def mhz_to_hz(mhz: float) -> int:
    return round(mhz * 1e6)
