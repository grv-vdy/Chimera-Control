# tweezerloading.mScript explained

All times are in ms.
The script does not define the hardware.
This document guesses the function of each channel from its name.
Check these guesses against your setup.

## How the commands work

| Command | Action |
|---|---|
| `t += x` | Moves the time pointer forward by x ms. All commands after it occur at the new time. |
| `on: ch` | Sets the digital channel `ch` to high (on). |
| `off: ch` | Sets the digital channel `ch` to low (off). |
| `dac: ch v` | Sets the analog channel `ch` to the value `v`. |
| `dacramp: ch a b d` | Ramps the analog channel `ch` from `a` to `b` in `d` ms. The ramp does not move the time pointer. |
| `%` or `%%` | Starts a comment. The sequencer ignores the line. |

## Channels

### Digital channels

| Channel | Probable function | Lines |
|---|---|---|
| `lattice` | Lattice beam switch | 2, 31, 44 |
| `nrlattice` | Second lattice beam switch (nr lattice) | 30, 43, 52, 55, 96 |
| `nrshutter` | Mechanical shutter for the nr lattice beam | 7, 97, 160 |
| `greenmot` | Green MOT beams | 3, 40, 70 |
| `blue3dmot` | Blue 3D MOT beams | 5, 41, 51 |
| `pushbeam` | Push beam from the 2D MOT to the 3D MOT | 4, 39, 50 |
| `blueimg` | Blue imaging beam AOM | 21, 107, 111, 118, 140, 144, 148, 155 |
| `blueswitch` | Blue beam switch | 8, 22, 108, 112, 119, 141, 145, 149, 156 |
| `blueimgshutter` | Mechanical shutter for the blue imaging beam | 9, 109, 123, 142, 153 |
| `imagepulse` | Marks the imaging light pulse | 113, 120, 146, 150 |
| `pixis_trg` | Trigger for the PIXIS camera | 105, 122, 138, 152 |
| `mako2` | Trigger for the Mako camera | 106, 121, 139, 151 |
| `scopetrigger` | Trigger for an oscilloscope | 73, 114 |
| `latmove1` | Trigger for lattice movement, device 1 | 74, 85 |
| `latmove2` | Trigger for lattice movement, device 2 | 75, 86 |

### Analog channels

| Channel | Probable function | Lines |
|---|---|---|
| `blue2dmot` | Blue 2D MOT power | 6 |
| `blue3dmot` | Blue 3D MOT power | 14 |
| `greenmot` | Green MOT power | 15 |
| `pushbeam` | Push beam power | 16 |
| `blueimg` | Blue imaging beam power | 17 |
| `blueswitchpower` | Power of the blue switch beam | 28 |
| `bias1` | Bias coil 1 current | 11 |
| `bias2` | Bias coil 2 current | 12 |
| `biasz` | Vertical (z) bias coil current | 13 |
| `galvo1` | Galvo mirror 1 position | 18, 157 |
| `galvo2` | Galvo mirror 2 position | 19, 158 |
| `aod517` | Tweezer AOD RF amplitude | 20, 48, 88, 103, 125, 132, 136 |
| `nrlattice` | nr lattice depth | 29, 34, 92 |
| `rsb1` | Unknown (the name suggests a red sideband beam) | 23 |

Some names are both a digital channel and an analog channel.
The analog channel sets the power. The digital channel turns the beam on or off.

### Variables

| Variable | Use |
|---|---|
| `blue2dmotpower`, `blue3dmotpower`, `greenmotpower`, `bluepushpower`, `blueimgpower` | Beam powers |
| `bias1`, `bias2`, `biasz`, `biasx`, `biasy`, `biaszoff` | Bias field values |
| `galvo1pos`, `galvo2pos` | Galvo mirror positions |
| `nrlatdepth` | nr lattice depth |
| `coreshellloadtime` | MOT load time |
| `cooltime` | Cooling time without the nr lattice |
| `overlaptime` | Time with the nr lattice and the green MOT together |
| `blueshellback` | Split point inside the 44 ms lattice move |
| `tweezerramptime` | Time for the lattice to tweezer transfer ramp |
| `time` | Hold time in the tweezer |
| `blueimgtime` | Imaging pulse length |

