# Chimera ↔ QM bridge

The bridge is a small Python server that Chimera's QM window talks to. It:

- turns a QM script, with all its variations, into one QUA program and runs it on the OPX1000;
- holds the **static** channel values (the QM counterpart of the TTL and DAC panels) whenever no run is going.

```
Chimera (C++) ──TCP 127.0.0.1:9871, one JSON object per line──► chimera_qm bridge (Python 3.14, uv) ──► OPX1000 "shuckle"
```

Start it (Chimera does this automatically; by hand for testing):

```powershell
cd C:\Users\yb2\Chimera-Control\QM\chimera_qm
uv run chimera-qm-bridge            # add --offline to compile without touching the OPX
```

Hardware (channel types, ports, centre frequencies, gains, OPX address) lives in
[`../qm_hardware.json`](../qm_hardware.json). It plays the role of `Master-Configuration.txt`.

## Channel types and script commands

| Type | Examples | Commands | Static panel |
|---|---|---|---|
| `rf` | blue2dmot, greenmot, latarm_pos | `amp: ch V`, `freq: ch MHz`, `freqramp: ch f1 f2 ms` | amplitude, frequency |
| `rf_sticky` | nrlattice | `amp:`, `ampramp: ch a b ms`, `freq:` | amplitude, frequency |
| `dc` | aod517, galvo1, bias1 | `dac: ch V`, `dacramp: ch a b ms` | voltage |
| `digital` | nrshutter, pixis_trg | `on: ch`, `off: ch`, `pulseon: ch ms` | on/off |

- **RF channels have no on/off.** The amplitude is the only switch: `amp: ch 0` turns the tone fully off.
- **DC values are volts at the device.** `bias1` has `gain: 2` (×2 amplifier), so `dac: bias1 4.42` makes the LF-FEM output 2.21 V.
- **Units:** times in ms, amplitudes and voltages in V, frequencies in MHz.

Script syntax otherwise follows `.mScript`:
- `t += expr`, `t++`, `t = expr`;
- `var name value`;
- `%` comments and `/* */` comments;
- multi-token expressions in parentheses.

[`chimera_qm/qmscript.py`](chimera_qm/qmscript.py) is the reference parser, and [`examples/tweezerloading.qmScript`](examples/tweezerloading.qmScript) is the tweezer-loading sequence in this syntax.

## Messages

Every request is one line of JSON: `{"cmd": "...", ...}`, optionally with an `"id"` that is echoed back.
Every response is one line: `{"ok": true, ...}` or `{"ok": false, "error": "message for the user"}`.

| cmd | Request fields | Response |
|---|---|---|
| `ping` | | `protocol`, `offline`, `state` |
| `hardware` | | `channels`: [{`name`, `type`, `fem`, `port`, `frequency_mhz`, `min_v`, `max_v`}], `host`, `cluster_name` |
| `reload_hardware` | | re-reads `qm_hardware.json` (refused while running) |
| `check` | `shot`, optional `render`, optional `events` | compile only: `variations`, `reps`, `shot_ms` [per variation], `registers`, `warnings`; `qua` text if `render`; per-channel timeline if `events` |
| `run` | `shot`, optional `static` | compiles and starts the run, then returns at once: `run_id`, `executed`, plus the `check` fields |
| `status` | | `state` (`idle`, `holding`, `running` or `error`), `run_id`, `shots_done`, `shots_total`, `message` |
| `abort` | | halts the run and returns to the static values |
| `set_static` | `channels`: {`ch`: {`amp`, `freq`} / {`v`} / {`on`}} (partial) | `applied`: `live` / `restart` / `after_run` / `offline`, plus `static` |
| `get_static` | | `static`: current static values |
| `zero` | | every RF amplitude, DC level and digital output to 0 (frequencies kept); `applied`, `static` |

After a run finishes, or is aborted, the bridge re-applies the static values. It does this with a *live* hold program that keeps running until the next run. It works like `00_output_control`'s CW bank in customer-jila-ak, but uses the QUA IO variables instead of `quarc.Shared`:

- Every 2 ms the program polls IO1 for a new command word `seq << 7 | channel << 2 | field` and takes the value from IO2. The fields are:
  - `0`: amplitude or DC level, in signed 2^-16 counts of full scale;
  - `1`: frequency in Hz;
  - `2`: digital on.
- It applies the command in place. RF frequency changes keep the phase, and sticky levels step by the difference.
- It then saves the word to the `ack` stream. The bridge waits for that ack before sending the next command.
- Every loop pass takes exactly 2 ms on every channel, so the hold timeline stays deterministic.
- `set_static` with at most 6 changed values, such as one panel edit, is sent live (`applied: "live"`).
- Larger changes, such as opening a config or Zero All, or an ack that does not come within 1 s, restart the hold program (`applied: "restart"`).

## The `shot` object (what Chimera sends)

Chimera parses the script with its own `ScriptStream` and `Expression` and evaluates every expression for every variation with its parameter system. The bridge never sees variable names.

```json
{
  "exprs":      ["coreshellloadtime", "(44-blueshellback)"],
  "variations": [[5000, 36], [6000, 36]],
  "reps": 10,
  "commands": [
    {"op": "amp",      "ch": "blue2dmot",  "t": {"ms": 1},                "v": 0.2},
    {"op": "dacramp",  "ch": "galvo1",     "t": {"ms": 1},                "a": 0, "b": {"x": 3}, "dur": {"ms": 10}},
    {"op": "freqramp", "ch": "latarm_pos", "t": {"ms": 102.001, "x": [0]}, "a": 100, "b": 120, "dur": {"ms": 10}},
    {"op": "on",       "ch": "nrshutter",  "t": {"ms": 1}, "line": 12}
  ],
  "end": {"ms": 308.001, "x": [0, 1]}
}
```

Fields:
- **`exprs`:** the text of every expression that varies, used only in error messages. `variations[i][j]` is the value of `exprs[j]` in variation `i`.
- **Times (`t`, `dur`, `end`):** `{"ms": constant, "x": [expr indices]}`, meaning constant + Σ exprs[x]. This is exactly Chimera's `timeType`: a vector of Expressions plus a double.
- **Values (`v`, `a`, `b`, `f`):** a number, or `{"x": expr index}`.
- **`end`:** the shot length, i.e. the final `t` of the script.
- **`line`:** optional; it is quoted in error messages.

## How the sweep runs on the OPX ("the QM way")

- **One compile per run.** Every numeric quantity is pre-computed on the host for every variation: segment lengths, amplitude scales, frequencies and chirp rates.
  - Quantities that are the same in every variation become literals.
  - Swept quantities become QUA registers, loaded from a QUA array at the start of each variation.
- **The order of operations on a channel must not change between variations.** The bridge refuses such scripts with a clear error.
- **Program loop:** `for variation: load registers; for rep: reset to static state; align; shot`.
- **Shots start from the static state.** Channels the script never touches, for example the bias coils, keep their static values during the run.
  - Sticky outputs are reset (`ramp_to_zero`) and re-set to their static level before every shot, outside the timed region, so no rounding error accumulates.
  - Non-sticky RF and digital outputs are dark for the few hundred ns between shots.
- **Duration limits:** waits and plays longer than 64 ms are split into pieces. Scanned waits get a constant head before the variable part so register loading never leaves a gap.
- **Frequency ramps** are QUA linear chirps with rate (f2−f1)/dur in mHz/ns.
  - If that rate isn't an integer, the bridge warns that the ramp will end slightly off f2.
  - After the chirp the frequency is set to f2 with `keep_phase=True`.

## Not yet verified on hardware

The OPX was off when this was written. Check these with a scope or `timestamp_stream` before trusting a run:

1. Sticky outputs add a new play on top of the held level. The bridge relies on this for level steps and ramps, as the QM tweezer-loading example does.
2. The phase stays continuous across chirp → `update_frequency(..., keep_phase=True)` → hold.
3. The live hold loop is gapless on non-sticky RF and digital outputs, IO polling works with every element running on its own core, and a live edit lands within a few ms with the ack.
4. `+0 cc` alignment between channels inside a shot, including after register-loaded waits.
5. The job-status and progress calls in `opx.py` against the installed `qm-qua 1.6`.
