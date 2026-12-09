"""Offline tests for QM/tweezer_loading (no OPX hardware required)."""

from __future__ import annotations

import ast
from dataclasses import replace
import json
from pathlib import Path

import pytest
import quarc
from qm import QuantumMachinesManager
from qm.program._qua_config_schema import load_config

from tweezer_loading.config import (
    ALL_ELEMENTS,
    CONFIG_ELEMENTS,
    DC_CHANNEL_NAMES,
    DEFAULT_CONFIG_PATH,
    DIGITAL_CHANNEL_NAMES,
    LATTICE_ARM_CHANNELS,
    RF_CHANNEL_NAMES,
    STICKY_CHANNELS,
    SWEEPABLE_TIMINGS,
    build_qua_config,
    load_settings,
    ms_to_cc,
)
from tweezer_loading.modules.tweezer_loading import TweezerLoading, TweezerLoadingModuleConfig
from tweezer_loading.packets import pack_shot_params
from tweezer_loading.timeline import TIMELINE_ANALOG, DurationExpr, build_schedule

ROOT = Path(__file__).resolve().parents[1]


def _write_patched_json(tmp_path: Path, patch_fn) -> Path:
    data = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    patch_fn(data)
    out = tmp_path / "tweezer_loading.json"
    out.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return out


def test_default_config_validates_with_qm_schema() -> None:
    QuantumMachinesManager.set_capabilities_offline()
    settings = load_settings(DEFAULT_CONFIG_PATH)
    qua_cfg = build_qua_config(settings)
    assert load_config(qua_cfg) is not None

    assert set(qua_cfg["controllers"]["con1"]["fems"]) == {1, 2}
    assert set(qua_cfg["elements"]) == set(CONFIG_ELEMENTS)
    assert set(qua_cfg["controllers"]["con1"]["fems"][1]["analog_outputs"]) == set(range(1, 9))
    assert set(qua_cfg["controllers"]["con1"]["fems"][2]["analog_outputs"]) == set(range(1, 9))
    assert set(qua_cfg["controllers"]["con1"]["fems"][1]["digital_outputs"]) == {1, 2}
    assert set(qua_cfg["controllers"]["con1"]["fems"][2]["digital_outputs"]) == {1, 2, 3, 4}
    for name in RF_CHANNEL_NAMES:
        assert qua_cfg["elements"][name]["operations"]["on"] == "const_direct_pulse"
    for name in DC_CHANNEL_NAMES:
        assert qua_cfg["elements"][name]["intermediate_frequency"] == 0
        assert qua_cfg["elements"][name]["operations"]["on"] == "const_amplified_pulse"
    for name in DIGITAL_CHANNEL_NAMES:
        assert qua_cfg["elements"][name]["operations"]["on"] == "ttl_high"
    for name in STICKY_CHANNELS:
        assert qua_cfg["elements"][name]["sticky"]["analog"] is True


def test_sync_enabled_config_validates_with_qm_schema(tmp_path: Path) -> None:
    QuantumMachinesManager.set_capabilities_offline()
    cfg_path = _write_patched_json(tmp_path, lambda d: d["sync"].update({"enabled": True}))
    qua_cfg = build_qua_config(load_settings(cfg_path))
    assert load_config(qua_cfg) is not None
    assert 1 in qua_cfg["controllers"]["con1"]["fems"][1]["digital_inputs"]