### Short names for the time columns

| Symbol | Variable |
|---|---|
| L | `coreshellloadtime` |
| C | `cooltime` |
| O | `overlaptime` |
| B | `blueshellback` |
| R | `tweezerramptime` |
| H | `time` |
| I | `blueimgtime` |
| K | L + C + O + R |

## Line by line

### 1. Initial settings (t = 0 to 101)

| Line | Code | Time | Action |
|---|---|---|---|
| 1 | `t += 1` | 0 → 1 | Moves time forward 1 ms. |
| 2 | `off: lattice` | 1 | Turns off the lattice beam. |
| 3 | `off: greenmot` | 1 | Turns off the green MOT. |
| 4 | `off: pushbeam` | 1 | Turns off the push beam. |
| 5 | `off: blue3dmot` | 1 | Turns off the blue 3D MOT. |
| 6 | `dac: blue2dmot blue2dmotpower` | 1 | Sets the blue 2D MOT power. |
| 7 | `on: nrshutter` | 1 | Opens the nr lattice shutter. |
| 8 | `off: blueswitch` | 1 | Turns off the blue switch. Line 22 overrides this at the same time. |
| 9 | `off: blueimgshutter` | 1 | Closes the blue imaging shutter. |
| 11 | `dac: bias1 (bias1+biasx+biasy)` | 1 | Sets bias coil 1 to bias1 + biasx + biasy. |
| 12 | `dac: bias2 (bias2-biasx+biasy)` | 1 | Sets bias coil 2 to bias2 − biasx + biasy. |
| 13 | `dac: biasz (biasz+biaszoff)` | 1 | Sets the z bias coil to biasz + biaszoff. |
| 14 | `dac: blue3dmot blue3dmotpower` | 1 | Sets the blue 3D MOT power. The beam stays off. |
| 15 | `dac: greenmot greenmotpower` | 1 | Sets the green MOT power. The beam stays off. |
| 16 | `dac: pushbeam bluepushpower` | 1 | Sets the push beam power. The beam stays off. |
| 17 | `dac: blueimg blueimgpower` | 1 | Sets the blue imaging power. |
| 18 | `dacramp: galvo1 0 galvo1pos 10` | 1 to 11 | Moves galvo 1 from 0 to galvo1pos in 10 ms. |
| 19 | `dacramp: galvo2 0 galvo2pos 10` | 1 to 11 | Moves galvo 2 from 0 to galvo2pos in 10 ms. |
| 20 | `dac: aod517 0.6` | 1 | Sets the tweezer AOD amplitude to 0.6. The tweezer is on. |
| 21 | `on: blueimg` | 1 | Turns on the blue imaging AOM. The shutter is closed, so no light reaches the atoms. |
| 22 | `on: blueswitch` | 1 | Turns on the blue switch. |
| 23 | `dac: rsb1 0` | 1 | Sets rsb1 to 0. |
| 28 | `dac: blueswitchpower 1.0` | 1 | Sets the blue switch power to 1.0. |
| 29 | `dac: nrlattice 0` | 1 | Sets the nr lattice depth to 0. Line 34 overrides this at the same time. |
| 30 | `off: nrlattice` | 1 | Turns off the nr lattice. |
| 31 | `off: lattice` | 1 | Turns off the lattice. Line 2 already did this. |
| 34 | `dac: nrlattice nrlatdepth` | 1 | Sets the nr lattice depth to nrlatdepth. |
| 37 | `t += 100` | 1 → 101 | Waits 100 ms. The galvos and the bias coils settle. |
| 38 | `%` | | Comment. |

