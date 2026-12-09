"""Scan timings, RF amplitudes, or RF frequencies without recompiling QUA.

Usage:
    XDG_RUNTIME_DIR=/tmp uv run quarc build
    XDG_RUNTIME_DIR=/tmp uv run quarc run 03_scan_tweezer_loading.py
"""

from __future__ import annotations

from pathlib import Path

import quarc

from tweezer_loading.config import DEFAULT_CONFIG_PATH, load_settings
from tweezer_loading.modules.tweezer_loading import TweezerLoading, TweezerLoadingModuleConfig
from tweezer_loading.packets import pack_shot_params
from tweezer_loading.runtime import run_guard

# --- Safety & Run Parameters ---
WIRING_VERIFIED = False  # Set to True only after verifying slot 1 & 2 cabling and amplitudes in JSON
OPX_TARGET = "opx"
JSON_CONFIG_PATH: Path = DEFAULT_CONFIG_PATH
REPEATS_PER_POINT = 1
TIMEOUT_S = 120.0
CLOSE_OTHER_MACHINES = False

# --- Scan Parameters ---
# Any key in SWEEPABLE_TIMINGS, RF_CHANNEL_NAMES (amplitude_v / frequency_hz), or the per-shot DC
# channels aod517 / galvo1 / galvo2 (value_v) can be overridden per point via pack_shot_params(...).
HOLD_TIME_MS_SCAN = (5.0, 10.0, 15.0, 20.0)
AOD517_V_SCAN = (0.5, 0.6)


def main() -> None:
    if not WIRING_VERIFIED:
        raise RuntimeError(
            "Refusing live OPX run while WIRING_VERIFIED is False. "
            f"Verify slot 1 & 2 ports, frequencies, and amplitudes in {JSON_CONFIG_PATH} first."
        )
    if REPEATS_PER_POINT < 1:
        raise ValueError(f"REPEATS_PER_POINT must be >= 1, got {REPEATS_PER_POINT}")

    settings = load_settings(JSON_CONFIG_PATH)
    # Validate and pack every scan point upfront before touching the OPX.
    points = [
        (
            hold_ms,
            aod_v,
            pack_shot_params(
                settings,
                timings_ms={"hold_time_ms": hold_ms},
                dc_value_v={"aod517": aod_v},
            ),
        )
        for hold_ms in HOLD_TIME_MS_SCAN
        for aod_v in AOD517_V_SCAN
    ]

    mod = quarc.module(
        TweezerLoading,
        config=TweezerLoadingModuleConfig(config_path=str(JSON_CONFIG_PATH)),
        target=OPX_TARGET,
    )
    timeouts = quarc.timeouts(unary_call=TIMEOUT_S)
    with run_guard(
        OPX_TARGET,
        config_path=JSON_CONFIG_PATH,
        close_other_machines=CLOSE_OTHER_MACHINES,
    ):
        # Inline run: compiles & loads QUA on the OPX once, then calls run_shot() per scan point.
        with quarc.run(mod, timeouts=timeouts) as client:
            for hold_ms, aod_v, pkt in points:
                client.run_shot(REPEATS_PER_POINT, **pkt)
                print(f"shot done: hold_time={hold_ms:g} ms, aod517={aod_v:g} V")


if __name__ == "__main__":
    main()
