"""Static (manual) channel values - the QM counterpart of Chimera's TTL / DAC panels.

Every shot starts from the static state (channels a script never touches keep their static values
during a run), and after a run or an abort the bridge re-applies the static state with a hold
program that runs until the next run.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from chimera_qm.hardware import MAX_SLICE_CC, MIN_PULSE_CC, Hardware

HOLD_CHUNK_CC = 1_000_000  # 4 ms per infinite-loop iteration


@dataclass
class ChannelStatic:
    amp_v: float = 0.0  # rf / rf_sticky
    freq_hz: int = 0  # rf / rf_sticky
    value_v: float = 0.0  # dc (volts at the device)
    on: bool = False  # digital


@dataclass
class StaticState:
    channels: dict[str, ChannelStatic] = field(default_factory=dict)

    @classmethod
    def default(cls, hw: Hardware) -> StaticState:
        return cls({n: ChannelStatic(freq_hz=c.default_freq_hz) for n, c in hw.channels.items()})

    def update(self, hw: Hardware, raw: dict[str, Any]) -> None:
        """Apply ``{"ch": {"amp": V, "freq": MHz, "v": V, "on": bool}}`` (partial updates allowed)."""
        new = {n: ChannelStatic(**vars(s)) for n, s in self.channels.items()}
        for name, spec in raw.items():
            ch = hw[name.lower()]
            st = new[ch.name]
            where = f"static {ch.name}"
            if ch.is_rf:
                if "amp" in spec:
                    st.amp_v = float(spec["amp"])
                    ch.check_value(st.amp_v, where=where)
                if "freq" in spec:
                    st.freq_hz = round(float(spec["freq"]) * 1e6)
                    ch.check_freq_hz(st.freq_hz, where=where)
                bad = set(spec) - {"amp", "freq"}
            elif ch.type == "dc":
                if "v" in spec:
                    st.value_v = float(spec["v"])
                    ch.check_value(st.value_v, where=where)
                bad = set(spec) - {"v"}
            else:
                if "on" in spec:
                    st.on = bool(spec["on"])
                bad = set(spec) - {"on"}
            if bad:
                raise ValueError(f"{where}: unsupported field(s) {sorted(bad)} for {ch.type} channel")
        self.channels = new

    def to_dict(self, hw: Hardware) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for n, c in hw.channels.items():
            s = self.channels[n]
            if c.is_rf:
                out[n] = {"amp": s.amp_v, "freq": s.freq_hz / 1e6}
            elif c.type == "dc":
                out[n] = {"v": s.value_v}
            else:
                out[n] = {"on": s.on}
        return out


def build_hold_program(hw: Hardware, static: StaticState):
    """QUA program that sets every channel to its static value and holds it until halted."""
    from qm.qua import align, amp, infinite_loop_, play, program, ramp_to_zero, update_frequency, wait

    names = hw.names
    with program() as prog:
        for n in hw.sticky_names:
            ramp_to_zero(n, MIN_PULSE_CC)
        for n, c in hw.channels.items():
            s = static.channels[n]
            if c.is_rf:
                update_frequency(n, s.freq_hz)
            if c.sticky:
                level = s.amp_v if c.is_rf else s.value_v
                if level != 0.0:
                    play("on" * amp(c.scale(level)), n, duration=MIN_PULSE_CC)
        align(*names)
        with infinite_loop_():
            for n, c in hw.channels.items():
                s = static.channels[n]
                if c.type == "rf" and s.amp_v != 0.0:
                    play("on" * amp(c.scale(s.amp_v)), n, duration=HOLD_CHUNK_CC)
                elif c.type == "digital" and s.on:
                    play("on", n, duration=HOLD_CHUNK_CC)
                else:
                    wait(HOLD_CHUNK_CC, n)
    assert HOLD_CHUNK_CC <= MAX_SLICE_CC
    return prog