Lines 10, 24 to 27, 32, 33, 35 and 36 are blank.

The bias lines mix biasx and biasy into coil 1 and coil 2 with different signs.
This shows that coils 1 and 2 are probably at 45° to the x and y axes.

### 2. MOT load (t = 101 to 102 + L)

| Line | Code | Time | Action |
|---|---|---|---|
| 39 | `on: pushbeam` | 101 | Turns on the push beam. Atoms move from the 2D MOT to the 3D MOT. |
| 40 | `on: greenmot` | 101 | Turns on the green MOT. |
| 41 | `on: blue3dmot` | 101 | Turns on the blue 3D MOT. Together with the green MOT, this makes the core-shell MOT. |
| 43 | `on: nrlattice` | 101 | Turns on the nr lattice. |
| 44 | `on: lattice` | 101 | Turns on the lattice. No later line turns it off. |
| 46 | `t += coreshellloadtime` | 101 → 101 + L | Loads the MOT for L ms. |
| 48 | `dac: aod517 0` | 101 + L | Turns off the tweezer. |
| 49 | `t += 1` | → 102 + L | Waits 1 ms. |
| 50 | `off: pushbeam` | 102 + L | Turns off the push beam. Loading stops. |
| 51 | `off: blue3dmot` | 102 + L | Turns off the blue 3D MOT. Only the green MOT holds the atoms. |
| 52 | `off: nrlattice` | 102 + L | Turns off the nr lattice. |

### 3. Cooling and lattice overlap

| Line | Code | Time | Action |
|---|---|---|---|
| 54 | `t += cooltime` | → 102 + L + C | The green MOT cools the atoms for C ms without the nr lattice. |
| 55 | `on: nrlattice` | 102 + L + C | Turns on the nr lattice again. |
| 58 | `t += overlaptime` | → 102 + L + C + O | The green MOT and the nr lattice operate together for O ms. The lattice catches the atoms. |

### 4. MOT release and lattice move

| Line | Code | Time | Action |
|---|---|---|---|
| 63 | `%----------release mot` | | Comment. |
| 66 to 68 | `%dacramp ...`, `%t += 2.5`, `%off: greenmot` | | Comments. These lines do nothing. |
| 70 | `off: greenmot` | 102 + L + C + O | Turns off the green MOT. Only the lattice holds the atoms. |
| 72 | `t += 0.001` | → 102.001 + L + C + O | Waits 1 µs. |
| 73 | `on: scopetrigger` | 102.001 + L + C + O | Starts the oscilloscope. |
| 74 | `on: latmove1` | 102.001 + L + C + O | Starts lattice movement device 1. |
| 75 | `on: latmove2` | 102.001 + L + C + O | Starts lattice movement device 2. |
| 77 | `t += blueshellback` | → + B | Waits B ms. |
| 78, 79 | `%on: blue3dmot`, `%on: greenmot` | | Comments. These lines do nothing. |
| 81 | `t += (44-blueshellback)` | → 146.001 + L + C + O | Waits the rest of the 44 ms. |
| 85 | `off: latmove1` | 146.001 + L + C + O | Ends lattice movement trigger 1. |
| 86 | `off: latmove2` | 146.001 + L + C + O | Ends lattice movement trigger 2. |

Lines 78 and 79 are comments.
Thus the split at blueshellback has no effect now.
The lattice move always takes 44 ms.
If blueshellback is more than 44, line 81 gives a negative time step.

### 5. Transfer from the lattice to the tweezer

