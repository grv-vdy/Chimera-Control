"""Small runtime helpers for running TweezerLoading on an OPX target."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import quarc

from tweezer_loading.config import build_qua_config, load_settings

LOCKED_HINT = (
    "Another job holds these OPX ports. Set CLOSE_OTHER_MACHINES = True at the top of "
    "01_run_tweezer_loading.py to close it, or run `quarc cleanup`."
)


def release_ports(target: str, *, config_path: str | Path) -> None:
    """Open and close a quantum machine with ``close_other_machines=True``."""
    from qm import QuantumMachinesManager
    from qm_runtime.qua.config import controller_config

    named = quarc.target(target)
    kwargs = {"host": named.host}
    for key in ("cluster_name", "port"):
        value = getattr(named, key, None)
        if value is not None:
            kwargs[key] = value
    settings = load_settings(config_path)
    qmm = QuantumMachinesManager(**kwargs)
    qm = qmm.open_qm(controller_config(build_qua_config(settings)), close_other_machines=True)
    qm.close()


@contextmanager
def run_guard(
    target: str,
    *,
    config_path: str | Path,
    close_other_machines: bool,
) -> Iterator[None]:
    """Optionally free locked ports first and attach a helpful hint on port-lock errors."""
    if close_other_machines:
        release_ports(target, config_path=config_path)
    try:
        yield
    except Exception as exc:
        if not close_other_machines and "already locked" in str(exc).lower():
            exc.add_note(LOCKED_HINT)
        raise
