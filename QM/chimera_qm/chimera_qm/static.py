"""Static (manual) channel values - the QM counterpart of Chimera's TTL / DAC panels.

Every shot starts from the static state (channels a script never touches keep their static values
during a run), and after a run or an abort the bridge re-applies the static state with a hold
program that runs until the next run.

The hold program is *live* (like customer-jila-ak 00_output_control's CW bank, but with the QUA IO
variables instead of quarc.Shared): every HOLD_CHUNK_CC it polls IO1 for a new command word
``seq << 7 | channel << 2 | field`` and takes the value from IO2, so a single panel edit is applied in
place within a few ms, without recompiling or restarting anything. Fields: 0 = amplitude / DC level as
signed 2^-16 counts of the channel's full scale, 1 = frequency in Hz, 2 = digital on (0/1). After
applying a command the program saves the word to the ``ack`` stream.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from chimera_qm.hardware import MAX_SLICE_CC, MIN_PULSE_CC, Hardware

HOLD_CHUNK_CC = 500_000  # 2 ms per hold-loop iteration (= IO poll period, as BANK_WAIT_NS in the CW bank)
COUNTS_PER_SCALE = 2**16
FIELD_LEVEL, FIELD_FREQ, FIELD_ON = 0, 1, 2
MAX_LIVE_CHANNELS = 32  # 5-bit channel index in the command word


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

    def copy(self) -> StaticState:
        return StaticState({n: ChannelStatic(**vars(s)) for n, s in self.channels.items()})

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


def scale_counts(scale: float) -> int:
    """Full-scale fraction -> signed 2^-16 counts (the DAC grid), as sent over IO2."""
    return int(round(scale * COUNTS_PER_SCALE))


def encode_command(seq: int, channel: int, fld: int) -> int:
    if not 0 <= channel < MAX_LIVE_CHANNELS:
        raise ValueError(f"channel index {channel} out of range")
    return ((seq & 0xFFFFF) << 7) | (channel << 2) | fld


def live_writes(hw: Hardware, old: StaticState, new: StaticState) -> list[tuple[int, int, int]]:
    """(channel index, field, IO2 value) for every value that differs between two static states."""
    out: list[tuple[int, int, int]] = []
    for idx, (n, c) in enumerate(hw.channels.items()):
        a, b = old.channels[n], new.channels[n]
        if c.is_rf:
            if c.scale(a.amp_v) != c.scale(b.amp_v):
                out.append((idx, FIELD_LEVEL, scale_counts(c.scale(b.amp_v))))
            if a.freq_hz != b.freq_hz:
                out.append((idx, FIELD_FREQ, int(b.freq_hz)))
        elif c.type == "dc":
            if a.value_v != b.value_v:
                out.append((idx, FIELD_LEVEL, scale_counts(c.scale(b.value_v))))
        elif a.on != b.on:
            out.append((idx, FIELD_ON, int(b.on)))
    return out


def build_hold_program(hw: Hardware, static: StaticState):
    """Live QUA program: start at the static values, then hold them and apply IO1/IO2 edits until halted."""
    from qm.qua import (
        IO1,
        IO2,
        Cast,
        align,
        amp,
        assign,
        case_,
        declare,
        declare_stream,
        else_,
        fixed,
        if_,
        infinite_loop_,
        play,
        program,
        ramp_to_zero,
        save,
        stream_processing,
        switch_,
        update_frequency,
        wait,
    )

    chans = list(hw.channels.items())
    if len(chans) > MAX_LIVE_CHANNELS:
        raise ValueError(f"live hold supports at most {MAX_LIVE_CHANNELS} channels")
    names = hw.names
    with program() as prog:
        cmd = declare(int)
        last = declare(int)
        val = declare(int)
        fld = declare(int)
        tgt = declare(fixed)
        d1 = declare(fixed)
        d2 = declare(fixed)
        ack = declare_stream()
        level: dict = {}
        freq: dict = {}
        on: dict = {}
        pend: dict = {}
        for n, c in chans:
            s = static.channels[n]
            if c.is_analog:
                # snapped to the 2^-16 grid so live deltas stay exact
                v = s.amp_v if c.is_rf else s.value_v
                level[n] = declare(fixed, value=scale_counts(c.scale(v)) / COUNTS_PER_SCALE)
            if c.is_rf:
                freq[n] = declare(int, value=int(s.freq_hz))
            if c.type == "digital":
                on[n] = declare(bool, value=bool(s.on))
            if c.sticky:
                pend[n] = declare(fixed, value=0.0)

        # 0. Start from a clean state: sticky outputs to 0, then to their static levels.
        for n in hw.sticky_names:
            ramp_to_zero(n, MIN_PULSE_CC)
        for n, c in chans:
            if c.is_rf:
                update_frequency(n, freq[n])
            if c.sticky:
                play("on" * amp(level[n]), n, duration=MIN_PULSE_CC)
        align(*names)
        # A command left in IO1 by an earlier job must not be replayed.
        assign(last, IO1)

        with infinite_loop_():
            # 1. Poll for a new command (QUA ints have no !=).
            assign(cmd, IO1)
            with if_((cmd > last) | (cmd < last)):
                assign(last, cmd)
                assign(val, IO2)
                assign(fld, cmd & 3)
                with switch_((cmd >> 2) & 31):
                    for idx, (n, c) in enumerate(chans):
                        with case_(idx):
                            if c.is_analog:
                                with if_(fld == FIELD_LEVEL):
                                    # signed 2^-16 counts -> fixed (Q4.28): << 12
                                    assign(tgt, Cast.unsafe_cast_fixed(val << 12))
                                    if c.sticky:
                                        assign(pend[n], pend[n] + tgt - level[n])
                                    assign(level[n], tgt)
                            if c.is_rf:
                                with if_(fld == FIELD_FREQ):
                                    assign(freq[n], val)
                            if c.type == "digital":
                                with if_(fld == FIELD_ON):
                                    assign(on[n], val > 0)
                save(cmd, ack)

            # 2. Hold for one chunk. Every branch takes exactly HOLD_CHUNK_CC on every element, so the
            #    timeline is deterministic and no align is needed inside the loop.
            for n, c in chans:
                if c.is_rf:
                    update_frequency(n, freq[n], keep_phase=True)
                if c.type == "rf":
                    play("on" * amp(level[n]), n, duration=HOLD_CHUNK_CC)
                elif c.sticky:
                    with if_((pend[n] > 0.0) | (pend[n] < 0.0)):
                        # amp() takes [-2, 2): split |delta| > 1 (e.g. -full -> +full) into two plays
                        with if_(pend[n] > 1.0):
                            assign(d1, 1.0)
                        with else_():
                            with if_(pend[n] < -1.0):
                                assign(d1, -1.0)
                            with else_():
                                assign(d1, pend[n])
                        assign(d2, pend[n] - d1)
                        play("on" * amp(d1), n, duration=MIN_PULSE_CC)
                        play("on" * amp(d2), n, duration=MIN_PULSE_CC)
                        wait(HOLD_CHUNK_CC - 2 * MIN_PULSE_CC, n)
                        assign(pend[n], 0.0)
                    with else_():
                        wait(HOLD_CHUNK_CC, n)
                else:
                    with if_(on[n]):
                        play("on", n, duration=HOLD_CHUNK_CC)
                    with else_():
                        wait(HOLD_CHUNK_CC, n)

        with stream_processing():
            ack.save("ack")
    assert HOLD_CHUNK_CC <= MAX_SLICE_CC
    return prog