| Line | Code | Time | Action |
|---|---|---|---|
| 88 | `dacramp: aod517 0 0.6 tweezerramptime` | 146.001 + L + C + O | Ramps the tweezer up from 0 to 0.6 in R ms. |
| 90, 91 | `%`, `%%` | | Comments. |
| 92 | `dacramp: nrlattice nrlatdepth 0 tweezerramptime` | 146.001 + L + C + O | Ramps the nr lattice down from nrlatdepth to 0 in R ms. This occurs at the same time as line 88. |
| 93 | `t += tweezerramptime` | → 146.001 + K | Waits until both ramps are complete. |
| 94 | `t += 4` | → 150.001 + K | Waits 4 ms more. |
| 95 | `%%` | | Comment. |
| 96 | `off: nrlattice` | 150.001 + K | Turns off the nr lattice. |
| 97 | `off: nrshutter` | 150.001 + K | Closes the nr lattice shutter. |
| 99 | `t += (time)` | → 150.001 + K + H | Holds the atoms in the tweezer for H ms. |
| 100, 102 | `%` | | Comments. |

### 6. First image

| Line | Code | Time | Action |
|---|---|---|---|
| 103 | `dac: aod517 0` | 150.001 + K + H | Turns off the tweezer. The atoms are released. |
| 104 | `t += 0.060` | → 150.061 + K + H | Waits 60 µs. |
| 105 | `on: pixis_trg` | 150.061 + K + H | Starts the PIXIS camera exposure. |
| 106 | `on: mako2` | 150.061 + K + H | Starts the Mako camera exposure. |
| 107 | `off: blueimg` | 150.061 + K + H | Turns off the blue imaging AOM. |
| 108 | `off: blueswitch` | 150.061 + K + H | Turns off the blue switch. |
| 109 | `on: blueimgshutter` | 150.061 + K + H | Opens the blue imaging shutter. |
| 110 | `t += 4` | → 154.061 + K + H | Waits 4 ms for the shutter to open. |
| 111 | `on: blueimg` | 154.061 + K + H | Turns on the blue imaging AOM. The light pulse starts. |
| 112 | `on: blueswitch` | 154.061 + K + H | Turns on the blue switch. |
| 113 | `on: imagepulse` | 154.061 + K + H | Sets the imaging pulse marker. |
| 114 | `off: scopetrigger` | 154.061 + K + H | Ends the oscilloscope trigger. |
| 116 | `t += blueimgtime` | → 154.061 + K + H + I | The light pulse lasts I ms. |
| 118 | `off: blueimg` | 154.061 + K + H + I | Turns off the blue imaging AOM. The light pulse stops. |
| 119 | `off: blueswitch` | 154.061 + K + H + I | Turns off the blue switch. |
| 120 | `off: imagepulse` | 154.061 + K + H + I | Ends the imaging pulse marker. |
| 121 | `off: mako2` | 154.061 + K + H + I | Ends the Mako camera trigger. |
| 122 | `off: pixis_trg` | 154.061 + K + H + I | Ends the PIXIS camera trigger. |
| 123 | `off: blueimgshutter` | 154.061 + K + H + I | Closes the blue imaging shutter. |
| 124 | `t += 4` | → 158.061 + K + H + I | Waits 4 ms. |
| 125 | `dac: aod517 0` | 158.061 + K + H + I | Sets the tweezer to 0. Line 103 already did this. |
| 128 | `t += 100` | → 258.061 + K + H + I | Waits 100 ms. The camera reads out. |
| 131 | `%` | | Comment. |

### 7. Second image (probably a background image)

