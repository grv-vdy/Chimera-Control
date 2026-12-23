"""TCP bridge between Chimera and the OPX1000 (newline-delimited JSON on 127.0.0.1).

Run:  uv run chimera-qm-bridge [--port 9871] [--hardware ../qm_hardware.json] [--offline]

``--offline`` never touches the OPX: runs are compiled (and validated) and then reported as finished.
See PROTOCOL.md for the commands.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
from pathlib import Path
import socketserver
import threading
import time
import traceback
from typing import Any

from chimera_qm.compiler import CompiledShot, build_program, compile_shot
from chimera_qm.hardware import (
    DEFAULT_HARDWARE_PATH,
    Hardware,
    build_qua_config,
    hardware_from_dict,
    load_hardware,
)
from chimera_qm.opx import OpxSession
from chimera_qm.shot import shot_from_dict
from chimera_qm.static import StaticState, build_hold_program, encode_command, live_writes

PROTOCOL_VERSION = 1
# words of the .qmScript language (and its math) that can't be channel names
RESERVED_NAMES = {"t", "var", "on", "off", "pulseon", "amp", "ampramp", "freq", "freqramp", "dac", "dacramp",
                  "sin", "cos", "exp", "ln", "log10", "int"}
LIVE_MAX_WRITES = 6  # more changes than this at once (config load, zero) restart the hold program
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
        self.rep_first = True
        self.last: CompiledShot | None = None
        self._monitor: threading.Thread | None = None
        self._live_seq = 0
        self._hold_live = False  # the live hold program is the current OPX job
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

    def cmd_rename_channel(self, req: dict) -> dict:
        """Rename a channel in qm_hardware.json (the QM counterpart of renaming a TTL / DAC). The static value
        moves with it; scripts that use the old name must be edited."""
        self._require_not_running()
        old, new = str(req["old"]).strip().lower(), str(req["new"]).strip().lower()
        if old not in self.hw.channels:
            raise ValueError(f"unknown QM channel {old!r}")
        if not re.fullmatch(r"[a-z][a-z0-9_]*", new):
            raise ValueError(f"{new!r}: a channel name must start with a letter and use only a-z, 0-9 and _")
        if new in RESERVED_NAMES:
            raise ValueError(f"{new!r} is a QM script keyword and can't be a channel name")
        if new != old and new in self.hw.channels:
            raise ValueError(f"there is already a QM channel called {new!r}")
        raw = json.loads(self.hardware_path.read_text(encoding="utf-8"))
        raw["channels"] = {(new if k == old else k): v for k, v in raw["channels"].items()}
        hw = hardware_from_dict(raw)
        hw.validate()
        tmp = self.hardware_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.hardware_path)
        statics = self.static.to_dict(self.hw)
        statics[new] = statics.pop(old)
        self.session.close()
        self.hw = hw
        self.session = OpxSession(hw)
        self.static = StaticState.default(hw)
        self.static.update(hw, statics)
        self._apply_static()
        log.info("renamed QM channel %s -> %s", old, new)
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
        self.rep_first = bool(req.get("rep_first", True))
        self.last = cs
        self.run_id += 1
        self.shots_total = cs.n_var * cs.reps
        if self.offline:
            self.state = "idle"
            self.message = f"offline: compiled run {self.run_id} ({self.shots_total} shots), not executed"
            return {"run_id": self.run_id, **cs.summary(), "executed": False}
        self._hold_live = False
        self.session.execute(build_program(cs, rep_first=self.rep_first))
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
        """Change static values. ``applied`` says how: "live" (written into the running hold program),
        "restart" (hold program restarted), "after_run" (a run is going) or "offline"."""
        old = self.static.copy()
        self.static.update(self.hw, req.get("channels", {}))
        applied = self._push_static(old)
        return {"state": self.state, "applied": applied, "static": self.static.to_dict(self.hw)}

    def cmd_get_static(self, _: dict) -> dict:
        return {"static": self.static.to_dict(self.hw)}

    def cmd_zero(self, _: dict) -> dict:
        """Every RF amplitude, DC level and digital output to 0 (frequencies are kept)."""
        old = self.static.copy()
        for st in self.static.channels.values():
            st.amp_v, st.value_v, st.on = 0.0, 0.0, False
        applied = self._push_static(old)
        return {"state": self.state, "applied": applied, "static": self.static.to_dict(self.hw)}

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
        """Compile either a ready ``shot`` object, or a ``script`` (.qmScript text) with ``variables``
        ({name: value, or [value per variation]}) and ``reps``."""
        if "script" in req:
            from chimera_qm.qmscript import parse_qmscript

            shot = parse_qmscript(str(req["script"]), req.get("variables") or {}, reps=int(req.get("reps", 1)))
        else:
            shot = req["shot"]
        return compile_shot(self.hw, shot_from_dict(shot, self.hw), self.static)

    def _push_static(self, old: StaticState) -> str:
        if self.state == "running":
            return "after_run"
        if self.offline:
            self.state = "holding"
            return "offline"
        writes = live_writes(self.hw, old, self.static)
        if not writes and self._hold_live:
            return "live"
        if self._hold_live and self.state == "holding" and len(writes) <= LIVE_MAX_WRITES:
            try:
                for ch, fld, value in writes:
                    self._live_seq += 1
                    if not self.session.send_live(encode_command(self._live_seq, ch, fld), value):
                        raise TimeoutError("hold program did not acknowledge")
                return "live"
            except Exception as e:
                log.warning("live static update failed (%s); restarting hold program", e)
        self._apply_static()
        return "restart"

    def _apply_static(self) -> None:
        """(Re)start the live static hold program (no-op offline)."""
        self._hold_live = False
        if self.offline:
            self.state = "holding"
            return
        try:
            self.session.execute(build_hold_program(self.hw, self.static))
            self._hold_live = True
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


def _exit_with_parent(pid: int, srv: socketserver.BaseServer) -> None:
    """Stop the bridge when the process that launched it (Chimera) exits, even if it crashed."""

    def alive() -> bool:
        import os
        import sys

        if sys.platform == "win32":
            import ctypes

            k32 = ctypes.windll.kernel32
            h = k32.OpenProcess(0x00100000 | 0x1000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
            if not h:
                return False
            try:
                return k32.WaitForSingleObject(h, 0) == 0x102  # WAIT_TIMEOUT: still running
            finally:
                k32.CloseHandle(h)
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def watch() -> None:
        while alive():
            time.sleep(1.0)
        log.info("parent process %d exited; stopping", pid)
        srv.shutdown()

    threading.Thread(target=watch, daemon=True).start()


def main() -> None:
    ap = argparse.ArgumentParser(description="Chimera <-> QM OPX1000 bridge")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--hardware", type=Path, default=DEFAULT_HARDWARE_PATH)
    ap.add_argument("--offline", action="store_true", help="compile only, never contact the OPX")
    ap.add_argument("--parent-pid", type=int, default=None, help="exit when this process exits (Chimera)")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    bridge = Bridge(a.hardware, offline=a.offline)
    with bridge.lock:
        bridge._apply_static()
    srv = serve(bridge, a.port)
    if a.parent_pid:
        _exit_with_parent(a.parent_pid, srv)
    log.info("listening on 127.0.0.1:%d (%s)", a.port, "offline" if a.offline else f"OPX {bridge.hw.host}")
    try:
        srv.serve_forever()
    finally:
        with bridge.lock:
            bridge.session.close()


if __name__ == "__main__":
    main()
