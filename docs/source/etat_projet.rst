Project Status
==============

This page lists the verification status of the repository and the open points
to close before the pipeline can be considered validated.

Verification status
-------------------

.. csv-table:: Verification results
   :header: "Check", "Status", "Result"
   :widths: 25, 20, 55

   "Strict Sphinx build", "Passed", "No warnings with -W --keep-going"
   "NanoEdge export consistency", "Passed", "Valid ID, ABI, symbols, and dimensions for the selected `APP_NEAI_TARGET` (current LSTMR library: 55 axes, absolute target); Ridge artifacts checked when the export is a Ridge"
   "Dashboard, preprocessing (absolute, delta, thermal), wiring-check, D6T calibration, validation GUI, and demo tests", "Passed", "All unit tests in tests/unit pass"
   "Motor and TB-200S consistency", "Passed", "Dashboard, firmware, PA5/DAC1, IOC, WBDEF, and Workbench checked; D6T staleness limit 3000 ms in both firmwares"
   "Embedded/pandas parity", "Passed", "55 features and 20 thermal features plus the ambient reference below the 1e-6 scaled relative error limit on all logs; signal enum and thermal table match the Python scripts"
   "Firmware builds", "Passed", "STM32CubeIDE 2.1.1 headless Debug builds (2 December 2026): validation firmware with the model (absolute target) and in Serial Emulator mode for the three targets, acquisition firmware"
   "USART1 contract on target", "To redo", "Verified with the 3-field line; to repeat with the 5-field line and `ERR,RX_DAMAGED` handling"
   "Wiring check (DIAG) on target", "Passed", "Diagnosis rules confirmed on the bench"
   "D6T pixel calibration on target", "Passed", "Live map session completed on the bench"
   "Demo on target", "To do", "Flash `demo/firmware/firmware_validation_motor_board.hex`, run the `.exe`, and record a demo session"

Open points
-----------

0. Model retraining
~~~~~~~~~~~~~~~~~~~

**High priority.** The embedded LSTMR library (`6aec52b312301dde43125606`,
55 inputs, absolute D6T target) over-estimated the D6T by about 3.5 °C during
the whole 5 November 2026 session (motor running or stopped, see
:doc:`validation_ia`): an absolute model extrapolates badly outside the
ambient range of its training logs. Train a thermal model
(`preprocess_logs_thermal.py`, 20 inputs, rise above the 26-minute DS18B20
EWMA), deploy it with `APP_NEAI_TARGET = 2U`, and rebuild the demo `.hex`.
On the six current logs, which all follow the same `All variable` scenario,
`preprocess_logs_thermal.py --evaluate` gives a leave-one-log-out error of
1.76 °C: record the varied logs listed in :doc:`pretraitement` (fixed loads
and speeds, short runs, warm restarts) and keep one log out of the training.

1. On-target check of the ported changes
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

**High priority.** The D6T driver now retries a failed frame after 50 ms and
the motor protection accepts a reading up to 3 s old (both firmwares); the
validation firmware enables the USART1 FIFO, answers `ERR,RX_DAMAGED`, and
sends five fields per line. These changes build and pass the host tests but
have not run on the B-G473E-ZEST1S. Flash both firmwares, run
`check_wiring.py`, `check_nanoedge_serial.py --mode model`, a validation GUI
session and the demo, and check that no `D6T_UNAVAILABLE` stop occurs.

2. Fault source diagnostic on target
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

**High priority.** The `#FAULT_DIAG` / `#FAULT_TRACE` diagnostic
(`app_fault_diag.c`), the FOC timing (`app_foc_timing.c`) and the DS18B20
windows placed between two FOC runs are in both firmware projects. Both
projects build and link with STM32CubeIDE 2.1.1, and the emulated firmware
tests and the unit tests pass, but the changes have not been run on the
programmed board. Two sessions of 27 October 2026 stopped the motor:

* 09:28, `mc_now=0x0040` at 3184 rpm while the sampled Id/Iq were far below
  110 A: TIM8 break of unknown source;
