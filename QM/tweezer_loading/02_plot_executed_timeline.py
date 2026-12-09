"""NOT YET PORTED to the Chimera QM channel model (aod517/galvos are DC, lattice-arm chirps,
static bias channels). Its span reconstruction still assumes the original QM demo channels.

Execute TweezerLoading on OPX hardware with timestamp_stream (or offline AST) and plot all channels.

Modes:
  --mode hardware (default):
      Opens a QM on ``--target opx``, executes the exact QUA shot sequence with
      ``timestamp_stream`` enabled on all 17 elements, fetches the hardware clock-cycle
      timestamps, prints a per-edge latency/residual table (in 4-ns clock cycles and ns),
      and plots the hardware-executed timeline.
  --demo-qua-sweep:
      Runs a 2-shot QUA ``for_`` sweep on ``--target opx`` varying stage timings,
      RF amplitudes, and RF frequencies inside a single compiled QUA job and verifies
      ``+0 cc`` alignment across all 17 channels on every shot.
  --mode offline:
      Compiles via ``quarc.render(...)`` and traces the rendered QUA AST offline.

Outputs:
    out/executed_timeline.svg           (static vector plot)
    out/executed_timeline.html          (interactive Plotly HTML plot)
    out/timestamp_stream_report.json    (hardware timestamp & cycle-error report)
"""

from __future__ import annotations

import argparse
import ast
from dataclasses import dataclass, replace
import json
from pathlib import Path
from typing import Any

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import quarc

from tweezer_loading.config import (
    ALL_ELEMENTS,
    ARB_WAVEFORM_PIPELINE_LEAD_CC,
    DEFAULT_CONFIG_PATH,
    NS_PER_CC,
    RAMP_TO_ZERO_WALL_CC,
    RF_CHANNEL_NAMES,
    STICKY_RF_CHANNELS,
    TimingsConfig,
    TweezerLoadingSettings,
    build_qua_config,
    load_settings,
    ms_to_cc,
)
from tweezer_loading.modules.tweezer_loading import TweezerLoading, TweezerLoadingModuleConfig
from tweezer_loading.timeline import (
    SequenceSchedule,
    build_schedule,
    declare_shot_params,
    emit_cleanup_qua,
    emit_shot_qua,
)

ROOT = Path(__file__).resolve().parent
CC_TO_MS = NS_PER_CC / 1_000_000.0


@dataclass(frozen=True)
class ExecutedSpan:
    """One executed interval on an element (from hardware timestamp_stream or offline AST)."""

    element: str
    start_cc: int
    end_cc: int
    start_val: float
    end_val: float
    kind: str  # "off", "on", "ramp"

    @property
    def start_ms(self) -> float:
        return self.start_cc * CC_TO_MS

    @property
    def end_ms(self) -> float:
        return self.end_cc * CC_TO_MS


@dataclass(frozen=True)
class TimestampEventSpec:
    """Expected hardware timestamp_stream event for one element."""

    event: str
    expected_edge_cc: int
    offset_cc: int = 0


def expected_timestamp_events(
    schedule: SequenceSchedule,
    timings: TimingsConfig | None = None,
) -> dict[str, list[TimestampEventSpec]]:
    """Return expected timestamp_stream events per element for one shot at ``timings``."""
    t = timings or schedule.default_timings
    out: dict[str, list[TimestampEventSpec]] = {}
    for el in ALL_ELEMENTS:
        segs = schedule.channels[el]
        events: list[TimestampEventSpec] = []
        if el in STICKY_RF_CHANNELS:
            active = False
            for seg in segs:
                s_cc = seg.start_cc(t)
                if seg.kind == "off":
                    if active:
                        events.append(TimestampEventSpec("off_r2z", s_cc, offset_cc=RAMP_TO_ZERO_WALL_CC))
                        active = False
                elif seg.kind == "on":
                    events.append(TimestampEventSpec("on" if not active else "hold_after_ramp", s_cc))
                    active = True
                else:
                    events.append(TimestampEventSpec(seg.kind, s_cc, offset_cc=-ARB_WAVEFORM_PIPELINE_LEAD_CC))
                    active = True
        else:
            for seg in segs:
                if seg.kind == "on":
                    events.append(TimestampEventSpec("on", seg.start_cc(t)))
        out[el] = events
    return out


