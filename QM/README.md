# QM (Quantum Machines OPX1000) - atom loading and sorting

The NI framework in Chimera runs gates. The OPX1000 ("shuckle", 192.168.105.18) runs loading and sorting.

| Path | What |
|---|---|
| [`qm_hardware.json`](qm_hardware.json) | QM channel list: types, LF-FEM ports, RF centre frequencies, DC gains, OPX address |
| [`chimera_qm/`](chimera_qm/) | Bridge Chimera talks to: compiles QM scripts (all variations) into one QUA program, runs it, holds static values. See [PROTOCOL.md](chimera_qm/PROTOCOL.md) |
| [`tweezer_loading/`](tweezer_loading/) | Hand-written QuARC version of the tweezer-loading sequence from Quantum Machines. The bridge's tests compare against it |

Setup (once per PC, Python 3.14 is installed by uv and leaves the system Python alone):

```powershell
cd C:\Users\yb2\Chimera-Control\QM\chimera_qm
$env:PYTHONUTF8 = "1"
uv sync
uv run pytest -q
```

The QM wheels come from the `customer-jila-ak` clone next to Chimera-Control (`../../../customer-jila-ak/vendor`).