def test_schedule_matches_mscript_total_and_symbolic_sweeps() -> None:
    settings = load_settings(DEFAULT_CONFIG_PATH)
    sched = build_schedule(settings)
    t = settings.timings
    expected_total_ms = (
        308.001
        + t.coreshellloadtime_ms
        + t.cooltime_ms
        + t.overlaptime_ms
        + t.tweezerramptime_ms
        + 2 * t.hold_time_ms
        + 2 * t.blueimgtime_ms
    )
    assert sched.total_ms() == pytest.approx(expected_total_ms, abs=1e-9)

    for name in ALL_ELEMENTS:
        segs = sched.channels[name]
        assert segs[0].start_cc(t) == 0
        assert segs[-1].end_cc(t) == sched.total_cc(t)
        for prev, nxt in zip(segs, segs[1:], strict=False):
            assert prev.end_cc(t) == nxt.start_cc(t)
            assert prev.duration_cc(t) > 0

    # Verify symbolic re-evaluation at swept timings without rebuilding the schedule.
    t_swept = replace(t, hold_time_ms=t.hold_time_ms + 3.0, tweezerramptime_ms=t.tweezerramptime_ms + 2.0)
    assert sched.total_ms(t_swept) == pytest.approx(expected_total_ms + 8.0, abs=1e-9)

    # Verify simultaneous transfer ramps on aod517 and nrlattice.
    aod_ramps = [s for s in sched.channels["aod517"] if s.kind == "ramp_up"]
    nrlat_ramps = [s for s in sched.channels["nrlattice"] if s.kind == "ramp_down"]
    assert len(aod_ramps) == 2
    assert len(nrlat_ramps) == 1
    assert aod_ramps[0].start == nrlat_ramps[0].start
    assert aod_ramps[0].end == nrlat_ramps[0].end

    # Lattice move: both arms chirp out / hold / chirp back over identical windows.
    pos = [s for s in sched.channels["latarm_pos"] if s.kind != "on" and s.kind != "off"]
    neg = [s for s in sched.channels["latarm_neg"] if s.kind != "on" and s.kind != "off"]
    assert [s.kind for s in pos] == ["chirp_up", "dev_hold", "chirp_down"]
    assert pos == neg
    move = settings.lattice_move
    assert pos[0].duration_cc(t) == move.rise_cc() == pos[2].duration_cc(t)
    assert pos[1].duration_cc(t) == move.flat_cc()
    assert move.chirp_rate_mhz_per_ns == 2000  # 20 MHz in 10 ms
    assert move.actual_distance_cm() == pytest.approx(move.distance_cm, abs=1e-3)
    scope_on = [s for s in sched.channels["scopetrigger"] if s.kind == "on"][0]
    assert pos[0].start == scope_on.start

    # Green cooling runs from end of tweezer ramp to end of hold.
    assert len([s for s in sched.channels["greencool"] if s.kind == "on"]) == 1

    # Verify two imaging pulses on blueimg, blueswitch, and imagepulse.
    assert len([s for s in sched.channels["imagepulse"] if s.kind == "on"]) == 2
    assert len([s for s in sched.channels["blueimg"] if s.kind == "on"]) == 4
    assert sched.channels["blueimg"] == sched.channels["blueswitch"]


def test_duration_expr_arithmetic() -> None:
    settings = load_settings(DEFAULT_CONFIG_PATH)
    e = DurationExpr.var("hold_time_ms") + DurationExpr.const(100) - DurationExpr.var("bg_tweezer_ramp_ms")
    want = (
        ms_to_cc(settings.timings.hold_time_ms, field_name="hold_time_ms")
        + 100
        - ms_to_cc(settings.timings.bg_tweezer_ramp_ms, field_name="bg_tweezer_ramp_ms")
    )
    assert e.eval_cc(settings.timings) == want


def test_pack_shot_params_validates_and_packs() -> None:
    settings = load_settings(DEFAULT_CONFIG_PATH)
    pkt = pack_shot_params(
        settings,
        timings_ms={"hold_time_ms": 15.0},
        rf_amplitude_v={"greenmot": 0.25},
        dc_value_v={"aod517": 1.25},
        rf_frequency_hz={"greenmot": 115_000_000},
    )
    assert len(pkt["timings_cc"]) == len(SWEEPABLE_TIMINGS)
    assert pkt["timings_cc"][SWEEPABLE_TIMINGS.index("hold_time_ms")] == ms_to_cc(15.0, field_name="hold_time_ms")
    assert pkt["amp_scale"][TIMELINE_ANALOG.index("greenmot")] == pytest.approx(0.5)
    assert pkt["amp_scale"][TIMELINE_ANALOG.index("aod517")] == pytest.approx(0.5)
    assert pkt["rf_freq_hz"][RF_CHANNEL_NAMES.index("greenmot")] == 115_000_000

    with pytest.raises(ValueError):
        pack_shot_params(settings, rf_amplitude_v={"greenmot": 0.9})
    with pytest.raises(ValueError):
        pack_shot_params(settings, dc_value_v={"aod517": 3.0})
    with pytest.raises(ValueError):
        pack_shot_params(settings, dc_value_v={"bias1": 1.0})  # static, not per-shot
    with pytest.raises(ValueError):
        pack_shot_params(settings, timings_ms={"hold_time_ms": 0.5})
    with pytest.raises(ValueError):
        pack_shot_params(settings, timings_ms={"unknown_ms": 1.0})


