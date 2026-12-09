# `02_tweezer_loading` — Tweezer Loading QuARC Guide

> **Chimera note:** this project was reworked for the Chimera QM channel model (see `config/tweezer_loading.json`); the channel tables and Gantt chart below still describe Quantum Machines' original demo mapping. Day-to-day use goes through [`../chimera_qm`](../chimera_qm/PROTOCOL.md); this project is kept as the reference the bridge is tested against.


Standalone QuARC project implementing the 8-stage tweezer loading sequence from
[`docs/tweezerloading.mScript`](docs/tweezerloading.mScript) (explained in
[`docs/tweezerloading_explained.md`](docs/tweezerloading_explained.md)) in a **single QUA module**
(`TweezerLoading`) targeting an OPX1000 (`con1`) with two LF-FEMs in **slots 1 and 2**.

## 1. Channel Ownership & Default LF-FEM Port Map

All 29 channel references in `tweezerloading.mScript` are accounted for below. The OPX drives **17 elements**
total (**9 cores on Slot 1**, **8 cores on Slot 2** — well within the 16-core per LF-FEM limit).

### OPX-Owned Non-DC (RF) Analog Channels (8 channels)

AOM beam switches (`on:`/`off:`) are folded directly into OPX RF amplitude gating so each beam uses a single
analog output port. All 8 RF channels use mode-level full-scale reference waveforms (`0.5 V` direct / `2.5 V`
amplified) scaled dynamically via `amp(params.rf_scale[name])`, and `aod517` / `nrlattice` use sticky analog
outputs with stretched `1000 ns` linear arbitrary ramp pulses (`ramp_arb`).

| Channel | Owner | Default Port | Sticky / Ramped | Role in `tweezerloading.mScript` |
|---|---|---|---|---|
| `blue2dmot` | OPX RF | `con1` Slot 1, `AO1` | No | 2D MOT RF tone (`dac: blue2dmot`, held ON from `t = 1 ms`) |
| `blue3dmot` | OPX RF | `con1` Slot 1, `AO2` | No | Blue 3D MOT RF tone (gated ON `101` to `102 + L ms`) |
| `greenmot` | OPX RF | `con1` Slot 1, `AO3` | No | Green MOT RF tone (gated ON `101` to `102 + L + C + O ms`) |
| `pushbeam` | OPX RF | `con1` Slot 1, `AO4` | No | Push beam RF tone (gated ON `101` to `102 + L ms`) |
| `blueimg` | OPX RF | `con1` Slot 2, `AO1` | No | Blue imaging AOM (warm-up + two `I ms` imaging pulses + end warm-up) |
| `blueswitch` | OPX RF | `con1` Slot 2, `AO2` | No | Blue switch RF tone (`blueswitchpower` + `blueswitch`, same 4 windows as `blueimg`) |
| `aod517` | OPX RF | `con1` Slot 2, `AO3` | Yes (ramped) | Tweezer AOD RF (initial hold, transfer ramp `0 -> amp` in `R ms`, 2nd-image ramp `0 -> amp` in `5 ms`) |
| `nrlattice` | OPX RF | `con1` Slot 2, `AO4` | Yes (ramped) | nr lattice RF (MOT load, re-on for overlap, transfer ramp `amp -> 0` in `R ms`) |

### OPX-Owned Digital Output Channels (9 channels)

| Channel | Owner | Default Port | Role in `tweezerloading.mScript` |
|---|---|---|---|
| `nrshutter` | OPX DO | `con1` Slot 1, `DO1` | Mechanical shutter for nr lattice (`1` to `150.001 + K ms`, reopens at `303.121 + K + 2H + 2I ms`) |
| `lattice` | OPX DO | `con1` Slot 1, `DO2` | Lattice beam switch (`101 ms` to end of shot) |
| `scopetrigger` | OPX DO | `con1` Slot 1, `DO3` | Oscilloscope trigger (`102.001 + L + C + O` to `154.061 + K + H ms`) |
| `latmove1` | OPX DO | `con1` Slot 1, `DO4` | Lattice movement device 1 trigger (`44 ms` pulse starting at `102.001 + L + C + O ms`) |
| `latmove2` | OPX DO | `con1` Slot 1, `DO5` | Lattice movement device 2 trigger (`44 ms` pulse starting at `102.001 + L + C + O ms`) |
| `blueimgshutter` | OPX DO | `con1` Slot 2, `DO1` | Blue imaging mechanical shutter (opens `4 ms` before each `I ms` imaging pulse) |
| `pixis_trg` | OPX DO | `con1` Slot 2, `DO2` | PIXIS camera exposure trigger (`4 + I ms` for both images) |
| `mako2` | OPX DO | `con1` Slot 2, `DO3` | Mako camera exposure trigger (`4 + I ms` for both images) |
| `imagepulse` | OPX DO | `con1` Slot 2, `DO4` | Imaging light pulse marker (`I ms` for both images) |

