# NanoEdge AI Validation Firmware

This standalone STM32CubeIDE project reuses motor and sensor acquisition,
computes the same EWMA preprocessing as the scripts of `pretraitement/` at
10 Hz, then outputs either the model inputs or the NanoEdge AI temperature
prediction.

Two settings of `Inc/app_config.h` are chosen at compile time:

```c
#define APP_NEAI_MODEL_ENABLED  1U   /* 1: run the model, 0: Serial Emulator */
#define APP_NEAI_TARGET         2U   /* 0 absolute (55), 1 delta (50), 2 thermal (20) */
```

- `APP_NEAI_MODEL_ENABLED = 1U`: run the embedded model and output
  `D6T temperature;prediction;TB-200S load setpoint;DS18B20 temperature;ambient reference`;
- `APP_NEAI_MODEL_ENABLED = 0U`: skip the model and output its inputs (55,
  50, or 20 features) for the Serial Emulator.
- `APP_NEAI_TARGET` must match the preprocessing the library in `AI_Model`
  was trained on: `0U` for `preprocess_logs_ewma.py`, `1U` for
  `preprocess_logs_delta.py`, `2U` for `preprocess_logs_thermal.py` (current
  library). A
  mismatch stops the build (`_Static_assert` in `app_ai_model.c`).

The stream starts automatically at boot. It contains no header, `DATA`
prefix during normal acquisition. Fault events use `#FAULT,<reason>` lines;
serial commands still return ACK/ERR lines. USART1 uses 115200 baud, 8N1,
with its 8-byte FIFO enabled; a command line damaged on the link is answered
`ERR,RX_DAMAGED`.

## Organization

Validation-specific components are mainly in:

| Path | Purpose |
|---|---|
| `STM32CubeIDE/Application/User/preprocess_ewma.c` | Computation of the 60-value vector (55 features, then `i_s2` and its EWMAs) |
| `STM32CubeIDE/Application/User/app_ai_model.c` | Input selection by target, NanoEdge AI checks and calls |
| `STM32CubeIDE/Application/User/app_datalog.c` | Acquisition, timing, USART1 output and command reception |
| `STM32CubeIDE/Application/User/app_motor_control.c` | Motor state machine and TB-200S DAC/load scheduler |
| `STM32CubeIDE/Application/User/app_fault_diag.c` | TIM8 break sources and phase-current trace after a stop |
| `STM32CubeIDE/Application/User/app_foc_timing.c` | FOC duration/delay and DS18B20 windows between FOC runs |
| `STM32CubeIDE/Application/User/d6t_ir.c` | D6T software I2C, retry after a failed frame |
| `Inc/app_config.h` | Model/Emulator mode and model target selection |
| `Inc/preprocess_ewma.h` | Preprocessing period, signal order and dimensions |
| `AI_Model/feature_order.txt` | Order of the 55-feature contract |
| `AI_Model/feature_order_delta.txt`, `feature_order_thermal.txt` | Inputs of a delta (50) or thermal (20) model |
| `AI_Model/` | Model library, header, metadata, and artifacts |

Off-target checks are in `../tests/consistency`; the serial contract test and
the D6T pixel calibration tool are in `../tests/bench` (see `../tests/README.md`).

`Drivers`, `MCSDK_v6.4.2-Full`, `Src`, and parts of `Inc` come from STM32
tools. Review any CubeMX/Workbench regeneration before integrating it.

## Motor limits and B2 profile

Custom starts first hold min(2000 rpm, requested speed) with 0.05 A brake
for two stable seconds, ramp speed at up to 500 rpm/s, wait one stable second
at the final speed, then ramp fixed brake load at 0.04 A/s to its requested
value. A lower configured acceleration is respected after the first leg;
the first leg uses the B2 acceleration. The 4500 rpm / 0.25 A sequence takes
roughly 13–15 seconds if the motor tracks promptly. Speed loss pauses the
ramps; five continuous seconds outside tolerance aborts the sequence.
STOP/faults restore 0.05 A and cancel the sequence. `APP_CUSTOM_*` settings
are in `Inc/app_motor_control.h`. B2/PROFILE presets retain their behavior.

