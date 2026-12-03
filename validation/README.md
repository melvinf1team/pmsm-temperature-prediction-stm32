# Temperature Validation Interface

The `test/temperature_validation_gui.py` application compares the temperature
measured by the D6T with the temperature estimated by NanoEdge AI on the STM32
board in real time. It is intended for `firmware_validation`, not for the
firmware controlled by the data logging dashboard.

## Prepare the firmware

This interface talks to `firmware_validation` only: **flash it on the motor
board first** (the acquisition firmware stays silent without the dashboard).
The firmware reads the ambient temperature (`ds18b20_temp_c`) from the
DS18B20 on PG6. The rise model adds the predicted rise to `ds18b20_temp_c`,
the thermal model to its 26-minute EWMA; without a valid DS18B20 reading
these two models send no line.

Enable the model and select its target in
`firmware_validation/Inc/app_config.h`:

```c
#define APP_NEAI_MODEL_ENABLED  1U   /* required by this interface */
#define APP_NEAI_TARGET  2U          /* must match the library in AI_Model */
```

`APP_NEAI_TARGET` follows the preprocessing the library was trained on:

| Library trained on | `APP_NEAI_TARGET` | Prediction sent |
|---|---|---|
| `preprocess_logs_ewma.py` | `0U` | model output |
| `preprocess_logs_delta.py` | `1U` | `ds18b20_temp_c` + predicted rise |
| `preprocess_logs_thermal.py` (default, current library) | `2U` | 26-minute EWMA of `ds18b20_temp_c` + predicted rise |

The `.hex` flashed by `demo\1 - Flash the motor board.bat` already has
`APP_NEAI_MODEL_ENABLED = 1U` and `APP_NEAI_TARGET = 2U`. See
[docs/source/validation_ia.rst](../docs/source/validation_ia.rst) to
deploy another model.

Then run **Clean Project**, rebuild, and reflash the board with the
`firmware_validation Debug` launch configuration. Both firmware projects share
the board: launching `tets_motor_dewalt Debug` replaces the validation
firmware, and the acquisition firmware stays silent until the dashboard sends
`LOG_START`, so this interface then receives no data. A Debug session also
halts at `main`; resume it (F8) before connecting. The USART1 stream
starts automatically at boot at 115200 baud, 8N1. A load-aware frame contains
five numbers separated by semicolons:

```text
<d6t_temp_c>;<predicted_temp_c>;<load_setpoint_a>;<ds18b20_temp_c>;<ambient_ref_c>
```

Example:

```text
31.400000;30.872314;0.137000;21.250000;20.875000
```

The third field is the commanded TB-200S current, not a measured current and
not a model input. The last two are the DS18B20 ambient temperature and its
26-minute EWMA, the ambient reference of the thermal model; they are only
recorded. The three-field and two-field frames of older firmware
(`D6T;prediction;load`, `D6T;prediction`) are also accepted; the missing
columns are recorded as `NaN`.

In this firmware, B2 starts a motor profile with `Iq` limited to 28 A; the
software stop trips above 30 A of measured current. The first target, then
a new target every 2 to 5 seconds, are drawn directly and pseudorandomly
between 3000 and 4000 rpm. Startup and transition ramps are 500 electrical
Hz/s, or 15,000 rpm/s with two pole pairs. Use them only after electrical,
thermal, and mechanical qualification of the test bench.
Preventive DC bus protection is disabled (`M1_BUS_PROTECTION=false`):
monitor regenerative overvoltage during rapid deceleration and validate
absorption or braking capacity.

The TB-200S is always commanded to 0.05 A before the motor starts. The
validation firmware then provides four complete, predefined motor/load
profiles:

| GUI profile | Serial token | Speed | Brake command |
|---|---|---|---|
| `Stable` | `STABLE` | 4000 rpm | 0.20 A after `RUN` |
| `Variable load` | `VARIABLE_LOAD` | 4000 rpm | Pseudorandom 0.10–0.20 A every 2–5 s |
| `Variable speed` | `VARIABLE_SPEED` | Pseudorandom 3000–4000 rpm every 2–5 s | 0.20 A after `RUN` |
| `All variable` | `VARIABLE_ALL` | Pseudorandom 3000–4000 rpm every 2–5 s | Pseudorandom 0.10–0.20 A every 2–5 s |

