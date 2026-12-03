On-Device NanoEdge AI Validation
================================

Dedicated project
-----------------

The `firmware_validation` directory contains a standalone STM32CubeIDE
project. It reuses motor and sensor acquisition, then computes at 10 Hz a
60-value preprocessing vector: the 55 features of `preprocess_logs_ewma.py`
followed by `i_s2` (:math:`i_s^2`) and its four EWMAs. The model takes the
inputs of its target from this vector (see `Model targets`_).

Select the mode in `firmware_validation/Inc/app_config.h`:

.. code-block:: c

   #define APP_NEAI_MODEL_ENABLED  1U   /* 1: run the model, 0: Serial Emulator */
   #define APP_NEAI_TARGET  2U          /* APP_NEAI_TARGET_THERMAL */

`APP_NEAI_TARGET` is not a free choice: it must match the preprocessing the
library in `AI_Model` was trained on, `0U` for `preprocess_logs_ewma.py`,
`1U` for `preprocess_logs_delta.py`, `2U` for
`preprocess_logs_thermal.py` (the current library, see `Model targets`_). `APP_NEAI_MODEL_ENABLED`
selects what the board streams: `1U` for the validation GUI, the demo and
`--mode model`, `0U` for the Serial Emulator and the `--mode emulator*`
checks. The demo `.hex` (`demo\1 - Flash the motor board.bat`) is built with
`APP_NEAI_MODEL_ENABLED = 1U` and `APP_NEAI_TARGET = 2U`.

Model-enabled mode
------------------

With `1U`, the firmware initializes `AI_Model/libneai.a` and calls
`neai_extrapolation` with the inputs of the selected target. Each USART1 line
contains:

.. code-block:: text

   <d6t_temp_c>;<predicted_temp_c>;<load_setpoint_a>;<ds18b20_temp_c>;<ambient_ref_c>

The third field is the instantaneous TB-200S command in amperes; it is not a
model input. The last two are the DS18B20 temperature and its EWMA used as
the ambient reference of the thermal model (span 31800, about 26 min). They
are recorded for the analysis of the sessions only.

The embedded model is a Ridge regression exported by NanoEdge AI Studio 5.2
on 3 December 2026, with ID `6b112f5e0aba10f68ba805f0`. It predicts the rise
of the D6T above the 26-minute DS18B20 EWMA (`APP_NEAI_TARGET_THERMAL`) from
one sample of 20 axes (z-score normalization, quadratic expansion, Ridge
alpha 0.0022), trained on the six logs of `logs_processed_thermal` (60 569
rows, 16.8 h), and targets Cortex-M4 hard-float on the B-G473E-ZEST1S.
`AI_Model/metadata.json` reports:

* NanoEdge score: `0.9791`;
* main KPI: `0.9972`;
* estimated RAM: 184 bytes;
* estimated Flash: 332 bytes.

These values describe the export's evaluation and resource estimate. They do
not replace independent validation on a held-out dataset: see
`Validation sessions`_.

Serial Emulator mode
--------------------

With `0U`, no NanoEdge function is called. Each line contains exactly the
model inputs of the selected target (55, 50, or 20 semicolon-separated
features), without the D6T target, header, timestamp, or text. This matches
the explanatory columns of the matching preprocessed CSV files and can be
read directly by the extrapolation Serial Emulator.

In both modes, streaming starts automatically at boot at 115200 baud, 8N1.
B2 starts a profile whose `Iq` output is limited to 28 A; the `Id/Iq`
command magnitude and the shutdown threshold on measured magnitude are
limited to 30 A. Its target is drawn directly between 3000 and 4000 rpm every
2 to 5 seconds, using a 500 electrical Hz/s ramp at startup and between
changes.

The validation firmware also accepts a small line-oriented motor-profile
protocol while it continues streaming:

.. code-block:: text

   PROFILE,STABLE
   PROFILE,VARIABLE_LOAD
   PROFILE,VARIABLE_SPEED
   PROFILE,VARIABLE_ALL
   STOP

