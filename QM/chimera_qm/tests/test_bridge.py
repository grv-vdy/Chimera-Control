"""Offline tests for the Chimera QM bridge (no OPX needed)."""

from __future__ import annotations

import json
from pathlib import Path
import socket
import threading

import pytest
from qm import QuantumMachinesManager, generate_qua_script
from qm.program._qua_config_schema import load_config

from chimera_qm.compiler import CompileError, build_program, compile_shot
from chimera_qm.hardware import NS_PER_CC, build_qua_config, load_hardware
from chimera_qm.qmscript import parse_qmscript
from chimera_qm.server import Bridge, serve
from chimera_qm.shot import shot_from_dict
from chimera_qm.static import StaticState, build_hold_program

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (ROOT / "examples" / "tweezerloading.qmScript").read_text(encoding="utf-8")
# Same numbers as Configurations/YbTests/tweezerloading.Config (and QM/tweezer_loading JSON).
VARS = {
    "coreshellloadtime": 5000, "cooltime": 1, "overlaptime": 5, "tweezerramptime": 0.5,
    "time": 10, "blueimgtime": 0.02, "galvo1pos": 0, "galvo2pos": 0,
}


@pytest.fixture(scope="module")
def hw():
    return load_hardware()


def _compile(hw, text=SCRIPT, variables=VARS, static=None, reps=1):
    shot = shot_from_dict(parse_qmscript(text, variables, reps=reps), hw)
    return compile_shot(hw, shot, static or StaticState.default(hw))


def _ms(cc: int) -> float:
    return round(cc * NS_PER_CC / 1e6, 6)


def test_hardware_config_validates(hw) -> None:
    QuantumMachinesManager.set_capabilities_offline()
    cfg = build_qua_config(hw)
    assert load_config(cfg) is not None
    assert len(cfg["elements"]) == 32  # every AO and DO port of both LF-FEMs
    assert cfg["elements"]["aod517"]["intermediate_frequency"] == 0
    assert cfg["elements"]["blue2dmot"]["intermediate_frequency"] == 192_000_000
    assert cfg["elements"]["nrlattice"]["sticky"]["analog"] is True
    assert "sticky" not in cfg["elements"]["latarm_pos"]


# --------------------------------------------------------------------------- #
# Equivalence with the hand-written QM/tweezer_loading schedule
# --------------------------------------------------------------------------- #
def _ref_schedule():
    tl_config = pytest.importorskip("tweezer_loading.config")
    tl_timeline = pytest.importorskip("tweezer_loading.timeline")
    settings = tl_config.load_settings()
    return settings, tl_timeline.build_schedule(settings)


def _merged_active(events, kinds) -> list[tuple[float, float]]:
    out: list[list[int]] = []
    for e in events:
        if e.kind not in kinds:
            continue
        s, d = e.start_cc[0], e.dur_cc[0]
        if out and out[-1][1] == s:
            out[-1][1] = s + d
        else:
            out.append([s, s + d])
    return [(_ms(a), _ms(b)) for a, b in out]