def test_tweezer_loading_module_renders_qua() -> None:
    rendered = quarc.render(
        quarc.module(
            TweezerLoading,
            config=TweezerLoadingModuleConfig(config_path=str(DEFAULT_CONFIG_PATH)),
        ),
        root=ROOT,
    )
    assert "with for_(" in rendered
    assert "update_frequency(" in rendered
    assert "ramp_arb" in rendered
    assert "amplitude_scale=" in rendered
    assert "chirp=" in rendered
    assert "update_frequency('latarm_pos', " in rendered and "'Hz', True)" in rendered  # keep_phase=True
    for name in sorted(STICKY_CHANNELS):
        assert f"ramp_to_zero('{name}'" in rendered
    assert "tweezer_loading__run_shot__timings_cc" in rendered
    assert "tweezer_loading__run_shot__amp_scale" in rendered
    assert "tweezer_loading__run_shot__rf_freq_hz" in rendered
    assert "tweezer_loading_app__run_sequence__repeats" in rendered
    for name in CONFIG_ELEMENTS:
        assert f"'{name}'" in rendered

    import inspect
    from generated.python.interfaces.tweezer_loading import TweezerLoadingStub

    pkt = pack_shot_params(
        load_settings(DEFAULT_CONFIG_PATH),
        timings_ms={"hold_time_ms": 15.0},
        dc_value_v={"aod517": 0.5},
    )
    inspect.signature(TweezerLoadingStub.run_shot).bind(object(), 1, **pkt)


def test_sync_enabled_renders_wait_for_trigger(tmp_path: Path) -> None:
    cfg_path = _write_patched_json(tmp_path, lambda d: d["sync"].update({"enabled": True}))
    rendered = quarc.render(
        quarc.module(
            TweezerLoading,
            config=TweezerLoadingModuleConfig(config_path=str(cfg_path)),
        ),
        root=ROOT,
    )
    assert "wait_for_trigger(" in rendered


def _extract_for_body(rendered_qua: str) -> list[ast.stmt]:
    tree = ast.parse(rendered_qua)

    def _find(stmts: list[ast.stmt]) -> list[ast.stmt] | None:
        for stmt in stmts:
            if isinstance(stmt, ast.With):
                for item in stmt.items:
                    if (
                        isinstance(item.context_expr, ast.Call)
                        and isinstance(item.context_expr.func, ast.Name)
                        and item.context_expr.func.id == "for_"
                    ):
                        return stmt.body
                found = _find(stmt.body)
                if found is not None:
                    return found
        return None

    body = _find(tree.body)
    assert body is not None
    return body


def test_no_back_to_back_variable_durations_on_non_sticky_channels() -> None:
    rendered = quarc.render(
        quarc.module(
            TweezerLoading,
            config=TweezerLoadingModuleConfig(config_path=str(DEFAULT_CONFIG_PATH)),
        ),
        root=ROOT,
    )
    prev_was_var: dict[str, bool] = {}
    for stmt in _extract_for_body(rendered):
        if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
            continue
        call = stmt.value
        if not isinstance(call.func, ast.Name) or call.func.id not in {"wait", "play"}:
            continue
        if call.func.id == "wait":
            el = call.args[1].value
            is_var = not isinstance(call.args[0], ast.Constant)
        else:
            el = call.args[1].value
            dur_node = next((k.value for k in call.keywords if k.arg == "duration"), None)
            is_var = dur_node is not None and not isinstance(dur_node, ast.Constant)
        if el not in STICKY_CHANNELS:
            assert not (prev_was_var.get(el, False) and is_var), f"back-to-back variable duration on {el}"
        prev_was_var[el] = is_var


