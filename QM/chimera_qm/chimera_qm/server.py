"""TCP bridge between Chimera and the OPX1000 (newline-delimited JSON on 127.0.0.1).

Run:  uv run chimera-qm-bridge [--port 9871] [--hardware ../qm_hardware.json] [--offline]

``--offline`` never touches the OPX: runs are compiled (and validated) and then reported as finished.
See PROTOCOL.md for the commands.
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
import socketserver
import threading
import time
import traceback
from typing import Any

from chimera_qm.compiler import CompiledShot, build_program, compile_shot
from chimera_qm.hardware import DEFAULT_HARDWARE_PATH, Hardware, build_qua_config, load_hardware
from chimera_qm.opx import OpxSession
from chimera_qm.shot import shot_from_dict
from chimera_qm.static import StaticState, build_hold_program

PROTOCOL_VERSION = 1
DEFAULT_PORT = 9871
log = logging.getLogger("chimera_qm.server")


class Bridge:
    """All bridge state; every public method is called with ``self.lock`` held by the server."""

    def __init__(self, hardware_path: Path, *, offline: bool):
        self.lock = threading.RLock()
        self.hardware_path = hardware_path
        self.offline = offline
        self.hw: Hardware = load_hardware(hardware_path)
        self.static = StaticState.default(self.hw)
        self.session = OpxSession(self.hw)
        self.state = "idle"  # idle | holding | running | error
        self.message = ""
        self.run_id = 0
        self.shots_total = 0
        self.last: CompiledShot | None = None
        self._monitor: threading.Thread | None = None
        self.server: socketserver.BaseServer | None = None

    # ---- commands -------------------------------------------------------
    def cmd_ping(self, _: dict) -> dict:
        return {"protocol": PROTOCOL_VERSION, "offline": self.offline, "state": self.state}

    def cmd_hardware(self, _: dict) -> dict:
        chans = []
        for n, c in self.hw.channels.items():
            chans.append({
                "name": n, "type": c.type, "fem": c.fem, "port": c.port,
                "frequency_mhz": c.frequency_mhz if c.is_rf else None,
                "max_v": c.max_value_v if c.is_analog else None,
                "min_v": (-c.max_value_v if c.type == "dc" else 0.0) if c.is_analog else None,
            })
        return {"channels": chans, "host": self.hw.host, "cluster_name": self.hw.cluster_name,
                "path": str(self.hardware_path)}

    def cmd_reload_hardware(self, _: dict) -> dict:
        self._require_not_running()
        hw = load_hardware(self.hardware_path)
        self.session.close()
        self.hw = hw
        self.session = OpxSession(hw)
        old = self.static.to_dict(self.hw)
        self.static = StaticState.default(hw)
        self.static.update(hw, {k: v for k, v in old.items() if k in hw.channels})
        self._apply_static()
        return self.cmd_hardware({})

    def cmd_check(self, req: dict) -> dict:
        cs = self._compile(req)
        out = cs.summary()
        if req.get("render"):
            from qm import generate_qua_script

            out["qua"] = generate_qua_script(build_program(cs), build_qua_config(self.hw))
        if req.get("events"):
            out["events"] = {
                n: [{"kind": e.kind, "start_ms": [s * 4e-6 for s in e.start_cc],
                     "dur_ms": [d * 4e-6 for d in e.dur_cc], "detail": e.detail} for e in evs]
                for n, evs in cs.events.items()
            }
        return out

    def cmd_run(self, req: dict) -> dict:
        self._require_not_running()
        if "static" in req:
            self.static.update(self.hw, req["static"])
        cs = self._compile(req)
        self.last = cs
        self.run_id += 1
        self.shots_total = cs.n_var * cs.reps
        if self.offline:
            self.state = "idle"
            self.message = f"offline: compiled run {self.run_id} ({self.shots_total} shots), not executed"
            return {"run_id": self.run_id, **cs.summary(), "executed": False}
        self.session.execute(build_program(cs))
        self.state = "running"
        self.message = ""
        self._monitor = threading.Thread(target=self._watch, args=(self.run_id,), daemon=True)
        self._monitor.start()
        return {"run_id": self.run_id, **cs.summary(), "executed": True}

    def cmd_status(self, _: dict) -> dict:
        done = self.session.shots_done() if self.state == "running" else None
        return {"state": self.state, "run_id": self.run_id, "shots_done": done,
                "shots_total": self.shots_total, "message": self.message}

    def cmd_abort(self, _: dict) -> dict:
        was = self.state
        if self.state == "running":
            self.session.halt()
            self.message = f"run {self.run_id} aborted"
            self._apply_static()
        return {"was": was, "state": self.state}

    def cmd_set_static(self, req: dict) -> dict:
        self.static.update(self.hw, req.get("channels", {}))
        if self.state != "running":
            self._apply_static()
        return {"state": self.state, "static": self.static.to_dict(self.hw)}

    def cmd_get_static(self, _: dict) -> dict:
        return {"static": self.static.to_dict(self.hw)}

    def cmd_zero(self, _: dict) -> dict:
        self.static = StaticState.default(self.hw)
        if self.state != "running":
            self._apply_static()
        return {"state": self.state, "static": self.static.to_dict(self.hw)}

    def cmd_shutdown(self, _: dict) -> dict:
        """Stop the bridge (sent by Chimera when it closes); the current OPX job is halted."""
        if self.server is not None:
            threading.Thread(target=self.server.shutdown, daemon=True).start()
        return {"stopping": True}

    # ---- internals ------------------------------------------------------
    def _require_not_running(self) -> None:
        if self.state == "running":
            raise RuntimeError(f"run {self.run_id} is still running; abort it first")

    def _compile(self, req: dict) -> CompiledShot:
        return compile_shot(self.hw, shot_from_dict(req["shot"], self.hw), self.static)

    def _apply_static(self) -> None:
        """(Re)start the static hold program (no-op offline)."""
        if self.offline:
            self.state = "holding"
            return
        try:
            self.session.execute(build_hold_program(self.hw, self.static))
            self.state = "holding"
        except Exception as e:  # keep the bridge alive; report through status
            self.state = "error"
            self.message = f"could not apply static values: {e}"
            log.exception("static hold failed")

    def _watch(self, run_id: int) -> None:
        while True:
            time.sleep(0.2)
            with self.lock:
                if self.run_id != run_id or self.state != "running":
                    return
                try:
                    if self.session.job_running():
                        continue
                    self.message = f"run {run_id} finished ({self.shots_total} shots)"
                except Exception as e:
                    self.message = f"run {run_id}: lost job status: {e}"
                self._apply_static()
                return


class _Handler(socketserver.StreamRequestHandler):
    bridge: Bridge

    def handle(self) -> None:
        for line in self.rfile:
            line = line.strip()
            if not line:
                continue
            req: dict[str, Any] = {}
            try:
                req = json.loads(line)
                cmd = str(req.get("cmd", ""))
                fn = getattr(self.bridge, f"cmd_{cmd}", None)
                if fn is None:
                    raise ValueError(f"unknown command {cmd!r}")
                with self.bridge.lock:
                    resp = {"ok": True, **fn(req)}
            except Exception as e:
                log.debug("command failed\n%s", traceback.format_exc())
                resp = {"ok": False, "error": str(e)}
            if isinstance(req, dict) and "id" in req:
                resp["id"] = req["id"]
            self.wfile.write((json.dumps(resp) + "\n").encode("utf-8"))
            self.wfile.flush()


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def serve(bridge: Bridge, port: int = DEFAULT_PORT) -> _Server:
    handler = type("Handler", (_Handler,), {"bridge": bridge})
    srv = _Server(("127.0.0.1", port), handler)
    bridge.server = srv
    return srv


def main() -> None:
    ap = argparse.ArgumentParser(description="Chimera <-> QM OPX1000 bridge")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--hardware", type=Path, default=DEFAULT_HARDWARE_PATH)
    ap.add_argument("--offline", action="store_true", help="compile only, never contact the OPX")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    bridge = Bridge(a.hardware, offline=a.offline)
    with bridge.lock:
        bridge._apply_static()
    srv = serve(bridge, a.port)
    log.info("listening on 127.0.0.1:%d (%s)", a.port, "offline" if a.offline else f"OPX {bridge.hw.host}")
    try:
        srv.serve_forever()
    finally:
        with bridge.lock:
            bridge.session.close()


if __name__ == "__main__":
    main()