def test_tweezerloading_matches_reference_schedule(hw) -> None:
    settings, ref = _ref_schedule()
    t = settings.timings
    cs = _compile(hw)
    assert cs.shot_cc == [ref.total_cc()]

    def ref_on(name):
        out = []
        for s in ref.channels[name]:
            if s.kind == "off":
                continue
            a, b = _ms(s.start_cc(t)), _ms(s.end_cc(t))
            if out and out[-1][1] == a:
                out[-1] = (out[-1][0], b)
            else:
                out.append((a, b))
        return out

    # Non-sticky RF and digital: identical "output active" intervals.
    for name in ("blue2dmot", "blue3dmot", "greenmot", "pushbeam", "greencool", "blueimg", "blueswitch",
                 "latarm_pos", "latarm_neg", "nrshutter", "scopetrigger", "blueimgshutter", "pixis_trg",
                 "mako2", "imagepulse"):
        assert _merged_active(cs.events[name], {"rf_on", "on", "chirp"}) == ref_on(name), name

    # Lattice-arm chirps start/stop exactly where the reference chirp segments are.
    for arm in ("latarm_pos", "latarm_neg"):
        ours = [(_ms(e.start_cc[0]), _ms(e.start_cc[0] + e.dur_cc[0])) for e in cs.events[arm] if e.kind == "chirp"]
        theirs = [(_ms(s.start_cc(t)), _ms(s.end_cc(t))) for s in ref.channels[arm]
                  if s.kind in {"chirp_up", "chirp_down"}]
        assert ours == theirs, arm

    # Sticky channels: every level change / ramp starts where the reference changes state.
    for name in ("aod517", "nrlattice", "galvo1", "galvo2"):
        ours = [_ms(e.start_cc[0]) for e in cs.events[name] if e.kind in {"step", "ramp"}]
        theirs, prev = [], "off"
        for s in ref.channels[name]:
            after_ramp = prev in {"ramp_up", "ramp_down"}
            if not (after_ramp and s.kind in {"on", "off"}) and s.start_cc(t) > 0:
                theirs.append(_ms(s.start_cc(t)))
            prev = s.kind
        assert ours == theirs, name


def test_lattice_move_chirp_rate_is_exact(hw) -> None:
    cs = _compile(hw)
    chirps = [op for op in cs.ops["latarm_pos"] if op.kind == "chirp"]
    assert [op.freq.literal for op in chirps] == [2000, -2000]  # 20 MHz / 10 ms = 2000 mHz/ns
    assert [op.freq.literal for op in cs.ops["latarm_neg"] if op.kind == "chirp"] == [-2000, 2000]
    assert not [w for w in cs.warnings if "chirp" in w]


def test_program_renders_and_static_channels_hold(hw) -> None:
    QuantumMachinesManager.set_capabilities_offline()
    static = StaticState.default(hw)
    static.update(hw, {"bias1": {"v": 4.4182}, "bias2": {"v": 2.0658}, "biasz": {"v": 0.873}})
    cs = _compile(hw, static=static, reps=3)
    qua = generate_qua_script(build_program(cs), build_qua_config(hw))
    assert "chirp=" in qua
    assert "ramp_to_zero('bias1'" in qua
    # bias coils are never commanded by the script: they are set to their static level before each shot
    assert all(op.kind == "wait" for op in cs.ops["bias1"])
    assert cs.reps == 3 and cs.n_var == 1 and cs.quantities == []


def test_sweep_compiles_once_with_registers(hw) -> None:
    QuantumMachinesManager.set_capabilities_offline()
    v = dict(VARS, coreshellloadtime=[4000, 5000, 6000], time=[10, 15, 20])
    cs = _compile(hw, variables=v, reps=2)
    assert cs.n_var == 3
    base = _compile(hw).shot_cc[0]
    # hold time appears twice per shot (time is used before each image)
    assert [_ms(x) for x in cs.shot_cc] == pytest.approx([_ms(base) - 1000, _ms(base) + 10, _ms(base) + 1020])
    assert cs.quantities, "swept durations must become registers"
    qua = generate_qua_script(build_program(cs), build_qua_config(hw))
    assert "for_(" in qua


def test_long_scanned_wait_is_split_below_24_bits(hw) -> None:
    cs = _compile(hw, variables=dict(VARS, coreshellloadtime=[1000, 9000]))
    for name, ops in cs.ops.items():
        for op in ops:
            for d in op.dur:
                vals = [d.literal] if d.reg is None else cs.quantities[d.reg].values
                assert max(vals) <= 16_000_000 and min(vals) >= 4, name