def _fetch_stream_ints(job, name: str) -> list[int]:
    handle = job.result_handles.get(name)
    if handle is None:
        return []
    raw = handle.fetch_all()
    if raw is None:
        return []
    if isinstance(raw, np.ndarray) and raw.dtype.names and "value" in raw.dtype.names:
        return [int(x) for x in raw["value"].tolist()]
    vals: list[int] = []
    for row in np.atleast_1d(raw):
        if isinstance(row, np.void) and row.dtype.names and "value" in row.dtype.names:
            vals.append(int(row["value"]))
        elif isinstance(row, (list, tuple)):
            vals.append(int(row[0]))
        else:
            vals.append(int(row))
    return vals


def execute_hardware_timestamps(
    settings: TweezerLoadingSettings,
    schedule: SequenceSchedule,
    *,
    target: str = "opx",
    repeats: int = 1,
    demo_qua_sweep: bool = False,
    close_other_machines: bool = False,
    timeout_s: float = 120.0,
) -> tuple[dict[str, list[ExecutedSpan]], int, dict[str, Any]]:
    """Run on OPX hardware with timestamp_stream and reconstruct exact executed spans."""
    from qm import QuantumMachinesManager
    from qm.qua import assign, declare, for_, if_, program

    shot_timings: list[TimingsConfig]
    if demo_qua_sweep:
        repeats = 2
        t0 = settings.timings
        t1 = replace(
            t0,
            tweezerramptime_ms=t0.tweezerramptime_ms + 1.0,
            hold_time_ms=t0.hold_time_ms + 2.0,
            blueimgtime_ms=t0.blueimgtime_ms + 0.5,
        )
        t1.validate(arb_ramp_comp_cc=settings.arb_ramp_comp_cc)
        shot_timings = [t0, t1]
    else:
        shot_timings = [settings.timings] * repeats

    with program() as prog:
        shot = declare(int)
        params = declare_shot_params(settings, schedule, enable_timestamp_stream=True)
        emit_cleanup_qua()
        with for_(shot, 0, shot < repeats, shot + 1):
            if demo_qua_sweep:
                with if_(shot == 1):
                    assign(
                        params.timings_cc["tweezerramptime_ms"],
                        ms_to_cc(shot_timings[1].tweezerramptime_ms, field_name="tweezerramptime_ms"),
                    )
                    assign(
                        params.timings_cc["hold_time_ms"],
                        ms_to_cc(shot_timings[1].hold_time_ms, field_name="hold_time_ms"),
                    )
                    assign(
                        params.timings_cc["blueimgtime_ms"],
                        ms_to_cc(shot_timings[1].blueimgtime_ms, field_name="blueimgtime_ms"),
                    )
                    params.set_rf_amp_v("aod517", 0.35, settings)
                    assign(params.rf_freq_hz["greenmot"], settings.rf_channels["greenmot"].frequency_hz + 5_000_000)
            emit_shot_qua(settings, schedule, params, enable_timestamp_stream=True)
        emit_cleanup_qua()

    named = quarc.target(target)
    kwargs: dict[str, Any] = {"host": named.host}
    for key in ("cluster_name", "port"):
        val = getattr(named, key, None)
        if val is not None:
            kwargs[key] = val

    qmm = QuantumMachinesManager(**kwargs)
    qm = qmm.open_qm(build_qua_config(settings), close_other_machines=close_other_machines)
    try:
        job = qm.execute(prog)
        job.result_handles.wait_for_all_values(timeout=timeout_s)
        raw_ts = {el: _fetch_stream_ints(job, f"ts_{el}") for el in ALL_ELEMENTS}
    finally:
        qm.close()

    init_delay_cc = ms_to_cc(settings.timings.init_delay_ms, field_name="init_delay_ms")
    if not raw_ts["blue2dmot"]:
        raise RuntimeError("No timestamps received on ts_blue2dmot")

    expected_per_shot = [expected_timestamp_events(schedule, t_cfg) for t_cfg in shot_timings]
    n_per_shot = {el: len(expected_per_shot[0][el]) for el in ALL_ELEMENTS}
    for el in ALL_ELEMENTS:
        got = len(raw_ts[el])
        want = n_per_shot[el] * repeats
        if got != want:
            raise RuntimeError(f"ts_{el}: expected {want} timestamps across {repeats} shot(s), got {got}")

    shot0_origin_cc = raw_ts["blue2dmot"][0] - init_delay_cc
    report_rows: list[dict[str, Any]] = []
    spans_by_el: dict[str, list[ExecutedSpan]] = {el: [] for el in ALL_ELEMENTS}
    max_end_cc = 0

    for shot_idx in range(repeats):
        t_cfg = shot_timings[shot_idx]
        # Anchor each shot's t=0 to its own post-align start via blue2dmot's fixed init_delay_cc.
        shot_origin_cc = raw_ts["blue2dmot"][shot_idx * n_per_shot["blue2dmot"]] - init_delay_cc
        plot_offset_cc = shot_origin_cc - shot0_origin_cc

        for el in ALL_ELEMENTS:
            cnt = n_per_shot[el]
            shot_ts_rel = [t - shot_origin_cc for t in raw_ts[el][shot_idx * cnt : (shot_idx + 1) * cnt]]
            exp_specs = expected_per_shot[shot_idx][el]

            for meas_cc, spec in zip(shot_ts_rel, exp_specs, strict=True):
                meas_edge_cc = meas_cc - spec.offset_cc
                delta_cc = meas_edge_cc - spec.expected_edge_cc
                report_rows.append(
                    {
                        "shot": shot_idx,
                        "element": el,
                        "event": spec.event,
                        "expected_cc": spec.expected_edge_cc,
                        "measured_cc": meas_edge_cc,
                        "delta_cc": delta_cc,
                        "delta_ns": delta_cc * NS_PER_CC,
                        "expected_ms": spec.expected_edge_cc * CC_TO_MS,
                        "measured_ms": meas_edge_cc * CC_TO_MS,
                    }
                )

            shot_ts = [t + plot_offset_cc for t in shot_ts_rel]
            if el in STICKY_RF_CHANNELS:
                amp_v = 0.35 if (demo_qua_sweep and shot_idx == 1 and el == "aod517") else settings.rf_channels[el].amplitude_v
                cursor = spans_by_el[el][-1].end_cc if spans_by_el[el] else 0
                if el == "aod517":
                    t_on1 = shot_ts[0]
                    t_off1 = shot_ts[1] - RAMP_TO_ZERO_WALL_CC
                    t_r1_s = shot_ts[2] + ARB_WAVEFORM_PIPELINE_LEAD_CC
                    t_r1_e = shot_ts[3]
                    t_off2 = shot_ts[4] - RAMP_TO_ZERO_WALL_CC
                    t_r2_s = shot_ts[5] + ARB_WAVEFORM_PIPELINE_LEAD_CC
                    t_r2_e = shot_ts[6]
                    t_off3 = shot_ts[7] - RAMP_TO_ZERO_WALL_CC
                    spans_by_el[el].extend(
                        [
                            ExecutedSpan(el, cursor, t_on1, 0.0, 0.0, "off"),
                            ExecutedSpan(el, t_on1, t_off1, amp_v, amp_v, "on"),
                            ExecutedSpan(el, t_off1, t_off1 + RAMP_TO_ZERO_WALL_CC, amp_v, 0.0, "ramp"),
                            ExecutedSpan(el, t_off1 + RAMP_TO_ZERO_WALL_CC, t_r1_s, 0.0, 0.0, "off"),
                            ExecutedSpan(el, t_r1_s, t_r1_e, 0.0, amp_v, "ramp"),
                            ExecutedSpan(el, t_r1_e, t_off2, amp_v, amp_v, "on"),
                            ExecutedSpan(el, t_off2, t_off2 + RAMP_TO_ZERO_WALL_CC, amp_v, 0.0, "ramp"),
                            ExecutedSpan(el, t_off2 + RAMP_TO_ZERO_WALL_CC, t_r2_s, 0.0, 0.0, "off"),
                            ExecutedSpan(el, t_r2_s, t_r2_e, 0.0, amp_v, "ramp"),
                            ExecutedSpan(el, t_r2_e, t_off3, amp_v, amp_v, "on"),
                            ExecutedSpan(el, t_off3, t_off3 + RAMP_TO_ZERO_WALL_CC, amp_v, 0.0, "ramp"),
                        ]
                    )
                elif el == "nrlattice":
                    t_on1 = shot_ts[0]
                    t_off1 = shot_ts[1] - RAMP_TO_ZERO_WALL_CC
                    t_on2 = shot_ts[2]
                    t_rd_s = shot_ts[3] + ARB_WAVEFORM_PIPELINE_LEAD_CC
                    t_rd_e = shot_ts[4] - RAMP_TO_ZERO_WALL_CC
                    spans_by_el[el].extend(
                        [
                            ExecutedSpan(el, cursor, t_on1, 0.0, 0.0, "off"),
                            ExecutedSpan(el, t_on1, t_off1, amp_v, amp_v, "on"),
                            ExecutedSpan(el, t_off1, t_off1 + RAMP_TO_ZERO_WALL_CC, amp_v, 0.0, "ramp"),
                            ExecutedSpan(el, t_off1 + RAMP_TO_ZERO_WALL_CC, t_on2, 0.0, 0.0, "off"),
                            ExecutedSpan(el, t_on2, t_rd_s, amp_v, amp_v, "on"),
                            ExecutedSpan(el, t_rd_s, t_rd_e, amp_v, 0.0, "ramp"),
                            ExecutedSpan(el, t_rd_e, t_rd_e + RAMP_TO_ZERO_WALL_CC, 0.0, 0.0, "off"),
                        ]
                    )
            else:
                active_segs = [s for s in schedule.channels[el] if s.kind == "on"]
                level = settings.rf_channels[el].amplitude_v if el in RF_CHANNEL_NAMES else 1.0
                cursor = spans_by_el[el][-1].end_cc if spans_by_el[el] else 0
                for meas_start_cc, seg in zip(shot_ts, active_segs, strict=True):
                    if meas_start_cc > cursor:
                        spans_by_el[el].append(ExecutedSpan(el, cursor, meas_start_cc, 0.0, 0.0, "off"))
                    meas_end_cc = meas_start_cc + seg.duration_cc(t_cfg)
                    spans_by_el[el].append(ExecutedSpan(el, meas_start_cc, meas_end_cc, level, level, "on"))
                    cursor = meas_end_cc

            max_end_cc = max(max_end_cc, plot_offset_cc + schedule.total_cc(t_cfg), spans_by_el[el][-1].end_cc)

    for el in ALL_ELEMENTS:
        last_end = spans_by_el[el][-1].end_cc if spans_by_el[el] else 0
        if last_end < max_end_cc:
            spans_by_el[el].append(ExecutedSpan(el, last_end, max_end_cc, 0.0, 0.0, "off"))

    report = {
        "mode": "hardware_sweep" if demo_qua_sweep else "hardware",
        "target": target,
        "controller": settings.controller,
        "arb_ramp_comp_cc": settings.arb_ramp_comp_cc,
        "repeats": repeats,
        "total_cc": max_end_cc,
        "total_ms": max_end_cc * CC_TO_MS,
        "events": report_rows,
    }
    return spans_by_el, max_end_cc, report