### Optional External Sync Input (1 DI channel, disabled by default)

| Channel | Owner | Default Port | Role |
|---|---|---|---|
| `sync` | OPX DI | `con1` Slot 1, `DI1` | Optional start-of-shot `wait_for_trigger` to lock the OPX to the external DC controller |

### Unowned / External Channels (Not Driven by OPX)

| Channel(s) | Owner | Role in `tweezerloading.mScript` |
|---|---|---|
| `bias1`, `bias2`, `biasz` | External DC DAC | Bias coil currents set at `t = 1 ms` and held through the sequence |
| `galvo1`, `galvo2` | External DC DAC | Galvo mirror positions: 10 ms ramp `0 -> galvo*pos` at `t = 1 ms`, 10 ms ramp `galvo*pos -> 0` at `270.121 + K + 2H + 2I ms` |
| `rsb1` | Unused | Only set to `dac: rsb1 0` at `t = 1 ms` |
| Legacy AOM TTLs (`blue3dmot`, `greenmot`, `pushbeam`, `blueimg`, `blueswitch`, `nrlattice`) | Folded into OPX RF | Replaced by direct OPX RF amplitude gating on the corresponding AO channels |

---

## 2. Full-Sequence Gantt Chart (All Channels)

The chart below shows **every channel from `tweezerloading.mScript`** — OPX RF channels, OPX DO channels,
and unowned external DC/unused channels — using the default JSON timings (`L = 50 ms`, `C = 10 ms`,
`O = 10 ms`, `R = 10 ms`, `H = 10 ms`, `I = 1 ms`, `K = L + C + O + R = 80 ms`, total `410.121 ms`).
Timestamps are plotted in integer milliseconds (sub-ms offsets `1 us` and `60 us` are rounded to the nearest ms
for display; the actual QUA schedule uses exact 4-ns clock cycles).