All protection stops report `#FAULT,<reason>,...` with the speed, shutdown
threshold, Id/Iq, brake command, and current/occurred MCSDK fault masks
captured before STOP. Reports retry on a full UART queue and are emitted
once per fault. Unexpected MCSDK stops are also reported. Each `#FAULT` is
followed by `#FAULT_DIAG` and, after a TIM8 break, `#FAULT_TRACE`
(`app_fault_diag.c`, FOC timing from `app_foc_timing.c`), exactly as in the
acquisition firmware. The validation interface and the acquisition dashboard
decode these events, show the source of the stop and save a report.
The root README documents the fields and the strict 5000 rpm shutdown cap.

Both projects currently request Id = 0 A, disabling heating injection.
A positive target would ramp at 0.25 A/s after one second
of stable RUN speed, after the Custom speed/brake sequence has completed.
Configure `APP_ID_TARGET_A` and `APP_ID_RAMP_A_PER_S`
in `Inc/app_motor_control.h`; zero disables heating. Stops, faults and new
runtime configurations reset Id. Current ceilings still apply.

The motor stops if the selected D6T pixel exceeds 70 C or its last valid
reading is unavailable/older than 3000 ms. The D6T is read every 250 ms and a
failed frame is retried after 50 ms, so only about 3 s without any valid
frame stops the motor. Startup is blocked in those cases.
After a thermal/sensor fault, restart requires a fresh reading at or below
65 C and a new command/button press. Faults report `#FAULT,D6T_OVERTEMP`
or `#FAULT,D6T_UNAVAILABLE`; a blocked profile returns
`ERR,THERMAL_PROTECTION`. The protection also runs in Serial Emulator mode
and does not use the AI prediction. The independent power-board NTC cutoff
is 120 C with 10 C hysteresis. See the root README for the complete behavior.

Limits shared by the dashboard and both firmware projects are 4500 rpm,
28 A for `Iq`, and 30 A for total current. The current sensor has a calculated
full scale of about 110 A; this ensures numeric representation, not the test
bench's thermal capacity. Startup polarization is capped at 14 A; its
software threshold and the DC profiler cannot exceed 30 A.

The first press of B2 immediately draws a pseudorandom first target between
3000 and 4000 rpm. A new target, necessarily different from the previous
one, is then drawn directly from this entire range every 2 to 5 seconds.
Startup and transitions use a 500 electrical Hz/s MCSDK ramp, or
15,000 rpm/s with two pole pairs. The PI `Iq` output is capped at 28 A;
the `Id/Iq` command magnitude and application shutdown threshold on measured
magnitude are capped at 30 A. A second press stops and disables the profile.

B2 always selects the fully variable profile. It forces the TB-200S command
to 0.05 A before starting the motor, then varies both speed and brake load;
it overrides an earlier serial load or profile selection. The same profile, and
three controlled alternatives, are available over USART1:

| Command | Speed | Brake command |
|---|---|---|
| `PROFILE,STABLE` | 4000 rpm | Fixed 0.20 A |
| `PROFILE,VARIABLE_LOAD` | 4000 rpm | Pseudorandom 0.10--0.20 A every 2--5 s |
| `PROFILE,VARIABLE_SPEED` | Pseudorandom 3000--4000 rpm every 2--5 s | Fixed 0.20 A |
| `PROFILE,VARIABLE_ALL` | Pseudorandom 3000--4000 rpm every 2--5 s | Pseudorandom 0.10--0.20 A every 2--5 s |