# --------------------------------------------------------------------------- #
# Errors a user should get from the QM window
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("text", "msg"),
    [
        ("on: blue2dmot\nt += 1", "RF channels have no on/off"),
        ("dac: greenmot 0.1\nt += 1", "use 'amp:'"),
        ("ampramp: greenmot 0 0.1 1\nt += 2", "rf_sticky"),
        ("amp: greenmot 0.7\nt += 1", "outside 0..0.5"),
        ("dac: bias1 5.1\nt += 1", "outside +/-5"),
        ("dacramp: aod517 0 1 10\nt += 5\ndac: aod517 0\nt += 6", "before the previous operation finished"),
        ("freqramp: latarm_pos 100 400 1\nt += 2", "outside"),
        ("amp: nosuch 0.1\nt += 1", "unknown QM channel"),
        ("blah: greenmot\nt += 1", "unrecognized QM script command"),
        ("t += undefinedvar", "unknown variable"),
    ],
)
def test_script_errors_are_clear(hw, text, msg) -> None:
    with pytest.raises((ValueError, CompileError)) as exc:
        _compile(hw, text=text, variables={})
    assert msg in str(exc.value)


def test_order_change_between_variations_is_refused(hw) -> None:
    text = "t += a\non: mako2\nt = b\noff: mako2\nt = 10"
    with pytest.raises(CompileError, match="swap order"):
        _compile(hw, text=text, variables={"a": [1, 6], "b": [5, 5]})


def test_bias_gain_lets_dc_reach_supply_voltage(hw) -> None:
    cs = _compile(hw, text="dac: bias1 4.4182\nt += 1\ndac: bias1 0\nt += 1", variables={})
    step = [op for op in cs.ops["bias1"] if op.kind == "set"][0]
    assert step.amp.literal == pytest.approx(4.4182 / 5.0)  # 2.5 V output x gain 2


def test_hold_program_renders(hw) -> None:
    QuantumMachinesManager.set_capabilities_offline()
    static = StaticState.default(hw)
    static.update(hw, {"blue2dmot": {"amp": 0.2}, "aod517": {"v": 0.6}, "nrshutter": {"on": True}})
    qua = generate_qua_script(build_hold_program(hw, static), build_qua_config(hw))
    assert "infinite_loop_" in qua
    with pytest.raises(ValueError):
        static.update(hw, {"nrshutter": {"amp": 0.1}})


# --------------------------------------------------------------------------- #
# TCP bridge (offline mode)
# --------------------------------------------------------------------------- #
def test_bridge_server_offline_roundtrip() -> None:
    bridge = Bridge(ROOT.parent / "qm_hardware.json", offline=True)
    srv = serve(bridge, 0)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
            f = s.makefile("rw", encoding="utf-8")

            def call(**req):
                f.write(json.dumps(req) + "\n")
                f.flush()
                return json.loads(f.readline())

            assert call(cmd="ping", id=7) == {"ok": True, "protocol": 1, "offline": True, "state": "idle", "id": 7}
            chans = call(cmd="hardware")["channels"]
            assert {c["name"] for c in chans} >= {"blue2dmot", "aod517", "nrshutter"}
            r = call(cmd="set_static", channels={"bias1": {"v": 4.4}})
            assert r["ok"] and r["static"]["bias1"] == {"v": 4.4}
            shot = parse_qmscript(SCRIPT, dict(VARS, time=[10, 20]), reps=5)
            r = call(cmd="check", shot=shot, events=True)
            assert r["ok"] and r["variations"] == 2 and "latarm_pos" in r["events"]
            r = call(cmd="run", shot=shot)
            assert r["ok"] and r["executed"] is False and r["reps"] == 5
            assert call(cmd="status")["shots_total"] == 10
            bad = call(cmd="run", shot=parse_qmscript("on: blue2dmot\nt += 1", {}))
            assert bad["ok"] is False and "no on/off" in bad["error"]
            assert call(cmd="nope")["ok"] is False
    finally:
        srv.shutdown()
        srv.server_close()