```mermaid
gantt
    title Tweezer Loading Full-Channel Timeline (Default JSON: L=50, C=10, O=10, R=10, H=10, I=1 ms; Total = 410.121 ms)
    dateFormat X
    axisFormat %s ms

    section Stages
    1. Init & Settle (0..101 ms)                :s1, 0, 101
    2. MOT Load (101..152 ms)                   :s2, 101, 152
    3. Cool & Overlap (152..172 ms)             :s3, 152, 172
    4. Release & Lattice Move (172..216 ms)     :s4, 172, 216
    5. Transfer & Hold (216..240 ms)            :s5, 216, 240
    6. First Image & Readout (240..349 ms)      :s6, 240, 349
    7. Background Image (349..368 ms)           :s7, 349, 368
    8. Reset (368..410 ms)                      :s8, 368, 410

    section OPX RF Channels (Slots 1 & 2 AO)
    blue2dmot (S1 AO1) ON                       :rf1, 1, 410
    blue3dmot (S1 AO2) ON                       :rf2, 101, 152
    greenmot (S1 AO3) ON                        :rf3, 101, 172
    pushbeam (S1 AO4) ON                        :rf4, 101, 152
    blueimg (S2 AO1) warm-up                    :rf5a, 1, 240
    blueimg (S2 AO1) img1                       :rf5b, 244, 245
    blueimg (S2 AO1) img2                       :rf5c, 367, 368
    blueimg (S2 AO1) end warm-up                :rf5d, 372, 410
    blueswitch (S2 AO2) warm-up                 :rf6a, 1, 240
    blueswitch (S2 AO2) img1                    :rf6b, 244, 245
    blueswitch (S2 AO2) img2                    :rf6c, 367, 368
    blueswitch (S2 AO2) end warm-up             :rf6d, 372, 410
    aod517 (S2 AO3) init hold                   :rf7a, 1, 151
    aod517 (S2 AO3) ramp up R                   :active, rf7b, 216, 226
    aod517 (S2 AO3) hold                        :rf7c, 226, 240
    aod517 (S2 AO3) bg ramp 5ms                 :active, rf7d, 349, 354
    aod517 (S2 AO3) bg hold                     :rf7e, 354, 363
    nrlattice (S2 AO4) load                     :rf8a, 101, 152
    nrlattice (S2 AO4) overlap & move           :rf8b, 162, 216
    nrlattice (S2 AO4) ramp down R              :active, rf8c, 216, 226

    section OPX Digital Channels (Slots 1 & 2 DO)
    nrshutter (S1 DO1) open                     :do1a, 1, 230
    nrshutter (S1 DO1) reopen                   :do1b, 405, 410
    lattice (S1 DO2) HIGH                       :do2, 101, 410
    scopetrigger (S1 DO3) HIGH                  :do3, 172, 244
    latmove1 (S1 DO4) 44ms                      :do4, 172, 216
    latmove2 (S1 DO5) 44ms                      :do5, 172, 216
    blueimgshutter (S2 DO1) img1                :do6a, 240, 245
    blueimgshutter (S2 DO1) img2                :do6b, 363, 368
    pixis_trg (S2 DO2) img1                     :do7a, 240, 245
    pixis_trg (S2 DO2) img2                     :do7b, 363, 368
    mako2 (S2 DO3) img1                         :do8a, 240, 245
    mako2 (S2 DO3) img2                         :do8b, 363, 368
    imagepulse (S2 DO4) img1                    :do9a, 244, 245
    imagepulse (S2 DO4) img2                    :do9b, 367, 368

    section External / Unowned Channels (Not Driven by OPX)
    bias1, bias2, biasz (Ext DC DAC) held       :crit, ext1, 1, 410
    galvo1, galvo2 (Ext DC DAC) ramp 0->pos     :crit, ext2a, 1, 11
    galvo1, galvo2 (Ext DC DAC) hold pos        :crit, ext2b, 11, 372
    galvo1, galvo2 (Ext DC DAC) ramp pos->0     :crit, ext2c, 372, 382
    rsb1 (Unused) set 0 at t=1ms                :done, ext3, 1, 2
```

### Symbolic Timestamp Reference

Let `L = coreshellloadtime`, `C = cooltime`, `O = overlaptime`, `R = tweezerramptime`, `H = hold_time`,
`I = blueimgtime`, and `K = L + C + O + R`.

- **Total sequence duration:** `308.121 + L + C + O + R + 2H + 2I ms`.
- **Stage boundaries:**
  1. Init & settle: `0 -> 101 ms`
  2. MOT load: `101 -> 102 + L ms`
  3. Cooling & overlap: `102 + L -> 102 + L + C + O ms`
  4. Release & lattice move: `102 + L + C + O -> 146.001 + L + C + O ms`
  5. Transfer & hold: `146.001 + L + C + O -> 150.001 + K + H ms`
  6. First image & readout: `150.001 + K + H -> 258.061 + K + H + I ms`
  7. Background image: `258.061 + K + H + I -> 266.121 + K + 2H + 2I ms`
  8. Reset: `266.121 + K + 2H + 2I -> 308.121 + K + 2H + 2I ms`

---

## 3. JSON Configuration Reference

Edit [`config/tweezer_loading.json`](config/tweezer_loading.json) to adjust ports, frequencies,
amplitudes, sync settings, or durations:

- `controller` / `lf_fem_slots`: OPX controller name (`"con1"`) and LF-FEM slots (`[1, 2]`).
- `arb_ramp_comp_cc`: integer 4-ns clock cycles subtracted from the `wait` immediately preceding each stretched arbitrary ramp (`aod517` and `nrlattice`) to compensate runtime QUA compute cycles if needed (verified at `0` on `opx` via `timestamp_stream`).
- `sync`: set `"enabled": true` to wait for a rising/falling edge on `DI` at the start of every shot.
- `rf_channels.<name>`:
  - `fem` (`1` or `2`), `ao_port` (`1..8`)
  - `frequency_hz` (`1_000_000..350_000_000` Hz for `mw` upsampling)
  - `amplitude_v` (`(0, 0.5]` V for `direct` mode, `(0, 2.5]` V for `amplified` mode)