# --------------------------------------------------------------------------- #
# Offline AST fallback (when no OPX is connected)
# --------------------------------------------------------------------------- #
def _eval_num(node: ast.AST, env: dict[str, float]) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.Name) and node.id in env:
        return float(env[node.id])
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_eval_num(node.operand, env)
    if isinstance(node, ast.BinOp):
        left = _eval_num(node.left, env)
        right = _eval_num(node.right, env)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
    raise ValueError(f"Unsupported AST numeric node: {ast.dump(node)}")


def _eval_str(node: ast.AST) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    raise ValueError(f"Unsupported string AST node: {ast.dump(node)}")


def trace_rendered_qua_offline(
    rendered_qua: str,
    settings: TweezerLoadingSettings,
    *,
    repeats: int = 1,
) -> tuple[dict[str, list[ExecutedSpan]], int]:
    """Trace rendered QUA AST offline (models ideal 0-cycle scalar overhead)."""
    tree = ast.parse(rendered_qua)

    def _find_for(stmts: list[ast.stmt]):
        for idx, stmt in enumerate(stmts):
            if isinstance(stmt, ast.With):
                for item in stmt.items:
                    if (
                        isinstance(item.context_expr, ast.Call)
                        and isinstance(item.context_expr.func, ast.Name)
                        and item.context_expr.func.id == "for_"
                    ):
                        return stmts[:idx], stmt.body, stmts[idx + 1 :]
                found = _find_for(stmt.body)
                if found is not None:
                    inner_pre, loop_b, inner_post = found
                    return [*stmts[:idx], *inner_pre], loop_b, [*inner_post, *stmts[idx + 1 :]]
        return None

    found = _find_for(tree.body)
    if found is None:
        raise RuntimeError("Could not find `with for_(...)` in rendered QUA")
    pre_loop, loop_body, post_loop = found

    clocks = {el: 0 for el in ALL_ELEMENTS}
    levels = {el: 0.0 for el in ALL_ELEMENTS}
    spans: dict[str, list[ExecutedSpan]] = {el: [] for el in ALL_ELEMENTS}
    env: dict[str, float] = {}

    def _record(el: str, dur_cc: int, sv: float, ev: float, kind: str) -> None:
        t0 = clocks[el]
        t1 = t0 + dur_cc
        spans[el].append(ExecutedSpan(el, t0, t1, sv, ev, kind))
        clocks[el] = t1
        levels[el] = ev

    def _run(stmts: list[ast.stmt]) -> None:
        for stmt in stmts:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                if isinstance(stmt.value, ast.Call) and isinstance(stmt.value.func, ast.Name) and stmt.value.func.id == "declare":
                    kw = {k.arg: k.value for k in stmt.value.keywords if k.arg is not None}
                    if "value" in kw:
                        env[stmt.targets[0].id] = _eval_num(kw["value"], env)
                continue
            if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
                continue
            call = stmt.value
            if not isinstance(call.func, ast.Name):
                continue
            fn = call.func.id
            if fn == "assign" and isinstance(call.args[0], ast.Name):
                if (
                    isinstance(call.args[1], ast.Subscript)
                    and isinstance(call.args[1].value, ast.Name)
                    and call.args[1].value.id.startswith("input_stream_")
                ):
                    continue
                env[call.args[0].id] = _eval_num(call.args[1], env)
            elif fn == "align":
                els = [_eval_str(a) for a in call.args] if call.args else list(ALL_ELEMENTS)
                t_max = max(clocks[el] for el in els)
                for el in els:
                    if clocks[el] < t_max:
                        held = levels[el] if el in STICKY_RF_CHANNELS else 0.0
                        _record(el, t_max - clocks[el], held, held, "on" if held > 0 else "off")
            elif fn == "wait":
                dur_cc = int(round(_eval_num(call.args[0], env)))
                for a in call.args[1:]:
                    el = _eval_str(a)
                    held = levels[el] if el in STICKY_RF_CHANNELS else 0.0
                    _record(el, dur_cc, held, held, "on" if held > 0 else "off")
            elif fn == "ramp_to_zero":
                el = _eval_str(call.args[0])
                dur_cc = int(round(_eval_num(call.args[1], env))) if len(call.args) > 1 else 4
                sv = levels[el]
                _record(el, dur_cc, sv, 0.0, "ramp" if sv != 0.0 else "off")
            elif fn == "play":
                op = _eval_str(call.args[0])
                el = _eval_str(call.args[1])
                kw = {k.arg: k.value for k in call.keywords if k.arg is not None}
                dur_cc = int(round(_eval_num(kw["duration"], env))) if "duration" in kw else 4
                scale = _eval_num(kw["amplitude_scale"], env) if "amplitude_scale" in kw else 1.0
                if op == "ramp_arb":
                    ceiling = settings.rf_channels[el].max_amplitude_v
                    sv = levels[el]
                    _record(el, dur_cc, sv, sv + ceiling * scale, "ramp")
                elif op == "stamp":
                    sv = levels[el]
                    _record(el, dur_cc, sv, sv, "on" if sv > 0 else "off")
                elif el in RF_CHANNEL_NAMES:
                    av = settings.rf_channels[el].max_amplitude_v * scale
                    _record(el, dur_cc, av, av, "on")
                else:
                    _record(el, dur_cc, 1.0 if op == "on" else 0.0, 1.0 if op == "on" else 0.0, op)

    _run(pre_loop)
    for _ in range(repeats):
        _run(loop_body)
    _run(post_loop)
    return spans, max(clocks.values())


