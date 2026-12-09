"""OPX1000 connection: one open quantum machine, one job at a time (run or static hold)."""

from __future__ import annotations

import logging
from typing import Any

from chimera_qm.hardware import Hardware, build_qua_config

log = logging.getLogger("chimera_qm.opx")


class OpxSession:
    def __init__(self, hw: Hardware):
        self.hw = hw
        self._qmm: Any = None
        self._qm: Any = None
        self.job: Any = None

    @property
    def connected(self) -> bool:
        return self._qm is not None

    def connect(self) -> None:
        if self._qm is not None:
            return
        if not self.hw.host:
            raise RuntimeError("qm_hardware.json has no opx.host")
        from qm import QuantumMachinesManager

        log.info("connecting to OPX %s (cluster %s)", self.hw.host, self.hw.cluster_name)
        kw: dict[str, Any] = {"host": self.hw.host}
        if self.hw.cluster_name:
            kw["cluster_name"] = self.hw.cluster_name
        self._qmm = QuantumMachinesManager(**kw)
        self._qm = self._qmm.open_qm(build_qua_config(self.hw), close_other_machines=True)

    def close(self) -> None:
        self.halt()
        if self._qm is not None:
            try:
                self._qm.close()
            finally:
                self._qm = None

    def execute(self, program: Any) -> Any:
        self.connect()
        self.halt()
        self.job = self._qm.execute(program)
        return self.job

    def halt(self) -> None:
        job, self.job = self.job, None
        if job is not None:
            try:
                job.halt()
            except Exception:  # job may already be finished
                log.debug("halt on finished job", exc_info=True)

    def job_running(self) -> bool:
        """True while the current job executes (API differs between qm-qua versions)."""
        job = self.job
        if job is None:
            return False
        for attr in ("is_running",):
            fn = getattr(job, attr, None)
            if callable(fn):
                return bool(fn())
        status = getattr(job, "status", None)
        if callable(status):
            status = status()
        if status is not None:
            return str(status).lower() in {"running", "pending", "loading"}
        return bool(job.result_handles.is_processing())

    def shots_done(self, stream: str = "shots") -> int | None:
        job = self.job
        if job is None:
            return None
        try:
            h = job.result_handles.get(stream)
            v = h.fetch_all() if h is not None else None
            return int(v) if v is not None else 0
        except Exception:
            return None