- `digital_channels.<name>`: `fem` (`1` or `2`), `do_port` (`1..8`), `delay_ns`, `buffer_ns`.
- `timings_ms`: all 7 `mScript` variable durations plus all fixed stage/pulse/ramp durations. Validation
  enforces 4-ns clock-cycle alignment, `0 <= blueshellback_ms <= lattice_move_ms`, and
  `bg_pre_hold_ms + hold_time_ms >= bg_tweezer_ramp_ms` (`4 + time >= 5 ms`) so the 2nd-image `aod517`
  ramp always completes before turn-off.

---

## 4. Build, Test, and Run

```bash
cd 02_tweezer_loading
XDG_RUNTIME_DIR=/tmp uv sync
XDG_RUNTIME_DIR=/tmp uv run quarc build
XDG_RUNTIME_DIR=/tmp uv run pytest -q
```

Before running on live hardware, verify all slot 1 & 2 cabling and RF amplitudes in
`config/tweezer_loading.json`, set `WIRING_VERIFIED = True` in
[`01_run_tweezer_loading.py`](01_run_tweezer_loading.py), and run:

```bash
XDG_RUNTIME_DIR=/tmp uv run quarc run 01_run_tweezer_loading.py
```

### Hardware `timestamp_stream` Timing Verification & Plotting

To execute the sequence on `opx` with `timestamp_stream` attached to every channel transition, inspect
measured vs. expected clock cycles, and plot the hardware-executed timeline:

```bash
XDG_RUNTIME_DIR=/tmp uv run python 02_plot_executed_timeline.py --mode hardware
# Verify a 2-shot QUA for_ sweep (timings + RF amplitudes + RF frequencies in one QUA job):
XDG_RUNTIME_DIR=/tmp uv run python 02_plot_executed_timeline.py --mode hardware --demo-qua-sweep
# Offline rendered-QUA AST mode (no OPX required):
XDG_RUNTIME_DIR=/tmp uv run python 02_plot_executed_timeline.py --mode offline
```

Outputs are written to `out/executed_timeline.svg`, `out/executed_timeline.html`, and
`out/timestamp_stream_report.json`.

---

## 5. Sweeping Timings, RF Amplitudes, and RF Frequencies Without Recompiling

[`tweezer_loading/timeline.py`](tweezer_loading/timeline.py) records Stages 1–8 chronologically as symbolic
`DurationExpr` expressions over `SWEEPABLE_TIMINGS` (`coreshellloadtime_ms`, `cooltime_ms`, `overlaptime_ms`,
`lattice_move_ms`, `tweezerramptime_ms`, `hold_time_ms`, `blueimgtime_ms`, `bg_tweezer_ramp_ms`). Before each
shot's opening `align(*ALL_ELEMENTS)`, `emit_shot_qua(...)` applies `update_frequency(...)` and pre-computes
every composite segment duration register from `ShotParams`, keeping `+0 cc` (`0 ns`) inter-channel timing.

### Option A: Pure QUA `for_` Loop Sweep on the OPX

```python
with for_(self.shot, 0, self.shot < n_points, self.shot + 1):
    assign(self.params.timings_cc["hold_time_ms"], hold_start_cc + self.shot * hold_step_cc)
    self.params.set_rf_amp_v("greenmot", mot_amp_v, settings)
    assign(self.params.rf_freq_hz["greenmot"], freq_start_hz + self.shot * freq_step_hz)
    emit_shot_qua(settings, schedule, self.params)
```

### Option B: OPC Shot-by-Shot RPC (`ShotParamsPacket`)

[`tweezer_loading/packets.py`](tweezer_loading/packets.py) defines `ShotParamsPacket` (24 scalars total, fitting
in a single OPNIC/gRPC packet) and `@quarc.InterfaceSpec class ShotParamSource`:

- **OPC Python module:** return `pack_shot_params(settings, timings_ms=..., rf_amplitude_v=..., rf_frequency_hz=...)`
  from `get_shot_params(shot)` (validates 4-ns grid, ramp rules, voltage ceilings, and IF limits).
- **QUA module:** call `pkt = self.param_source.get_shot_params(self.shot)` and `apply_shot_packet(self.params, pkt)`
  right before `emit_shot_qua(settings, schedule, self.params)`.

At the end of the job, `TweezerLoading.run_sequence` executes `ramp_to_zero` on sticky RF channels
(`aod517`, `nrlattice`) and all non-sticky RF and digital outputs return to their idle off/low state.