An accepted profile responds with `ACK,PROFILE,<TOKEN>`. `STOP` is idempotent
and responds with `ACK,STOP`; invalid requests return `ERR,<reason>`, and a
command damaged on the serial link `ERR,RX_DAMAGED` (USART overrun, framing or
noise error, or full receive queue; the USART1 8-byte FIFO is enabled). The
GUI and the demo send a command again after such an error, or without answer
within 0.9 s, up to three attempts within 3 s.

.. list-table:: Validation profiles
   :header-rows: 1
   :widths: 22 28 25 25

   * - GUI choice
     - Token
     - Speed
     - TB-200S command
   * - `Stable`
     - `STABLE`
     - 4000 rpm
     - Fixed 0.20 A
   * - `Variable load`
     - `VARIABLE_LOAD`
     - 4000 rpm
     - Pseudorandom 0.10--0.20 A every 2--5 s
   * - `Variable speed`
     - `VARIABLE_SPEED`
     - Pseudorandom 3000--4000 rpm every 2--5 s
     - Fixed 0.20 A
   * - `All variable`
     - `VARIABLE_ALL`
     - Pseudorandom 3000--4000 rpm every 2--5 s
     - Pseudorandom 0.10--0.20 A every 2--5 s

Every profile forces the brake command to 0.05 A before motor launch. Fixed
load changes to 0.20 A only after MCSDK reports `RUN`; variable load makes
its first new draw after a 2--5 second delay. B2 always starts
`VARIABLE_ALL`, overriding a previously selected serial profile. B2 and all
four serial profiles use the same 500 electrical Hz/s ramp and 28 A/30 A
current limits.

Validation sequence
-------------------

1. Check the model files and contract without hardware.
2. Compare the simulated embedded calculations with the pandas reference.
3. Build in Serial Emulator mode and inspect all model inputs on the board.
4. Build in model mode and inspect both temperatures plus the load command.
5. Record an independent session with the graphical interface, then build
   its report with `plot_validation_ia.py`.

Commands without hardware:

.. code-block:: powershell

   .\.venv\Scripts\python.exe .\tests\consistency\validate_neai_export.py
   .\.venv\Scripts\python.exe .\tests\consistency\validate_motor_limits.py
   .\.venv\Scripts\python.exe .\tests\consistency\validate_preprocess_parity.py

Commands with a connected board:

.. important::

   Flash `firmware_validation` first: these commands talk to the validation
   firmware. The acquisition firmware stays silent until the dashboard sends
   `LOG_START`, so they would receive nothing. Both firmwares share the
   board: flashing one replaces the other. Close the dashboard, the demo, and
   any serial terminal: a COM port belongs to one application at a time.

.. list-table:: Firmware configuration required by each command
   :header-rows: 1
   :widths: 40 16 16 28

   * - Command
     - `APP_NEAI_MODEL_ENABLED`
     - `APP_NEAI_TARGET`
     - Checks or shows
   * - `check_nanoedge_serial.py --port COM5 --mode model`
     - `1U`
     - the one of the library
     - 20 lines of 5 fields (3 with an older firmware), load setpoint 0.05--0.25 A
   * - `check_nanoedge_serial.py --port COM5 --mode emulator`
     - `0U`
     - `0U`
     - 55 inputs per line
   * - `check_nanoedge_serial.py --port COM5 --mode emulator-delta`
     - `0U`
     - `1U`
     - 50 inputs per line
   * - `check_nanoedge_serial.py --port COM5 --mode emulator-thermal`
     - `0U`
     - `2U`
     - 20 inputs per line
   * - `temperature_validation_gui.py --port COM5`
     - `1U`
     - the one of the library
     - Live D6T vs prediction, error, load; session CSV
   * - `temperature_validation_gui.py --demo`
     - no board
     - --
     - Simulated stream

.. code-block:: powershell

   .\.venv\Scripts\python.exe .\tests\bench\check_nanoedge_serial.py --port COM5 --mode model
   .\.venv\Scripts\python.exe .\tests\bench\check_nanoedge_serial.py --port COM5 --mode emulator
   .\.venv\Scripts\python.exe .\validation\test\temperature_validation_gui.py --port COM5

Verification status
-------------------

