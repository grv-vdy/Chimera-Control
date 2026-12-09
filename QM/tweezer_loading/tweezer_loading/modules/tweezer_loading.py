"""Single QuARC QUA module contract for the tweezer loading sequence."""

from dataclasses import dataclass

import quarc

from tweezer_loading.config import DEFAULT_CONFIG_PATH
from tweezer_loading.packets import ShotParamsPacket


@dataclass(frozen=True)
class TweezerLoadingModuleConfig:
    """Build/run configuration pointing at the JSON channel & timing file."""

    config_path: str = str(DEFAULT_CONFIG_PATH)


@quarc.ModuleSpec(language="qua", config_class=TweezerLoadingModuleConfig)
class TweezerLoading:
    @quarc.subroutine(entrypoint=True)
    def run_sequence(self, repeats: int) -> None:
        """Run ``repeats`` shots of the 8-stage tweezer loading sequence."""
        ...

    @quarc.subroutine
    def run_shot(self, repeats: int, params: ShotParamsPacket) -> None:
        """Apply ``params`` (timings, RF amplitudes / DC levels, RF frequencies) and run ``repeats`` shots."""
        ...