def test_arb_ramp_comp_cc_shortens_preceding_wait(tmp_path: Path) -> None:
    def _aod517_pre_ramp1_const_wait_sum(rendered_qua: str) -> int:
        # Sum constant wait chunks on aod517 between first ramp_to_zero and first ramp_arb.
        in_window = False
        total = 0
        for stmt in _extract_for_body(rendered_qua):
            if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
                continue
            call = stmt.value
            if not isinstance(call.func, ast.Name):
                continue
            fn = call.func.id
            if fn == "ramp_to_zero" and call.args[0].value == "aod517":
                in_window = True
            elif in_window and fn == "play" and call.args[1].value == "aod517" and call.args[0].value == "ramp_arb":
                break
            elif in_window and fn == "wait" and call.args[1].value == "aod517" and isinstance(call.args[0], ast.Constant):
                total += int(call.args[0].value)
        return total

    base_rendered = quarc.render(
        quarc.module(
            TweezerLoading,
            config=TweezerLoadingModuleConfig(config_path=str(DEFAULT_CONFIG_PATH)),
        ),
        root=ROOT,
    )
    comp_path = _write_patched_json(tmp_path, lambda d: d.update({"arb_ramp_comp_cc": 25}))
    comp_rendered = quarc.render(
        quarc.module(
            TweezerLoading,
            config=TweezerLoadingModuleConfig(config_path=str(comp_path)),
        ),
        root=ROOT,
    )
    assert _aod517_pre_ramp1_const_wait_sum(base_rendered) == 250_242
    assert _aod517_pre_ramp1_const_wait_sum(comp_rendered) == 250_217


@pytest.mark.parametrize(
    "patch_fn",
    [
        lambda d: d["rf_channels"]["greenmot"].update({"amplitude_v": 0.6}),
        lambda d: d["dc_channels"]["aod517"].update({"value_v": 3.0}),
        lambda d: d["dc_channels"]["bias1"].update({"enabled": True}),  # 4.42 V > 2.5 V
        lambda d: d["dc_channels"]["galvo1"].update({"fem": 2, "ao_port": 3}),  # clashes with aod517
        lambda d: d["lattice_move"].update({"rise_ms": 7.0}),  # 20 MHz / 7 ms not integer mHz/ns
        lambda d: d["lattice_move"].update({"distance_cm": 50.0}),  # move longer than 44 ms window
        lambda d: d["rf_channels"]["latarm_neg"].update({"frequency_hz": 15_000_000}),  # chirps below 1 MHz
        lambda d: d["timings_ms"].update({"galvo_ramp_ms": 50.0}),
        lambda d: d["rf_channels"]["greenmot"].update({"frequency_hz": 400_000_000}),
        lambda d: d["rf_channels"]["pushbeam"].update({"fem": 3}),
        lambda d: d["timings_ms"].update({"blueshellback_ms": 50.0}),
        lambda d: d["timings_ms"].update({"hold_time_ms": 0.5}),
        lambda d: d["timings_ms"].update({"tweezerramptime_ms": 0.0005}),
        lambda d: d.update({"arb_ramp_comp_cc": -1}),
        lambda d: d.update({"arb_ramp_comp_cc": 50_000_000}),
        lambda d: d["digital_channels"]["mako2"].update({"fem": 2, "do_port": 2}),
    ],
)
def test_invalid_json_settings_are_refused(tmp_path: Path, patch_fn) -> None:
    cfg_path = _write_patched_json(tmp_path, patch_fn)
    with pytest.raises(ValueError):
        load_settings(cfg_path)
