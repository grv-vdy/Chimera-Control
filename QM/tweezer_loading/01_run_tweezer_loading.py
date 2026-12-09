"""Run the single-module TweezerLoading sequence on an OPX1000 target.

Usage:
    XDG_RUNTIME_DIR=/tmp uv run quarc build
    XDG_RUNTIME_DIR=/tmp uv run quarc run 01_run_tweezer_loading.py
"""

from __future__ import annotations

from pathlib import Path

import quarc

from tweezer_loading.config import DEFAULT_CONFIG_PATH, load_settings
from tweezer_loading.modules.tweezer_loading import TweezerLoading, TweezerLoadingModuleConfig
from tweezer_loading.runtime import run_guard

# --- Safety & Run Parameters ---
WIRING_VERIFIED = False  # Set to True only after verifying slot 1 & 2 cabling and amplitudes in JSON
OPX_TARGET = "opx"
JSON_CONFIG_PATH: Path = DEFAULT_CONFIG_PATH
REPEATS = 1
TIMEOUT_S = 120
CLOSE_OTHER_MACHINES = False


def main() -> None:
    if not WIRING_VERIFIED:
        raise RuntimeError(
            "Refusing live OPX run while WIRING_VERIFIED is False. "
            f"Verify slot 1 & 2 ports, frequencies, and amplitudes in {JSON_CONFIG_PATH} first."
        )
    if REPEATS < 1:
        raise ValueError(f"REPEATS must be >= 1, got {REPEATS}")

    # Validate JSON upfront before touching the OPX.
    settings = load_settings(JSON_CONFIG_PATH)
    mod = quarc.module(
        TweezerLoading,
        config=TweezerLoadingModuleConfig(config_path=str(JSON_CONFIG_PATH)),
        target=OPX_TARGET,
    )
    with run_guard(
        OPX_TARGET,
        config_path=JSON_CONFIG_PATH,
        close_other_machines=CLOSE_OTHER_MACHINES,
    ):
        with quarc.run(mod.run_sequence, REPEATS) as job:
            job.wait(timeout=TIMEOUT_S)
    print(
        f"done: {REPEATS} tweezer-loading shot(s) completed on {settings.controller} "
        f"LF-FEM slots {list(settings.lf_fem_slots)}"
    )


if __name__ == "__main__":
    main()