All four commands first arm the DAC at 0.05 A and then start the motor. For
the fixed-load profiles, 0.20 A is applied only after MCSDK reports `RUN`.
They use the same 500 electrical Hz/s ramp and 28 A/30 A profile limits as B2.
An accepted request returns `ACK,PROFILE,<TOKEN>`. `STOP` is idempotent,
stops the motor, restores 0.05 A, and returns `ACK,STOP`. A missing or unknown
profile token returns `ERR,BAD_PROFILE`; a DAC initialization failure returns
`ERR,LOAD_DAC_FAILED`; an internal profile rejection returns
`ERR,PROFILE_REJECTED`; other unknown commands return `ERR,UNKNOWN_COMMAND`.
If a different profile is already active, the firmware requests its stop,
waits asynchronously for MCSDK to return to `IDLE`, and then starts the
requested profile. The acknowledgment confirms acceptance, not that `RUN` has
been reached.

The firmware also accepts `LOAD,<amps>` (0.05--0.25 A) and `LOAD,VARIABLE`,
answered by `ACK,LOAD`. The validation GUI does not use them; a
`PROFILE,<TOKEN>` command or B2 replaces the load mode they set.

Both firmware projects drive `PA5 / DAC1_OUT2` on Morpho `CN7-32`. Connect it
through 1 kΩ to TB-200S `ADJ`, connect board and controller grounds, and fit
4.7 µF from ADJ to GND (`+` on ADJ for a polarized capacitor). Use the
controller's 0--10 V external-input mode, never connect its `+10V` terminal
to the STM32, and see `docs/source/cablage.rst` for the DAC pin table and
the TB-200S calibration. With the bench calibration, 0.05--0.25 A maps to
0.3892--1.1683 V on PA5; no 0--10 V amplifier is used.

A nonfinite (`NaN` or infinite) MCSDK current or speed reading immediately
stops the motor, disables B2, and puts motor control into a fault state.

> These high limits require electrical, thermal, and mechanical qualification
> on the actual test bench before use. Preventive DC bus protection is disabled
> (`M1_BUS_PROTECTION=false`): monitor bus voltage during rapid deceleration
> and validate energy absorption or braking.

## Embedded model

`AI_Model/metadata.json` and `NanoEdgeAI.h` describe this export:

| Property | Value |
|---|---|
| Algorithm | Ridge regression (alpha 0.0022) |
| NanoEdge AI Studio | 5.2.0 |
| Library ID | `6b112f5e0aba10f68ba805f0` |
| Target | B-G473E-ZEST1S (STM32G4, Cortex-M4, hard-float) |
| Input | 1 sample with 20 axes (`APP_NEAI_TARGET_THERMAL`) |
| Preprocessing | z-score normalization, quadratic expansion |
| Training data | six logs of `logs_processed_thermal` (60 569 rows, 16.8 h) |
| NanoEdge score | `0.9791` |
| Main metadata KPI | `0.9972` |
| Estimated RAM | 184 bytes |
| Estimated Flash | 332 bytes |
| Export build date | December 3, 2026 |

These figures come from the NanoEdge export; they are not an independent
measurement on separate validation data. The 3 December 2026 validation
session (3 h 33 min) shows a mean error of 0.83 °C: see
`docs/source/validation_ia.rst` and `validation/outputs/`.

The model directory contains:

```text
AI_Model/
|-- libneai.a
|-- NanoEdgeAI.h
|-- metadata.json
|-- feature_order.txt
|-- feature_order_delta.txt
|-- feature_order_thermal.txt
`-- artifacts/
    |-- ridge_model_params.json
    |-- ridge_preprocessing_config.json
    `-- ridge_preprocessing_params.json
```

## Model-enabled mode

With `APP_NEAI_MODEL_ENABLED == 1U`, `app_ai_model.c` checks library identity
and dimensions, initializes extrapolation, copies the inputs of the selected
target out of the preprocessing vector (`AppAiModel_SelectInputs`), then calls
`neai_extrapolation()`. The delta and thermal targets add their predicted rise
to `ds18b20_temp_c` or to its 26-minute EWMA (`ambient_ref_c`), and send no
line without a valid DS18B20 reading.

Each valid UART line contains the two temperatures in degrees Celsius, the
instantaneous commanded TB-200S current in amperes, the DS18B20 temperature
and the ambient reference (EWMA of the DS18B20, span 31800), the last two for
analysis only:

```text
<d6t_temp_c>;<predicted_temp_c>;<load_setpoint_a>;<ds18b20_temp_c>;<ambient_ref_c>
```

Example:

```text
31.400000;30.872314;0.125000;23.125000;22.981340
```

No line is emitted until the D6T provides a valid reading, or if NanoEdge
initialization or inference fails. B2 speed changes add no text to the data
stream.

The companion `validation/test/temperature_validation_gui.py` separates the
serial connection from motor control. Connecting never sends a motor command.
Its visual `Collect only` card records the stream without controlling the
motor, allowing B2 to start `VARIABLE_ALL` physically. The four controlled
cards map to the four `PROFILE,<TOKEN>` commands and are started explicitly
with **Start this profile**; **Stop motor** sends `STOP` only after the
GUI has launched a profile. A pure collection session neither stops a B2 run
nor sends a command when closing. When it owns the active profile, the GUI
attempts a safety `STOP` before disconnecting or closing.

The dashboard presents separate serial, data, and motor indicators, five KPI
cards, a read-only TB-200S load gauge, and synchronized temperature, error, and
load plots. It records `load_setpoint_a`, `ds18b20_temp_c` and
`ambient_ref_c` in its validation CSV, and `validation/plot_validation_ia.py`
turns that CSV into a report. The full-screen workshop demo of `demo/` uses
the same stream; `demo/tools/build_firmware.ps1` rebuilds its ready-to-flash
`.hex` from this project.

Check the contract with a connected board:

```powershell
.\.venv\Scripts\python.exe .\tests\bench\check_nanoedge_serial.py --port COM5 --mode model
```

The corresponding graphical interface is described in
`../validation/README.md`.

## Serial Emulator mode

Set:

```c
#define APP_NEAI_MODEL_ENABLED  0U
```

Then perform a clean build, rebuild, and reflash. The library is not called,
and every line contains exactly the inputs of the selected target (55, 50, or
20 finite numbers separated by `;`), with no D6T target, timestamp, header,
or prefix.

```text
27.180000;27.180000;...;31385.884088
```

In NanoEdge AI Studio, open **Validation > Serial Emulator**, select the COM
port and 115200 baud. No `START` command is needed.

```powershell
.\.venv\Scripts\python.exe .\tests\bench\check_nanoedge_serial.py --port COM5 --mode emulator
.\.venv\Scripts\python.exe .\tests\bench\check_nanoedge_serial.py --port COM5 --mode emulator-delta
.\.venv\Scripts\python.exe .\tests\bench\check_nanoedge_serial.py --port COM5 --mode emulator-thermal
```

Use the mode that matches `APP_NEAI_TARGET` (`0U`, `1U`, `2U`).

## Preprocessing vector

The period is fixed at 100 ms. Spans adjusted for 10 Hz are:

```text
6600, 16800, 31800, 47400
```

The twelve signals are ordered as follows:

1. `ds18b20_temp_c`
2. `motor_ud_v`
3. `motor_uq_v`
4. `motor_speed_mech_rpm`
5. `motor_id_a`
6. `motor_iq_a`
7. `u_s = sqrt(ud^2 + uq^2)`
8. `i_s = sqrt(id^2 + iq^2)`
9. `S_el = 1.5 * u_s * i_s`
10. `speed_current = motor_speed_mech_rpm * i_s`
11. `speed_power = motor_speed_mech_rpm * S_el`
12. `i_s2 = i_s * i_s` (copper-loss proxy, thermal model only)

For each signal, the vector contains the instantaneous value and its four
EWMAs, or `12 x 5 = 60` values; the first 55 are the 55-feature contract of
`preprocess_logs_ewma.py`. The delta model takes the 50 values after the
DS18B20 block, and the thermal model the four EWMAs of `motor_uq_v`,
`motor_speed_mech_rpm`, `i_s`, `S_el`, and `i_s2` (20 values, in the order of
`feature_order_thermal.txt`). The recurrence reproduces
`pandas.Series.ewm(span=..., adjust=False)`. Signals are computed in float32;
the EWMA states are kept in double precision, because with spans up to 47400
the float32 increment `alpha * (x - mean)` falls below the resolution of large
signals such as `speed_power`. Outputs are converted to float32. Nonfinite
feature values are replaced by zero in both implementations.