The physical B2 button always starts `VARIABLE_ALL`. It is therefore useful
when the GUI is connected in `Collect only` mode: that mode opens the serial
stream and records it, but sends no motor command. The four serial profiles
use B2's 500 electrical Hz/s ramp and its 28 A/30 A current limits.

The validation control protocol is:

```text
PROFILE,STABLE
PROFILE,VARIABLE_LOAD
PROFILE,VARIABLE_SPEED
PROFILE,VARIABLE_ALL
STOP
```

An accepted profile returns `ACK,PROFILE,<TOKEN>` and an idempotent stop
returns `ACK,STOP`. Invalid commands return `ERR,<reason>`; a command damaged
on the serial link returns `ERR,RX_DAMAGED`. The GUI sends a command again
after such an error, or without answer within 0.9 s, up to three attempts
within 3 s. The GUI exposes the
same choices as visual cards labelled `Collect only`, `Stable profile`,
`Variable load`, `Variable speed`, and `All variable`. Merely connecting
does not send a command: select one of the four controlled profiles and use
**Start this profile**, or leave `Collect only` selected. **Stop motor**
sends `STOP` only for a profile launched by this GUI. In collection
mode, it stays disabled: stop a B2 run with B2 itself. Disconnecting or closing
sends no command in collection-only mode; if the GUI launched the active
profile, it attempts a safety `STOP` before releasing the port.

The dashboard separates serial, telemetry, and motor states in its header. It
shows five live KPI cards, including a read-only TB-200S load gauge, above
synchronized temperature, absolute-error, and load histories.

Wire PA5/DAC1_OUT2, the 1 kΩ resistor, 4.7 µF capacitor, and common ground as
shown in the root README before enabling the controller; never connect the
TB-200S `+10V` terminal to the STM32.

> The embedded NanoEdge AI model is the thermal Ridge model of 3 December
> 2026 (20 inputs, six logs). Its first validation session (3 December,
> 3 h 33 min) gives a mean error of 0.83 °C; record more varied logs before
> relying on it outside the conditions of the training logs.

## Start the application

Select the port manually in the interface:

```powershell
.\.venv\Scripts\python.exe .\validation\test\temperature_validation_gui.py
```

Connect automatically to a port:

```powershell
.\.venv\Scripts\python.exe .\validation\test\temperature_validation_gui.py --port COM5
```

Demo mode without a board:

```powershell
.\.venv\Scripts\python.exe .\validation\test\temperature_validation_gui.py --demo
```

Close the dashboard, Motor Pilot, and any serial terminal before connecting:
a COM port can belong to only one application at a time.

If the firmware stops the motor, its `#FAULT` line sets the motor indicator
to **Motor · fault stop** and the header status to red. The source of the stop
follows from `#FAULT_DIAG` (for example `FOC overrun: interrupt started late`)
and is saved with the raw lines in `validation_ia_..._fault_HHMMSS.txt` next to
the session CSV. Start a profile again to restart the motor.

On Windows, a transient `ClearCommError` is retried up to 100 times, with a
150 ms pause between attempts. The recovery window is therefore about
15 seconds, excluding the duration of serial operations. Any other error
or exhausted retries close the connection and report the diagnosis.

## Display and calculations

Both temperatures are shown to one decimal place. The chart retains the
latest 90 seconds and up to 1800 points. The interface considers a reading
stale if it has not been refreshed for more than 2 seconds.

For each sample:

```text
signed_error = prediction - D6T
absolute_error = abs(signed_error)
cumulative_MAE = sum(absolute_errors) / sample_count
```

MAE remains in degrees Celsius. Visual thresholds are:

| Absolute error | Label | Color |
|---|---|---|
| `< 0.5 °C` | EXCELLENT | Green |
| `0.5 °C to < 1.0 °C` | GOOD | Blue |
| `1.0 °C to 1.5 °C` | NEEDS ATTENTION | Orange |
| `> 1.5 °C` | HIGH ERROR | Red |

The prediction is shown and recorded as received from the board, without
any correction.

Non-ASCII, nonnumeric, nonfinite frames, and frames with other than two,
three, or five fields are ignored and counted as invalid. `ACK` and `ERR` control lines are
not counted as temperature samples.