`validate_neai_export.py`, `validate_motor_limits.py`, and
`validate_preprocess_parity.py` pass, as do the validation-interface,
dashboard, demo, and preprocessing unit tests. The parity check covers the
55 features and the 20 thermal features plus the ambient reference, against a
`1e-6` scaled relative error limit. The validation firmware builds with the
STM32CubeIDE 2.1.1 toolchain with the model enabled (`APP_NEAI_TARGET_ABSOLUTE`)
and in Serial Emulator mode for all three targets; the acquisition firmware
builds too.

Live graphical interface
------------------------

`validation/test/temperature_validation_gui.py` provides a dedicated view for
model-enabled mode. It reads `D6T;prediction;load;ds18b20;ambient_ref` lines
at 115200 baud, also accepts the `D6T;prediction;load` and `D6T;prediction`
lines of older firmware, and displays both temperatures
to one decimal place. Its command rail contains five cards: `Collect only`,
`Stable profile`, `Variable load`, `Variable speed`, and `All variable`.
Each card includes a compact speed/load signature and keeps selection, pending
command, and active-profile states visually distinct.

.. code-block:: powershell

   .\.venv\Scripts\python.exe .\validation\test\temperature_validation_gui.py
   .\.venv\Scripts\python.exe .\validation\test\temperature_validation_gui.py --port COM5
   .\.venv\Scripts\python.exe .\validation\test\temperature_validation_gui.py --demo

Opening a connection only starts reception and CSV recording; it never starts
the motor. With `Collect only`, **No motor commands** is shown and stays
unavailable. No control command is sent. **Stop motor** also stays unavailable;
use B2 itself to stop a run started with B2. This mode is suited to observation or
to a run started physically with B2. For one of the other choices, press
**Start this profile** to send its `PROFILE,<TOKEN>` command. Press **Stop
motor** to send `STOP`. A profile request is shown as accepted only after
its matching `ACK,PROFILE,<TOKEN>` is received; this acknowledgment means that
the profile is armed, not necessarily that MCSDK has already reached `RUN`.
An `ERR` line is reported in the status area. A command without answer is
sent again after 0.9 s, as is a command rejected as damaged
(`ERR,RX_DAMAGED`, `ERR,UNKNOWN_COMMAND`, ...), up to three attempts; after
3 s without answer the buttons are released and the status explains why.

When the firmware stops the motor by itself, its `#FAULT` line immediately
turns the motor indicator to **Motor · fault stop** and the header status to
red, and the profile is no longer shown as active. The interface then
collects `#FAULT_DIAG` and `#FAULT_TRACE` and shows the verdict of
`datalogging/fault_diagnostics.py`, the module also used by the acquisition
dashboard, for example `Motor stopped · MCSDK_FAULT · FOC overrun: interrupt
started late (CPU timing, not electrical)`. The evidence and the raw lines are
saved next to the session CSV as `validation_ia_..._fault_HHMMSS.txt`. A
firmware without `#FAULT_DIAG` gives `No firmware diagnostic` after 1.5 s.
Starting a profile again clears the fault display. Disconnecting or closing a
collection-only session sends no command. If the GUI launched the profile, it
attempts a safety `STOP` before disconnecting or closing.

The dashboard header separates serial-link, telemetry, and motor states. Five
KPI cards show D6T temperature, AI prediction, instantaneous error, session
MAE, and the TB-200S setpoint on a read-only gauge. Below them, three
synchronized 90-second plots show temperature, absolute error, and load. The
layout automatically reorganizes the KPI cards on narrower windows.

The instantaneous error card shows the absolute value of `prediction - D6T`,
with the signed value as detail. The
displayed cumulative error is the session MAE, or the running mean of absolute
errors. Both are in °C and use the same display thresholds: green below
0.5 °C, blue from 0.5 to below 1.0 °C, orange from 1.0 to 1.5 °C, and red
above 1.5 °C.

The chart shows the latest 90 seconds. Session readings are automatically
written to `validation/validation_ia_YYYYMMDD_HHMMSS_microseconds.csv` and
end with `load_setpoint_a`, `ds18b20_temp_c` and `ambient_ref_c`. A column
the firmware does not send (older firmware) stores `NaN`. Files can be
exported elsewhere at full precision.
`requirements.txt` lists `pyserial` and `matplotlib`; Tkinter ships with
Python on Windows.

