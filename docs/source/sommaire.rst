Project Overview
================

Main directories
----------------

`datalogging/`
   Tkinter interface with six quick-select test profiles (the validation GUI
   profiles plus `Custom`), saved custom motor profiles, and raw logs. The
   entry point is `motor_datalog_gui_dashboard.py`.

`pretraitement/`
   Prepares logs for NanoEdge AI Studio. `preprocess_logs_ewma.py`
   (55 features, absolute target) writes `pretraitement/logs_processed_ewma`;
   `preprocess_logs_delta.py` (50 features) and `preprocess_logs_thermal.py`
   (20 features, recommended for new models) write `logs_processed_delta` and
   `logs_processed_thermal`.

`firmware_acquisition/tets_motor_dewalt/`
   STM32CubeIDE/MCSDK project used with the dashboard. It receives PC commands,
   including the four `PROFILE` presets shared with the validation firmware,
   controls the motor, samples the sensors, and publishes the raw stream.

`firmware_validation/`
   Standalone STM32CubeIDE project. It reproduces preprocessing at 10 Hz and
   publishes either the model inputs (55, 50, or 20 features) or the D6T
   measurement, model prediction, TB-200S command, DS18B20 temperature, and
   ambient reference. It accepts four predefined speed/load profiles and a
   stop command over USART1.

`validation/`
   PC interface for temperature comparison, CSV exports of validation
   sessions, and `plot_validation_ia.py`, which turns a session into a
   one-page report in `validation/outputs/`.

`demo/`
   Full-screen workshop demo (`virtual_sensor_demo.py`), its stand-alone
   `.exe`, the ready-to-flash validation firmware, the flash launcher, and the
   presenter tutorial in English and French.

`tests/`
   `bench/` holds the tools that talk to the board: the wiring check
   `check_wiring.py`, the D6T pixel calibration tool `d6t_calibration.py`, and
   the NanoEdge serial check. `consistency/` cross-checks Python, firmwares,
   and generated files; `unit/` holds the unit tests; `run_all.py` runs every
   check that needs no board. `tests/README.md` explains each script and lists
   the D6T settings in both firmwares.

`inventories/`
   Tools for generating inventories of logs and datasets.

`docs/`
   Sphinx sources in `docs/source` and HTML output in `docs/build/html`.

`dashboard_config.yaml` and `preprocess_ewma.yaml`
   Default paths for the dashboard and preprocessing.

`requirements.txt`
   Python dependencies for the dashboard, preprocessing, tests, and Sphinx.

Processing flow
---------------

1. The acquisition firmware waits for a command sequence from the dashboard.
2. The dashboard receives `#CSV_HEADER` followed by `DATA` rows and writes a
   nine-column semicolon-separated raw CSV file, including
   `load_setpoint_a`.
3. Preprocessing computes five physical quantities and the EWMAs of the
   explanatory variables. The absolute preprocessing keeps `d6t_temp_c` as the
   target with 55 features; the thermal preprocessing keeps the rise of
   `d6t_temp_c` above the DS18B20 EWMA as the target and 20 EWMAs as inputs,
   writes one row per second, and evaluates a Ridge model in leave-one-log-out.
4. The target plus its features are imported into NanoEdge AI Studio.
5. The model export is integrated into the validation firmware.
6. Feature parity and serial output are checked before comparing the prediction
   with the D6T temperature.

Generated files and sources of truth
------------------------------------

The `datalogging/logs` and `pretraitement/logs_processed_*` directories,
along with CSV files and reports under `validation`, contain generated data.
The sources of truth for reproducing the pipeline are:

* the Python scripts and two YAML files;
* the application modules of both firmware projects;
* `firmware_validation/AI_Model/metadata.json` for the identity and properties
  of the NanoEdge AI export;
* `firmware_validation/AI_Model/feature_order.txt` for the order of the 55
  features, and `feature_order_delta.txt` or `feature_order_thermal.txt` for
  the inputs of a delta or thermal model.

MCSDK, CMSIS, and HAL libraries are generated or third-party dependencies.
Project-specific logic is mainly in the `STM32CubeIDE/Application/User`
directories and `Inc` headers.

Scope of verification
---------------------

Checks that require no hardware cover preprocessing parity (55 features and
thermal inputs), NanoEdge export consistency with `APP_NEAI_TARGET`, the
validation interface and demo logic, and, when STM32CubeIDE is installed, the
firmware C harnesses. The UART contract test requires a connected board, and
firmware builds require STM32CubeIDE. No continuous integration pipeline is
versioned.