def test_live_hold_program_and_writes(hw) -> None:
    from chimera_qm.static import FIELD_FREQ, FIELD_LEVEL, FIELD_ON, encode_command, live_writes

    QuantumMachinesManager.set_capabilities_offline()
    old = StaticState.default(hw)
    new = old.copy()
    new.update(hw, {"blue2dmot": {"amp": 0.25, "freq": 193}, "bias1": {"v": -2.5}, "mako2": {"on": True}})
    idx = {n: i for i, n in enumerate(hw.channels)}
    w = live_writes(hw, old, new)
    assert [(c, f) for c, f, _ in w] == [(idx["blue2dmot"], FIELD_LEVEL), (idx["blue2dmot"], FIELD_FREQ),
                                         (idx["bias1"], FIELD_LEVEL), (idx["mako2"], FIELD_ON)]
    assert w[0][2] == round(0.25 / hw["blue2dmot"].max_value_v * 2**16)
    assert w[2][2] == round(-2.5 / hw["bias1"].max_value_v * 2**16)
    assert live_writes(hw, new, new) == []
    word = encode_command(5, 3, FIELD_FREQ)
    assert (word >> 2) & 31 == 3 and word & 3 == FIELD_FREQ and word >> 7 == 5
    qua = generate_qua_script(build_hold_program(hw, new), build_qua_config(hw))
    assert "IO1" in qua and "IO2" in qua and "'Hz', True)" in qua


def test_zero_keeps_frequencies_offline() -> None:
    bridge = Bridge(ROOT.parent / "qm_hardware.json", offline=True)
    bridge.cmd_set_static({"channels": {"greenmot": {"amp": 0.1, "freq": 83.5}, "nrshutter": {"on": True}}})
    r = bridge.cmd_zero({})
    assert r["static"]["greenmot"] == {"amp": 0.0, "freq": 83.5} and r["static"]["nrshutter"] == {"on": False}
    assert r["applied"] == "offline"


def test_bridge_compiles_script_text_with_variables() -> None:
    bridge = Bridge(ROOT.parent / "qm_hardware.json", offline=True)
    r = bridge.cmd_check({"script": SCRIPT, "variables": dict(VARS, time=[10, 20, 30]), "reps": 4})
    assert r["variations"] == 3 and r["reps"] == 4
    assert r["shot_ms"][1] - r["shot_ms"][0] == pytest.approx(20)  # hold time is used twice per shot
    r = bridge.cmd_run({"script": SCRIPT, "variables": VARS, "reps": 2})
    assert r["executed"] is False and r["variations"] == 1


def test_rename_channel_rewrites_hardware_file(tmp_path) -> None:
    import shutil

    hw_file = tmp_path / "qm_hardware.json"
    shutil.copy(ROOT.parent / "qm_hardware.json", hw_file)
    bridge = Bridge(hw_file, offline=True)
    assert len(bridge.hw.channels) == 32
    bridge.cmd_set_static({"channels": {"fem1_do3": {"on": True}}})
    r = bridge.cmd_rename_channel({"old": "fem1_do3", "new": "Repump_Shutter"})
    assert "repump_shutter" in {c["name"] for c in r["channels"]}
    assert '"repump_shutter"' in hw_file.read_text(encoding="utf-8")
    assert bridge.cmd_get_static({})["static"]["repump_shutter"] == {"on": True}
    for bad, msg in (("amp", "keyword"), ("blue2dmot", "already"), ("2x", "start with a letter")):
        with pytest.raises(ValueError, match=msg):
            bridge.cmd_rename_channel({"old": "repump_shutter", "new": bad})


def test_both_loop_orders_render(hw) -> None:
    QuantumMachinesManager.set_capabilities_offline()
    cs = _compile(hw, variables=dict(VARS, time=[10, 20]), reps=3)
    for rep_first in (True, False):
        qua = generate_qua_script(build_program(cs, rep_first=rep_first), build_qua_config(hw))
        assert qua.count("with for_(") >= 2