# --------------------------------------------------------------------------- #
# Plotting & reporting
# --------------------------------------------------------------------------- #
def _spans_to_xy(spans: list[ExecutedSpan]) -> tuple[list[float], list[float]]:
    xs: list[float] = []
    ys: list[float] = []
    for s in spans:
        if not xs:
            xs.extend([s.start_ms, s.end_ms])
            ys.extend([s.start_val, s.end_val])
        else:
            if abs(ys[-1] - s.start_val) > 1e-12:
                xs.append(s.start_ms)
                ys.append(s.start_val)
            xs.append(s.end_ms)
            ys.append(s.end_val)
    return xs, ys


def print_hardware_report(report: dict[str, Any]) -> None:
    print(
        f"\nHardware timestamp_stream report on target={report['target']!r} "
        f"(mode={report['mode']}, arb_ramp_comp_cc={report['arb_ramp_comp_cc']} cc, "
        f"total={report['total_ms']:.6f} ms):"
    )
    print(
        f"  {'Shot':>4s} {'Element':15s} {'Event':15s} {'Expected (ms)':>14s} "
        f"{'Measured (ms)':>14s} {'Delta (cc)':>11s} {'Delta (ns)':>11s}"
    )
    print("  " + "-" * 89)
    for row in report["events"]:
        marker = " <--" if row["delta_cc"] != 0 or row["element"] in STICKY_RF_CHANNELS else ""
        print(
            f"  {row['shot']:4d} {row['element']:15s} {row['event']:15s} "
            f"{row['expected_ms']:14.6f} {row['measured_ms']:14.6f} "
            f"{row['delta_cc']:+11d} {row['delta_ns']:+11d}{marker}"
        )


