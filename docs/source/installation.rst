Installation
============

Software prerequisites
----------------------

The project uses Python on the PC and STM32CubeIDE for embedded development.
You need:

* Python 3.10 or newer (recommended), with `venv` and `tkinter`;
* STM32CubeIDE and the GNU Arm toolchain for Cortex-M4 hard-float;
* STM32CubeProgrammer and the ST-LINK driver;
* NanoEdge AI Studio to train or replace the model;
* read/write access to the board's COM port.

Some CMSIS files of the firmware projects have long paths. With the Windows
260-character limit, clone the repository into a short folder (for example
`C:\dev`) or enable long paths before cloning:

.. code-block:: powershell

   git config --global core.longpaths true
   git clone https://github.com/melvinf1team/pmsm-temperature-prediction-stm32.git

The demo `.exe` (`demo/dist`) and the ready-to-flash firmware
(`demo/firmware`) are versioned, so the demo runs from a clone without
Python.

Python installation
-------------------

From the repository root:

.. code-block:: powershell

   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install --upgrade pip
   python -m pip install -r requirements.txt

If PowerShell policy prevents activation, call
`.\.venv\Scripts\python.exe` directly for subsequent commands.

Path configuration
------------------

The dashboard loads `dashboard_config.yaml` automatically. Override its values
with `--config` or these environment variables:

* `PMSM_DATALOG_LOG_DIR`;
* `PMSM_DATALOG_PROFILE_STORE`;
* `PMSM_DATALOG_CSV_PATH`.

Preprocessing loads `preprocess_ewma.yaml`. It also accepts `--config` and:

* `PMSM_PREPROCESS_INPUT_DIR`;
* `PMSM_PREPROCESS_OUTPUT_DIR`;
* `PMSM_PREPROCESS_PATTERN`.

Relative paths are resolved from the repository root, regardless of the
working directory used to launch the script.

Start the dashboard
-------------------

.. code-block:: powershell

   python .\datalogging\motor_datalog_gui_dashboard.py

The default CSV file is created in `datalogging/logs`. This path works whether
the script is launched from the repository root, the `datalogging` directory,
or VS Code.

Run preprocessing
-----------------

.. code-block:: powershell

   python .\pretraitement\preprocess_logs_ewma.py

Useful options:

.. code-block:: powershell

   python .\pretraitement\preprocess_logs_ewma.py --header
   python .\pretraitement\preprocess_logs_ewma.py --no-header
   python .\pretraitement\preprocess_logs_ewma.py --frequency-hz 10
   python .\pretraitement\preprocess_logs_ewma.py --include-time

The delta and thermal preprocessings use the same logs. For a new model, the
thermal one is recommended; `--evaluate` prints the leave-one-log-out error of
a Ridge model on the processed logs:

.. code-block:: powershell

   python .\pretraitement\preprocess_logs_thermal.py --evaluate
   python .\pretraitement\preprocess_logs_delta.py
   python .\pretraitement\preprocess_logs_thermal.py --header --include-temperatures --output-dir pretraitement\logs_inspect_thermal

The last command writes files for inspection only (column names and
temperatures): never import them into NanoEdge AI.

Import and build the firmware projects
--------------------------------------

In STM32CubeIDE, use **File > Import > Existing Projects into Workspace** and
select one of these directories:

* `firmware_acquisition/tets_motor_dewalt/STM32CubeIDE`;
* `firmware_validation/STM32CubeIDE`.

Select the `Debug` or `Release` configuration, then run **Clean Project** and
**Build Project**. Program the board with ST-LINK. Both configurations of the
validation project reference `AI_Model/libneai.a`.

Always perform a clean build after changing `APP_NEAI_MODEL_ENABLED` or
`APP_NEAI_TARGET`, or after replacing a NanoEdge export (see
:doc:`validation_ia` for the choice of both settings).

The demo `.hex` is rebuilt without opening the IDE, in a temporary copy of
the project:

.. code-block:: powershell

   powershell -ExecutionPolicy Bypass -File .\demo\tools\build_firmware.ps1

Checks without hardware
-----------------------

From the repository root, one command runs the unit-test files of
`tests/unit` (including the firmware C harnesses of `tests/firmware`, skipped
without the STM32CubeIDE GNU toolchain) and the consistency checks of
`tests/consistency`:

.. code-block:: powershell

   python .\tests\run_all.py

It prints one `PASS`/`FAIL` line per script.
Every script can also be run alone; `tests/README.md` describes them.

The following UART checks need the board flashed with `firmware_validation`
(not the acquisition firmware, which stays silent until the dashboard sends
`LOG_START`), built in the mode the command expects:
`APP_NEAI_MODEL_ENABLED = 1U` for `--mode model`, `0U` for the emulator
modes, with `APP_NEAI_TARGET` at `0U`, `1U`, or `2U` for `emulator`,
`emulator-delta`, or `emulator-thermal` (see :doc:`validation_ia`):

.. code-block:: powershell

   python .\tests\bench\check_nanoedge_serial.py --port COM5 --mode model
   python .\tests\bench\check_nanoedge_serial.py --port COM5 --mode emulator

Build the local documentation
-----------------------------

.. code-block:: powershell

   python -m sphinx -b html .\docs\source .\docs\build\html

The generated HTML is at `docs/build/html/index.html`. To treat Sphinx warnings
as errors during a documentation review:

.. code-block:: powershell

   python -m sphinx -W --keep-going -b html .\docs\source .\docs\build\html