| Line | Code | Time | Action |
|---|---|---|---|
| 132 | `dacramp: aod517 0 0.6 5` | 258.061 + K + H + I | Ramps the tweezer up from 0 to 0.6 in 5 ms. |
| 133 | `t += 4` | → 262.061 + K + H + I | Waits 4 ms. |
| 134 | `t += (time)` | → 262.061 + K + 2H + I | Waits H ms. |
| 136 | `dac: aod517 0` | 262.061 + K + 2H + I | Turns off the tweezer. |
| 137 | `t += 0.060` | → 262.121 + K + 2H + I | Waits 60 µs. |
| 138 | `on: pixis_trg` | 262.121 + K + 2H + I | Starts the PIXIS camera exposure. |
| 139 | `on: mako2` | 262.121 + K + 2H + I | Starts the Mako camera exposure. |
| 140 | `off: blueimg` | 262.121 + K + 2H + I | Turns off the blue imaging AOM. |
| 141 | `off: blueswitch` | 262.121 + K + 2H + I | Turns off the blue switch. |
| 142 | `on: blueimgshutter` | 262.121 + K + 2H + I | Opens the blue imaging shutter. |
| 143 | `t += 4` | → 266.121 + K + 2H + I | Waits 4 ms for the shutter to open. |
| 144 | `on: blueimg` | 266.121 + K + 2H + I | Turns on the blue imaging AOM. The light pulse starts. |
| 145 | `on: blueswitch` | 266.121 + K + 2H + I | Turns on the blue switch. |
| 146 | `on: imagepulse` | 266.121 + K + 2H + I | Sets the imaging pulse marker. |
| 147 | `t += blueimgtime` | → 266.121 + K + 2H + 2I | The light pulse lasts I ms. |
| 148 | `off: blueimg` | 266.121 + K + 2H + 2I | Turns off the blue imaging AOM. |
| 149 | `off: blueswitch` | 266.121 + K + 2H + 2I | Turns off the blue switch. |
| 150 | `off: imagepulse` | 266.121 + K + 2H + 2I | Ends the imaging pulse marker. |
| 151 | `off: mako2` | 266.121 + K + 2H + 2I | Ends the Mako camera trigger. |
| 152 | `off: pixis_trg` | 266.121 + K + 2H + 2I | Ends the PIXIS camera trigger. |
| 153 | `off: blueimgshutter` | 266.121 + K + 2H + 2I | Closes the blue imaging shutter. |

The atoms are gone before this image.
Thus the second image probably shows only the background light.

### 8. Reset (end of the sequence)

| Line | Code | Time | Action |
|---|---|---|---|
| 154 | `t += 4` | → 270.121 + K + 2H + 2I | Waits 4 ms. |
| 155 | `on: blueimg` | 270.121 + K + 2H + 2I | Turns on the blue imaging AOM. The shutter is closed, so the AOM stays warm without light on the atoms. |
| 156 | `on: blueswitch` | 270.121 + K + 2H + 2I | Turns on the blue switch. |
| 157 | `dacramp: galvo1 galvo1pos 0 10` | 270.121 + K + 2H + 2I | Moves galvo 1 back to 0 in 10 ms. |
| 158 | `dacramp: galvo2 galvo2pos 0 10` | 270.121 + K + 2H + 2I | Moves galvo 2 back to 0 in 10 ms. |
| 159 | `t += 33` | → 303.121 + K + 2H + 2I | Waits 33 ms. |
| 160 | `on: nrshutter` | 303.121 + K + 2H + 2I | Opens the nr lattice shutter for the next run. |
| 161 | `t += 5` | → 308.121 + K + 2H + 2I | Waits 5 ms. The sequence ends. |

Total sequence length is 308.121 + L + C + O + R + 2H + 2I ms.

## Points to check

1. Line 8 and line 22 set `blueswitch` at the same time. Line 22 wins.
2. Line 29 and line 34 set `nrlattice` at the same time. Line 34 wins.
3. Line 2 and line 31 both turn off `lattice`. Line 31 does nothing new.
4. Line 103 and line 125 both set `aod517` to 0. Line 125 does nothing new.
5. No line turns off `lattice` after line 44.
6. In line 132, the ramp takes 5 ms. Line 136 sets the tweezer to 0 after 4 + H ms. If H is less than 1 ms, the ramp does not complete.
7. Lines 78 and 79 are comments. Thus `blueshellback` has no effect now.
8. The digital channel `blue2dmot` does not occur in this script. Only its power is set. Another script or a default state probably turns it on.