On Windows, a transient `ClearCommError` is retried at most 100 times with
150 ms between attempts, giving about 15 seconds excluding serial operation
time. `ACK`/`ERR` control lines and `#` event lines are handled separately. Non-ASCII,
nonnumeric, nonfinite frames, and frames with other than two, three, or five
fields are rejected and counted. The prediction is shown and recorded as
received from the board, without any correction.

Session report and graphs
-------------------------

`validation/plot_validation_ia.py` turns a session CSV of the GUI, or a
`demo_session_*.csv` of the demo (same format), into graphs:

.. code-block:: powershell

   # Latest session in validation/
   .\.venv\Scripts\python.exe .\validation\plot_validation_ia.py
   # Every session, or a given file
   .\.venv\Scripts\python.exe .\validation\plot_validation_ia.py --all
   .\.venv\Scripts\python.exe .\validation\plot_validation_ia.py .\validation\validation_ia_YYYYMMDD_HHMMSS_xxxxxx.csv
   # Rolling-MAE window in seconds, output folder
   .\.venv\Scripts\python.exe .\validation\plot_validation_ia.py --window 120 --out .\validation\outputs

For each session it writes `validation/outputs/<session>/`:

* `validation_ia_report.png` and `validation_ia_report.pdf`: one-page report
  with the KPIs (MAE, RMSE, bias, maximum error, share below 1 °C, R², MAE
  with the motor running and stopped), measured vs predicted temperature,
  signed error, rolling and cumulative MAE, TB-200S command, parity plot,
  error distribution, error classes, and MAE per 5 °C band;
* `metrics.json`: every number shown on the report.

Errors are recomputed from the two logged temperatures. Grey bands mark the
periods with a brake command above 0.075 A (the firmware reports 0.05 A
while stopped and while the motor launches), and the `*_fault_*.txt` reports
saved next to the CSV appear as red dashed lines.

Validation sessions
-------------------

The reports of the versioned sessions are in `validation/outputs`:

.. list-table::
   :header-rows: 1
   :widths: 30 12 12 12 12 22

   * - Session
     - Duration
     - MAE
     - Bias
     - Max error
     - Note
   * - `validation_ia_20261103_112801_443391`
     - 101 min
     - 1.33 °C
     - -1.27 °C
     - 3.8 °C
     - stopped by `D6T_UNAVAILABLE` after 24 min, then cooling
   * - `validation_ia_20261103_144833_216804`
     - 123 min
     - 1.22 °C
     - -0.44 °C
     - 4.0 °C
     -
   * - `validation_ia_20261105_110359_558190`
     - 165 min
     - 3.47 °C
     - +3.46 °C
     - 6.0 °C
     - absolute LSTMR library of 5 November
   * - `validation_ia_20261203_105436_285635`
     - 213 min
     - 0.83 °C
     - +0.53 °C
     - 3.9 °C
     - thermal Ridge library of 3 December, 19.6–59.5 °C

The two 3 November sessions ran the absolute Ridge library of 2 November.
The 5 November session shows a constant over-estimation of about 3.5 °C,
motor running or stopped: the absolute model extrapolates outside the ambient
range of its training logs. This is the case the delta and thermal models
were introduced for (see :doc:`pretraitement`); the thermal model of
3 December brings the mean error down to 0.83 °C (bias +0.53 °C). The `D6T_UNAVAILABLE` stop of
3 November (one D6T frame lost, next read 2 s later, 1 s limit) is addressed
in both firmwares: a failed frame is now retried after 50 ms and the limit is
3 s (not yet re-validated on the bench).

Replacing the model
-------------------

Replace these items in `firmware_validation/AI_Model`:

* `libneai.a`;
* `NanoEdgeAI.h`;
* `metadata.json`;
* the traceability JSON files in `artifacts`.

Empty `artifacts` before copying so that parameters from two models are not
mixed. Keep `feature_order.txt`: it defines the order of the 55-feature
contract, the first 55 values of the preprocessing vector. The order files of
the other targets (`feature_order_delta.txt`, `feature_order_thermal.txt`)
are already in `AI_Model`.