* 11:37, `mc_occurred=0x0001` (`MC_DURATION`) at about 3500 rpm during a load
  step: FOC overrun, most likely delayed by the DS18B20 critical sections.

Flash both firmwares, repeat the `All variable` profile, and check that the
`MC_DURATION` stop no longer occurs, that the DS18B20 column stays fresh
(`quiet_timeouts=0`), and record the verdict of any new stop.

3. Test bench qualification
~~~~~~~~~~~~~~~~~~~~~~~~~~~

**High priority.** Software ceilings are 4500 rpm, 28 A for `Iq`, and 30 A
for total current. The measurement chain represents about 110 A at full
scale, but this does not establish the test bench's electrical, thermal, or
mechanical capacity.

The B2 profile caps the PI `Iq` output at 28 A and both the `Id/Iq`
command magnitude and measured-magnitude shutdown threshold at 30 A. Its
targets are drawn every 2 to 5 seconds from the full 3000–4000 rpm range,
with a 500 electrical Hz/s ramp (15,000 rpm/s with two pole pairs). Before
use, check the motor, power board, supply, wiring, cooling, mounting, and
emergency stop. Begin at reduced current and record temperatures and faults.

Preventive DC bus protection is disabled (`M1_BUS_PROTECTION=false`).
Downward transitions at this ramp rate can feed energy back and raise bus
voltage. Monitor that voltage and validate supply absorption or braking
before running the complete profile.

The TB-200S control is limited to 0.05--0.25 A. The nominal 0--10 V / 0--3 A
transfer gave about half the commanded current, so both firmwares use a bench
calibration (0.3892--1.1683 V on PA5/DAC1_OUT2), fitted on 31 readings over
0.05--0.225 A with a maximum deviation of 0.003 A. The TB-200S output
saturates at about 0.24 A, so a 0.25 A command gives 0.24 A. The logged value is a command, not
independent current feedback.

4. Reproducibility of performance
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

**Medium priority.** Scores `0.9634` and `0.9821` come from NanoEdge
metadata, which mixes rows of the same session between training and test.
`preprocess_logs_thermal.py --evaluate` gives the leave-one-log-out error of a
Ridge model on the processed logs, and `validation/plot_validation_ia.py`
turns every recorded session into archived metrics (`metrics.json`), but no
versioned command replays the exported library on a held-out log before
flashing.

5. Coverage and automation
~~~~~~~~~~~~~~~~~~~~~~~~~~

**Medium priority.** There is no CI; `python .\tests\run_all.py` runs every
check that needs no board.
`validate_motor_limits.py` checks the constants, DAC pin, protocol markers,
and generator files, and that the dashboard presets match both firmwares and
the validation GUI. The unit tests cover profile command serialization,
acknowledgments, startup order and cancellation, preset and collect-only
startup, two- three- and five-field telemetry, command retries, CSV
writing, the optional load column, invalid target rows, the delta and
thermal preprocessing, the demo state machine and simulation, the
wiring-check diagnosis rules, and the D6T calibration logic; the firmware C
harnesses (motor safety, D6T bus emulation, FOC timing, serial control) run
when the STM32CubeIDE toolchain is installed. Visual rendering and the
`.exe` are not tested. `demo/tools/build_firmware.ps1` builds the validation
firmware headlessly; the acquisition firmware has no command-line procedure.

6. Dependencies and privacy
~~~~~~~~~~~~~~~~~~~~~~~~~~~

**Medium priority.** `requirements.txt` pins no versions. Updates to
pandas, NumPy, PySerial, or Sphinx may therefore change behavior or the
documentation build. A constraints file or compatible version ranges
would improve reproducibility.

`AI_Model/metadata.json` contains the export author's name and email
address. Review this information before publishing the repository.

Acceptance criteria
-------------------

A version may be considered validated when:

* the strict Sphinx build reports no warnings;
* NanoEdge export validation and all Python tests pass;
* parity meets a technically justified tolerance on all reference logs;
* Debug and Release configurations of both firmware projects build cleanly;
* `model` and `emulator` modes pass the on-board serial contract test;
* an independent thermal session yields archived metrics with the exact
  model ID and dataset manifest.