The 48 EWMA states are saved after each sample in two alternating snapshots
in SRAM section `.noinit`. A signature, version (3 since `i_s2`), sequence
number, and CRC32 allow restoration of the latest complete state after a
CPU/NRST reset while the board remains powered. Power loss or an invalid or
older snapshot resets the state without writing to Flash.

## Replacing the NanoEdge model

Export an extrapolation library from NanoEdge AI Studio, then replace these
items together in `AI_Model`:

1. `libneai.a`;
2. `NanoEdgeAI.h`;
3. `metadata.json`;
4. the contents of `artifacts/`.

Empty `artifacts/` first to avoid mixing parameters from two models. Keep
`feature_order.txt` and the order files of the other targets.

A replacement export must satisfy:

- an STM32G4 Cortex-M4 target compatible with the board;
- hard-float ABI and VFPv4-D16;
- `NEAI_INPUT_SIGNAL_LENGTH == 1`;
- `NEAI_INPUT_AXIS_NUMBER` equal to 55, 50, or 20, with `APP_NEAI_TARGET`
  set accordingly;
- `neai_extrapolation_init` and `neai_extrapolation` symbols without a
  multi-library suffix.

Assertions in `app_ai_model.c` fail the build if the dimensions do not match
`APP_NEAI_TARGET`. An export with suffixed symbols requires an explicit
change to this module. Rebuild the demo `.hex` afterwards
(`demo/tools/build_firmware.ps1`).

## Build

Import `firmware_validation/STM32CubeIDE` as an existing project in
STM32CubeIDE. Both Debug and Release configurations reference:

- the header in `../../AI_Model`;
- the library in `../../AI_Model`;
- `:libneai.a` on the linker line.

After changing the mode or model:

1. run **Project > Clean**;
2. rebuild the desired configuration;
3. confirm that `libneai.a` appears on the linker line in model mode;
4. program `STM32CubeIDE/Debug/firmware_validation.elf` or
   `STM32CubeIDE/Release/firmware_validation.elf`, according to the configuration;
5. check the corresponding UART contract.

## Automated checks

Check the export structure:

```powershell
.\.venv\Scripts\python.exe .\tests\consistency\validate_neai_export.py
```

It checks the library ID, the dimensions against `APP_NEAI_TARGET`, the ABI,
the symbols, the feature order of the selected target, and the Ridge
artifacts when the export is a Ridge.

Check limits in the dashboard, both firmware projects, and Workbench/CubeMX
files:

```powershell
.\.venv\Scripts\python.exe .\tests\consistency\validate_motor_limits.py
```

This check covers the global 4500 rpm and 30 A ceilings, 14 A polarization,
B2's 28 A `Iq`, 30 A total threshold, 3000–4000 rpm range, direct draws,
2 to 5 second delays, and 500 electrical Hz/s ramp. It also checks the
0.05--0.25 A TB-200S range, four validation profiles, 2--5 second schedules,
PA5/DAC1_OUT2 setup, profile command handlers, raw telemetry field, and analog
current range.

Compare the simulated embedded preprocessing with pandas:

```powershell
.\.venv\Scripts\python.exe .\tests\consistency\validate_preprocess_parity.py
```

The check passes on all logs of `datalogging/logs` (55 features, then the 20
thermal features and the ambient reference) against a `1e-6` scaled relative
error limit. It also checks that the signal enum of `preprocess_ewma.h` and
the thermal input table of `app_ai_model.c` follow the Python scripts.

The Debug configuration builds with STM32CubeIDE 2.1.1 with the model
enabled and in Serial Emulator mode for the three targets. The serial
check, TB-200S voltage/current calibration, and qualification at 4500 rpm/30 A
require a board on a secured test bench.