The replacement export must target an STM32G4 Cortex-M4 with a hard-float
ABI, keep `NEAI_INPUT_SIGNAL_LENGTH == 1` and the `NEAI_INPUT_AXIS_NUMBER`
of its target (55, 50, or 20), and expose `neai_extrapolation_init` and
`neai_extrapolation`. After replacement, set `APP_NEAI_TARGET`, then perform a
full clean build before flashing the board again.

.. code-block:: powershell

   .\.venv\Scripts\python.exe .\tests\consistency\validate_neai_export.py

Independent validation metrics must be archived with the CSV files,
training/test split, and calculation script that produced them; for the
thermal model, keep the output of `preprocess_logs_thermal.py --evaluate`.
Rebuild the demo `.hex` afterwards (`demo/tools/build_firmware.ps1`).

Model targets
-------------

`APP_NEAI_TARGET` in `firmware_validation/Inc/app_config.h` selects the
target of the library in `AI_Model`:

.. list-table::
   :header-rows: 1
   :widths: 22 25 18 35

   * - Value
     - Training files
     - Inputs
     - Prediction sent
   * - `APP_NEAI_TARGET_ABSOLUTE` (`0U`)
     - `logs_processed_ewma`
     - 55 features
     - model output
   * - `APP_NEAI_TARGET_DELTA` (`1U`)
     - `logs_processed_delta`
     - 50 features (DS18B20 block skipped)
     - `ds18b20_temp_c` + rise
   * - `APP_NEAI_TARGET_THERMAL` (`2U`, default, current library)
     - `logs_processed_thermal`
     - 20 EWMAs
     - `EWMA(ds18b20_temp_c, 31800)` + rise

`app_ai_model.c` takes the inputs out of the preprocessing vector
(`AppAiModel_SelectInputs`): the first 55 values, the 50 after the DS18B20
block, or, for the thermal model, the four EWMAs of `motor_uq_v`,
`motor_speed_mech_rpm`, `i_s`, `S_el`, and `i_s2` listed in
`app_ai_model_thermal_signals`. The thermal model adds its rise to
`ds18b20_temp_c_ewma_31800` (`APP_AI_MODEL_AMBIENT_REF_INDEX`, time constant
about 26 min), so a quick change of the air around the bench does not jump
straight into the prediction. With the rise and thermal models, no line is
sent without a valid DS18B20 temperature. The Serial Emulator mode sends the
inputs of the selected target.

To deploy a thermal model:

1. record varied logs (see :doc:`pretraitement`), then run
   `pretraitement/preprocess_logs_thermal.py --evaluate` and keep its
   leave-one-log-out errors;
2. train the regression in NanoEdge AI Studio on `logs_processed_thermal`
   (20 axes, one sample per line), leaving at least one log out of the
   training. In `metadata.json`, reject a Ridge with an alpha close to 0
   (`validate_neai_export.py` warns below 0.1): replay the export on the log
   kept out and compare it with the `--evaluate` error;
3. replace the model files as described above; keep `feature_order.txt` and
   `feature_order_thermal.txt`;
4. set `APP_NEAI_TARGET` to `2U` (`APP_NEAI_TARGET_THERMAL`) and
   `APP_NEAI_MODEL_ENABLED` to `1U`;
5. run `validate_neai_export.py`: it checks the 20 axes and that
   `feature_order_thermal.txt` matches `preprocess_logs_thermal.py`;
6. clean, rebuild, and flash.

A rise model (`preprocess_logs_delta.py`) is deployed in the same way with
`feature_order_delta.txt` and `APP_NEAI_TARGET` set to `1U`;
`validate_neai_export.py` then checks its order against `feature_order.txt`
without its DS18B20 block.

A library with the wrong number of axes for the selected target stops the
build with a static assertion. The EWMA states are saved across warm resets;
the snapshot version changed with `i_s2`, so the first boot of the new
firmware restarts them from the first sample. To compare two models, record a
session with each one under the same profile and run
`validation/plot_validation_ia.py` on both CSV files.