def write_plotly_html(
    spans_by_el: dict[str, list[ExecutedSpan]],
    settings: TweezerLoadingSettings,
    total_cc: int,
    out_path: Path,
    *,
    title_prefix: str,
) -> None:
    n = len(ALL_ELEMENTS)
    fig = make_subplots(
        rows=n,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.008,
        subplot_titles=[
            (
                f"{el} (RF S{settings.rf_channels[el].fem} AO{settings.rf_channels[el].ao_port}, "
                f"{settings.rf_channels[el].frequency_hz / 1e6:.0f} MHz, "
                f"{settings.rf_channels[el].amplitude_v:.2f} V)"
                if el in RF_CHANNEL_NAMES
                else f"{el} (DO S{settings.digital_channels[el].fem} DO{settings.digital_channels[el].do_port})"
            )
            for el in ALL_ELEMENTS
        ],
    )
    for idx, el in enumerate(ALL_ELEMENTS, start=1):
        xs, ys = _spans_to_xy(spans_by_el[el])
        color = "#d97706" if el in STICKY_RF_CHANNELS else ("#2563eb" if el in RF_CHANNEL_NAMES else "#059669")
        fig.add_trace(
            go.Scatter(
                x=xs,
                y=ys,
                mode="lines",
                name=el,
                line=dict(color=color, width=2),
                fill="tozeroy",
                hovertemplate="t = %{x:.6f} ms<br>level = %{y:.4f}<extra>" + el + "</extra>",
            ),
            row=idx,
            col=1,
        )
        ymax = (settings.rf_channels[el].amplitude_v * 1.15) if el in RF_CHANNEL_NAMES else 1.15
        fig.update_yaxes(range=[-0.05 * ymax, ymax], showticklabels=False, row=idx, col=1)

    total_ms = total_cc * CC_TO_MS
    fig.update_xaxes(title_text="OPX Time (ms)", range=[0, total_ms], row=n, col=1)
    fig.update_layout(
        title=f"{title_prefix} (arb_ramp_comp_cc={settings.arb_ramp_comp_cc} cc, total={total_ms:.6f} ms)",
        height=max(900, 62 * n),
        showlegend=False,
        margin=dict(l=40, r=20, t=60, b=40),
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.write_html(str(out_path))


def write_svg(
    spans_by_el: dict[str, list[ExecutedSpan]],
    settings: TweezerLoadingSettings,
    total_cc: int,
    out_path: Path,
    *,
    title_prefix: str,
) -> None:
    total_ms = total_cc * CC_TO_MS
    width = 1180
    left = 235
    right = 30
    top = 56
    row_h = 34
    gap = 8
    bottom = 52
    plot_w = width - left - right
    height = top + len(ALL_ELEMENTS) * (row_h + gap) + bottom

    def x_px(t_ms: float) -> float:
        return left + (t_ms / total_ms) * plot_w

    lines: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{left}" y="26" font-family="sans-serif" font-size="16" font-weight="600" fill="#111827">'
        f"{title_prefix} (arb_ramp_comp_cc={settings.arb_ramp_comp_cc} cc, total={total_ms:.6f} ms)</text>",
        f'<text x="{left}" y="44" font-family="sans-serif" font-size="11" fill="#4b5563">'
        f"Blue = RF (step-gated)   |   Amber = RF (runtime stretched arb ramp: aod517, nrlattice)   |   Green = Digital TTL</text>",
    ]

    tick = 0.0
    while tick <= total_ms + 1e-9:
        xp = x_px(tick)
        lines.append(
            f'<line x1="{xp:.2f}" y1="{top}" x2="{xp:.2f}" y2="{height - bottom}" '
            f'stroke="#e5e7eb" stroke-width="1"/>'
        )
        lines.append(
            f'<text x="{xp:.2f}" y="{height - bottom + 18}" text-anchor="middle" '
            f'font-family="sans-serif" font-size="11" fill="#374151">{tick:.0f} ms</text>'
        )
        tick += 50.0

    for i, el in enumerate(ALL_ELEMENTS):
        y0 = top + i * (row_h + gap)
        y_base = y0 + row_h
        if el in RF_CHANNEL_NAMES:
            ch = settings.rf_channels[el]
            ymax = ch.amplitude_v
            label = f"{el} (S{ch.fem} AO{ch.ao_port}, {ch.amplitude_v:.2f}V)"
            stroke = "#d97706" if el in STICKY_RF_CHANNELS else "#2563eb"
            fill = "#fef3c7" if el in STICKY_RF_CHANNELS else "#dbeafe"
        else:
            ch = settings.digital_channels[el]
            ymax = 1.0
            label = f"{el} (S{ch.fem} DO{ch.do_port})"
            stroke = "#059669"
            fill = "#d1fae5"

        lines.append(
            f'<rect x="{left}" y="{y0}" width="{plot_w}" height="{row_h}" fill="#f9fafb" stroke="#e5e7eb" stroke-width="0.75"/>'
        )
        lines.append(
            f'<text x="{left - 10}" y="{y0 + row_h * 0.65:.1f}" text-anchor="end" '
            f'font-family="monospace" font-size="11" fill="#111827">{label}</text>'
        )

        xs, ys = _spans_to_xy(spans_by_el[el])
        pts = [
            f"{x_px(x):.2f},{y_base - (max(0.0, y) / ymax) * (row_h - 6):.2f}"
            for x, y in zip(xs, ys, strict=True)
        ]
        poly_pts = [f"{x_px(0.0):.2f},{y_base:.2f}", *pts, f"{x_px(total_ms):.2f},{y_base:.2f}"]
        lines.append(f'<polygon points="{" ".join(poly_pts)}" fill="{fill}" opacity="0.85"/>')
        lines.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{stroke}" stroke-width="1.6"/>')

    lines.append(
        f'<text x="{left + plot_w / 2:.1f}" y="{height - 10}" text-anchor="middle" '
        f'font-family="sans-serif" font-size="12" font-weight="500" fill="#111827">OPX Time (ms)</text>'
    )
    lines.append("</svg>")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Execute TweezerLoading with hardware timestamp_stream (or offline AST) and plot."
    )
    parser.add_argument("--mode", choices=("hardware", "offline"), default="hardware")
    parser.add_argument("--target", default="opx", help="QuARC OPX target name (for --mode hardware)")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help="Path to JSON config")
    parser.add_argument(
        "--arb-ramp-comp-cc",
        type=int,
        default=None,
        help="Override arb_ramp_comp_cc without editing JSON",
    )
    parser.add_argument("--repeats", type=int, default=1, help="Number of shots to execute")
    parser.add_argument(
        "--demo-qua-sweep",
        action="store_true",
        help="Run a 2-shot QUA for_ sweep varying timings, RF amp, and RF freq in one job",
    )
    parser.add_argument("--close-other-machines", action="store_true")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "out", help="Output directory")
    args = parser.parse_args()

    settings = load_settings(args.config)
    if args.arb_ramp_comp_cc is not None:
        settings = replace(settings, arb_ramp_comp_cc=int(args.arb_ramp_comp_cc))
        settings.validate()
    schedule = build_schedule(settings)

    if args.mode == "hardware":
        spans_by_el, total_cc, report = execute_hardware_timestamps(
            settings,
            schedule,
            target=args.target,
            repeats=args.repeats,
            demo_qua_sweep=args.demo_qua_sweep,
            close_other_machines=args.close_other_machines,
        )
        print_hardware_report(report)
        report_path = args.out_dir / "timestamp_stream_report.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"\nSaved timestamp report: {report_path}")
        title_prefix = (
            f"OPX Hardware QUA Sweep — TweezerLoading ({args.target})"
            if args.demo_qua_sweep
            else f"OPX Hardware timestamp_stream — TweezerLoading ({args.target})"
        )
    else:
        rendered = quarc.render(
            quarc.module(TweezerLoading, config=TweezerLoadingModuleConfig(config_path=str(args.config))),
            root=ROOT,
        )
        spans_by_el, total_cc = trace_rendered_qua_offline(rendered, settings, repeats=args.repeats)
        title_prefix = "Offline Rendered QUA — TweezerLoading"

    html_path = args.out_dir / "executed_timeline.html"
    svg_path = args.out_dir / "executed_timeline.svg"
    write_plotly_html(spans_by_el, settings, total_cc, html_path, title_prefix=title_prefix)
    write_svg(spans_by_el, settings, total_cc, svg_path, title_prefix=title_prefix)
    print(f"Saved interactive plot: {html_path}")
    print(f"Saved vector plot:      {svg_path}")


if __name__ == "__main__":
    main()
