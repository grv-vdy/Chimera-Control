"""QUA implementation of the single-module TweezerLoading sequence."""

from typing import Any

from qm.qua import declare, for_

from generated.qua.modules.tweezer_loading import TweezerLoading as TweezerLoadingBase

from tweezer_loading.config import build_qua_config, load_settings
from tweezer_loading.packets import apply_shot_packet
from tweezer_loading.timeline import (
    build_schedule,
    declare_shot_params,
    emit_cleanup_qua,
    emit_shot_qua,
    emit_static_dc_qua,
)


class TweezerLoading(TweezerLoadingBase):
    def _settings_and_schedule(self):
        settings = load_settings(self.module_config.config_path)
        return settings, build_schedule(settings)

    def config(self) -> dict[str, Any]:
        settings, _ = self._settings_and_schedule()
        return build_qua_config(settings)

    def declarations(self) -> None:
        settings, schedule = self._settings_and_schedule()
        self.shot = declare(int)
        self.params = declare_shot_params(settings, schedule)

    def run_sequence(self, repeats: int) -> None:
        settings, schedule = self._settings_and_schedule()
        emit_cleanup_qua()
        emit_static_dc_qua(settings)
        with for_(self.shot, 0, self.shot < repeats, self.shot + 1):
            emit_shot_qua(settings, schedule, self.params)
        emit_cleanup_qua()

    def run_shot(self, repeats: int, timings_cc: Any, amp_scale: Any, rf_freq_hz: Any) -> None:
        settings, schedule = self._settings_and_schedule()
        apply_shot_packet(
            self.params,
            {"timings_cc": timings_cc, "amp_scale": amp_scale, "rf_freq_hz": rf_freq_hz},
        )
        emit_cleanup_qua()
        emit_static_dc_qua(settings)
        with for_(self.shot, 0, self.shot < repeats, self.shot + 1):
            emit_shot_qua(settings, schedule, self.params)
        emit_cleanup_qua()