## CSV recording

Each connection automatically creates a file in `validation/` named:

```text
validation_ia_YYYYMMDD_HHMMSS_microseconds.csv
```

Each row is flushed to disk immediately and contains:

```text
elapsed_s;d6t_temp_c;predicted_temp_c;signed_error_c;absolute_error_c;cumulative_mae_c;load_setpoint_a;ds18b20_temp_c;ambient_ref_c
```

Numbers are saved at their calculation precision, with six decimal places.
A field the frame does not carry is written as `NaN`.
The **Export CSV** button creates a copy elsewhere.
**Reset** clears the displayed data and resets MAE to zero
without interrupting automatic recording for the current connection.

## Session report

`plot_validation_ia.py` turns a session CSV into a one-page report in
`validation/outputs/<session>/`:

* `validation_ia_report.png` and `.pdf`: KPIs (MAE, RMSE, bias, max error,
  share below 1 °C, R², MAE with the motor running and stopped), measured vs
  predicted temperature, signed error, rolling and cumulative MAE, TB-200S
  command, parity plot, error distribution, error classes and MAE per 5 °C
  band;
* `metrics.json`: every number shown on the figure.

```powershell
# Latest session in validation/
.\.venv\Scripts\python.exe .\validation\plot_validation_ia.py
# Every session, or a given file
.\.venv\Scripts\python.exe .\validation\plot_validation_ia.py --all
.\.venv\Scripts\python.exe .\validation\plot_validation_ia.py .\validation\validation_ia_YYYYMMDD_HHMMSS_xxxxxx.csv
# Options: rolling window in seconds, output folder
.\.venv\Scripts\python.exe .\validation\plot_validation_ia.py --window 120 --out .\validation\outputs
```

Errors are recomputed from the two logged temperatures. The GUI timestamps
serial batches, so `elapsed_s` advances in steps; the report spreads the
samples evenly between the first and last timestamp. Grey bands mark the
periods with a brake command above 0.075 A (the 0.05 A idle command is not
counted as running), and the `*_fault_*.txt` reports saved next to the CSV
appear as red dashed lines.

Reports of the four versioned sessions:

| Session | Model | MAE | Bias | Max error | Note |
|---|---|---|---|---|---|
| `validation_ia_20261103_112801_443391` | absolute Ridge (2 Nov) | 1.33 °C | −1.27 °C | 3.8 °C | Stopped by `D6T_UNAVAILABLE` |
| `validation_ia_20261103_144833_216804` | absolute Ridge (2 Nov) | 1.22 °C | −0.44 °C | 4.0 °C | |
| `validation_ia_20261105_110359_558190` | absolute LSTMR (5 Nov) | 3.47 °C | +3.46 °C | 6.0 °C | Absolute model drifts with the room temperature |
| `validation_ia_20261203_105436_285635` | thermal Ridge (3 Dec) | 0.83 °C | +0.53 °C | 3.9 °C | 3 h 33 min, 19.6–59.5 °C |

## Verification

The unit tests need neither a board nor a graphical window:

```powershell
.\.venv\Scripts\python.exe .\tests\unit\test_temperature_validation_gui.py
```

They cover profile-command validation, control acknowledgments and retries,
two-, three- and five-field telemetry parsing, `ClearCommError` recovery,
immediate flushing of a CSV sample, and the display and report of a firmware
motor stop.
`tests/unit/test_fault_diagnostics.py` checks the shared fault decoding.
They do not validate the visual rendering, the physical COM port, or the
model's statistical performance.

Run the hardware protocol check from the repository root, with the board
running `firmware_validation` built with `APP_NEAI_MODEL_ENABLED = 1U` and
the interface closed:

```powershell
.\.venv\Scripts\python.exe .\tests\bench\check_nanoedge_serial.py --port COM5 --mode model
```

It reads 20 lines of five fields (three with an older firmware) and checks
the load setpoint. The `--mode emulator`, `emulator-delta` and
`emulator-thermal` checks need `APP_NEAI_MODEL_ENABLED = 0U` and
`APP_NEAI_TARGET` at `0U`, `1U` or `2U`: see the root README.
