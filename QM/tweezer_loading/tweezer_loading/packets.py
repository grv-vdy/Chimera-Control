"""QuARC wire packet, OPC InterfaceSpec, and host/QUA helpers for shot-by-shot sweeps."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

import quarc
from qm.qua import assign

from tweezer_loading.config import (
    DC_CHANNEL_NAMES,
    RF_CHANNEL_NAMES,
    SWEEPABLE_TIMINGS,
    TweezerLoadingSettings,
    ms_to_cc,
)
from tweezer_loading.timeline import TIMELINE_ANALOG, ShotParams

NUM_SWEEP_TIMINGS = len(SWEEPABLE_TIMINGS)
NUM_RF_CHANNELS = len(RF_CHANNEL_NAMES)
NUM_ANALOG_CHANNELS = len(TIMELINE_ANALOG)


class ShotParamsPacket(quarc.Packet):
    """Single-packet shot override (32 scalars total; OPNIC budget is 1,021 scalars)."""

    timings_cc: quarc.Array[int, NUM_SWEEP_TIMINGS]
    amp_scale: quarc.Array[float, NUM_ANALOG_CHANNELS]
    rf_freq_hz: quarc.Array[int, NUM_RF_CHANNELS]


@quarc.InterfaceSpec
class ShotParamSource:
    """Contract for an OPC Python/C++ module serving per-shot sweep parameters to QUA."""

    @quarc.subroutine
    def get_shot_params(self, shot: int) -> ShotParamsPacket:
        """Return timing, RF amplitude / DC level scale, and RF frequency settings for ``shot``."""
        ...


def pack_shot_params(
    settings: TweezerLoadingSettings,
    *,
    timings_ms: Mapping[str, float] | None = None,
    rf_amplitude_v: Mapping[str, float] | None = None,
    dc_value_v: Mapping[str, float] | None = None,
    rf_frequency_hz: Mapping[str, int] | None = None,
) -> dict[str, list[int] | list[float]]:
    """Validate overrides against hardware rules and pack a ``ShotParamsPacket`` dict."""
    new_timings = settings.timings
    if timings_ms:
        unknown_t = set(timings_ms) - set(SWEEPABLE_TIMINGS)
        if unknown_t:
            raise ValueError(f"Unsupported sweep timing override(s): {sorted(unknown_t)}")
        new_timings = replace(new_timings, **{k: float(v) for k, v in timings_ms.items()})

    new_rf = dict(settings.rf_channels)
    if rf_amplitude_v:
        unknown_a = set(rf_amplitude_v) - set(RF_CHANNEL_NAMES)
        if unknown_a:
            raise ValueError(f"Unknown RF channel(s) in rf_amplitude_v: {sorted(unknown_a)}")
        for name, amp_v in rf_amplitude_v.items():
            new_rf[name] = replace(new_rf[name], amplitude_v=float(amp_v))

    new_dc = dict(settings.dc_channels)
    if dc_value_v:
        sweepable_dc = set(TIMELINE_ANALOG) & set(DC_CHANNEL_NAMES)
        unknown_d = set(dc_value_v) - sweepable_dc
        if unknown_d:
            raise ValueError(
                f"DC channel(s) not sweepable per shot: {sorted(unknown_d)} (allowed: {sorted(sweepable_dc)})"
            )
        for name, val in dc_value_v.items():
            new_dc[name] = replace(new_dc[name], value_v=float(val))

    if rf_frequency_hz:
        unknown_f = set(rf_frequency_hz) - set(RF_CHANNEL_NAMES)
        if unknown_f:
            raise ValueError(f"Unknown RF channel(s) in rf_frequency_hz: {sorted(unknown_f)}")
        for name, freq_hz in rf_frequency_hz.items():
            new_rf[name] = replace(new_rf[name], frequency_hz=int(freq_hz))

    candidate = replace(settings, timings=new_timings, rf_channels=new_rf, dc_channels=new_dc)
    candidate.validate()

    return {
        "timings_cc": [
            ms_to_cc(getattr(candidate.timings, k), field_name=k) for k in SWEEPABLE_TIMINGS
        ],
        "amp_scale": [candidate.analog_scale(name) for name in TIMELINE_ANALOG],
        "rf_freq_hz": [int(candidate.rf_channels[name].frequency_hz) for name in RF_CHANNEL_NAMES],
    }


def apply_shot_packet(params: ShotParams, packet: Mapping[str, Any]) -> None:
    """Copy a received ``ShotParamsPacket`` into ``ShotParams`` QUA registers before a shot."""
    for idx, key in enumerate(SWEEPABLE_TIMINGS):
        if key in params.timings_cc:
            assign(params.timings_cc[key], packet["timings_cc"][idx])
    for idx, name in enumerate(TIMELINE_ANALOG):
        assign(params.amp_scale[name], packet["amp_scale"][idx])
    for idx, name in enumerate(RF_CHANNEL_NAMES):
        assign(params.rf_freq_hz[name], packet["rf_freq_hz"][idx])
