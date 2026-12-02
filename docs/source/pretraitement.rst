EWMA Preprocessing
==================

Three preprocessing scripts share the same signals and EWMA definition. They
differ in the target (first column of the output files) and in the inputs
they keep. The validation firmware must be built with the matching
`APP_NEAI_TARGET` (see :doc:`validation_ia`):

.. list-table::
   :header-rows: 1
   :widths: 24 20 36 20

   * - Script
     - Target
     - Inputs
     - Firmware `APP_NEAI_TARGET`
   * - `preprocess_logs_ewma.py` (current library)
     - `d6t_temp_c`
     - 55: the instantaneous value and the four EWMAs of the six raw signals
       (`ds18b20_temp_c` first) and of the five derived quantities, see
       `Output dimensions and order`_
     - `0U` (`APP_NEAI_TARGET_ABSOLUTE`)
   * - `preprocess_logs_delta.py`
     - `d6t_temp_c - ds18b20_temp_c`
     - 50: the same 55 without the five `ds18b20_temp_c` columns, see
       `Temperature-rise preprocessing`_
     - `1U` (`APP_NEAI_TARGET_DELTA`)
   * - `preprocess_logs_thermal.py` (recommended for new models)
     - `d6t_temp_c - EWMA(ds18b20_temp_c)`
     - 20: only the four EWMAs of `motor_uq_v`, `motor_speed_mech_rpm`,
       `i_s`, `S_el`, and `i_s2`, see `Thermal preprocessing`_
     - `2U` (`APP_NEAI_TARGET_THERMAL`)

`d6t_temp_c` (the reference) and `load_setpoint_a` (a command) are never
inputs. The DS18B20 measures the room temperature next to the bench; it is
the ambient temperature of the delta and thermal models.

Script purpose
--------------

`pretraitement/preprocess_logs_ewma.py` converts raw dashboard logs into files
suitable for NanoEdge AI Studio. By default:

* input: `datalogging/logs/daq_log_*.csv`;
* output: `pretraitement/logs_processed_ewma`;
* CSV separator: `;`;
* header: disabled;
* timestamp: omitted from output;
* TB-200S load command: omitted from output.

The three defaults are set by `WRITE_HEADER`, `INCLUDE_TIME_MS`, and
`INCLUDE_LOAD_SETPOINT` at the top of the script; the command-line options
below override them for one run.

NanoEdge AI target
------------------

`d6t_temp_c` is the first column of the output file. It is the extrapolation
target and is never used to build EWMAs. EWMAs are computed over every sample;
rows whose target is not a finite number (`NaN` string, empty cell, or text)
are then dropped from the output, and the number of dropped rows is printed.
Valid target values are written as read.

Explanatory columns
-------------------

The instantaneous input features are:

.. code-block:: text

   ds18b20_temp_c
   motor_ud_v
   motor_uq_v
   motor_speed_mech_rpm
   motor_id_a
   motor_iq_a

Derived physical features
-------------------------

The script adds these quantities:

.. math::

   u_s = \sqrt{u_d^2 + u_q^2}

.. math::

   i_s = \sqrt{i_d^2 + i_q^2}

.. math::

   S_{el} = 1.5 \times u_s \times i_s

.. math::

   speed\_current = motor\_speed\_mech\_rpm \times i_s

.. math::

   speed\_power = motor\_speed\_mech\_rpm \times S_{el}

Output dimensions and order
---------------------------

The eleven explanatory variables are the six raw inputs followed by the five
derived quantities. For each variable, the file contains its instantaneous
value and four EWMAs, giving :math:`11 \times 5 = 55` features.

`load_setpoint_a` is a commanded TB-200S current, not a measured motor
quantity. It is not smoothed and is not one of the 55 axes expected by the
embedded NanoEdge AI model, so the default output omits it. With
`--include-load-setpoint`, the command is appended after all 55 model
features for traceability; do not feed that file to the 55-input model.

The order is deterministic:

.. code-block:: text

   d6t_temp_c
   [stm32_time_ms if --include-time]
   ds18b20_temp_c, then its 4 EWMAs
   motor_ud_v, then its 4 EWMAs
   motor_uq_v, then its 4 EWMAs
   motor_speed_mech_rpm, then its 4 EWMAs
   motor_id_a, then its 4 EWMAs
   motor_iq_a, then its 4 EWMAs
   u_s, then its 4 EWMAs
   i_s, then its 4 EWMAs
   S_el, then its 4 EWMAs
   speed_current, then its 4 EWMAs
   speed_power, then its 4 EWMAs
   [load_setpoint_a if --include-load-setpoint]

`stm32_time_ms` is not a model input. With `--include-time`, the file
therefore contains one target, an informational timestamp, and 55 features.

EWMA
----

EWMAs are computed from instantaneous and derived features. The script adds
one column per span for each input column. The pandas calculation is:

.. code-block:: python

   series.ewm(span=span, adjust=False).mean()

The acquisition rate is derived from the median of positive differences in
`stm32_time_ms`. If the timestamp cannot be used, `--frequency-hz` can
set the frequency explicitly.

Spans are scaled from the 2 Hz reference:

.. math::

   span = \max\left(1,\operatorname{round}\left(span_{2Hz}
          \frac{f_{\mathrm{acquisition}}}{2}\right)\right)

The four reference spans are `1320`, `3360`, `6360`, and `9480`. At 10 Hz,
they become `6600`, `16800`, `31800`, and `47400`.

Output options
--------------

`--header`
   Writes column names in the processed CSV file.

`--no-header`
   Omits column names for compact import.

`--include-time`
   Keeps `stm32_time_ms` immediately after the target.

`--no-include-time`
   Omits `stm32_time_ms`.

`--include-load-setpoint`
   Keeps the unfiltered TB-200S `load_setpoint_a` command after the 55 model
   features. An input without this column (logs recorded before the command
   was logged) produces an empty value rather than a 0 A command.

`--no-include-load-setpoint`
   Omits `load_setpoint_a`. Files imported into NanoEdge AI for the embedded
   model must not contain it.

`--frequency-hz`
   Sets the acquisition rate and therefore the EWMA spans.

`--input-dir` and `--output-dir`
   Override the directories in `preprocess_ewma.yaml`.

`--pattern`
   Overrides the `daq_log_*.csv` pattern.

`--config`
   Loads an explicit YAML file.

Equivalent environment variables are `PMSM_PREPROCESS_INPUT_DIR`,
`PMSM_PREPROCESS_OUTPUT_DIR`, and `PMSM_PREPROCESS_PATTERN`. Even with
`--frequency-hz`, the input CSV must contain `stm32_time_ms`.

Numeric cleanup
---------------

`stm32_time_ms`, the six explanatory inputs, and `load_setpoint_a` when
present are converted with `errors="coerce"`. Derived values and EWMAs are
then computed. Infinite or missing **model features** are replaced with
`0.0`. The load command is excluded from this fallback: when it is included
in the output, invalid, infinite, or absent values remain empty/`NaN` so they
cannot be mistaken for a 0 A command.

The target is not replaced by `0.0`: rows with an invalid target are removed,
as described in the NanoEdge AI target section.

Reproducibility and precautions
-------------------------------

The output file has the same name as the input file. Another run in the same
directory therefore overwrites the previous result. To preserve a dataset:

1. keep the raw CSV files and YAML configuration used;
2. record any forced frequency and the header, timestamp, and load settings;
3. check the number and order of columns;
4. compare the order with the 55 lines in
   `firmware_validation/AI_Model/feature_order.txt`;
5. archive metrics with the corresponding NanoEdge export.

Temperature-rise preprocessing
------------------------------

`pretraitement/preprocess_logs_delta.py` prepares a dataset for a model that
does not take the ambient temperature as an input. It reuses the code of
`preprocess_logs_ewma.py` and changes only the target and the inputs:

* the first column is `delta_t_c = d6t_temp_c - ds18b20_temp_c`, the
  temperature rise caused by the motor losses;
* the 50 following columns are the 55-feature vector without its DS18B20
  block (`ds18b20_temp_c` and its four EWMAs), in the same order;
* rows without a finite D6T or DS18B20 temperature are dropped after the EWMAs
  are computed;
* `feature_order_delta.txt` lists the 50 inputs next to the CSV files.

.. code-block:: powershell

   .\.venv\Scripts\python.exe .\pretraitement\preprocess_logs_delta.py

The files go to `pretraitement/logs_processed_delta`. Options:
`--input-dir`, `--output-dir`, `--pattern`, `--frequency-hz`, `--header`,
`--include-time`, and `--include-temperatures` (appends `d6t_temp_c` and
`ds18b20_temp_c` after the features, for analysis only). The environment
variables are `PMSM_DELTA_INPUT_DIR`, `PMSM_DELTA_OUTPUT_DIR`, and
`PMSM_DELTA_PATTERN`. The script prints the ambient range covered by the logs.

Why: NanoEdge AI scales each input by a narrow quantile range. The ambient
temperature of a few training sessions spans a few tenths of a degree in that
range, so the absolute model can extrapolate badly as soon as the room leaves
the ambient range of the training logs (on the sister Shinano bench, a model
trained around 23.5 °C predicted 16 °C for a motor at 26.7 °C in a room at
25.5 °C). The rise model reads the ambient temperature only to add it back
to its prediction.

Train it in NanoEdge AI Studio as a regression on the files of
`logs_processed_delta` (50 axes, one sample per line), then deploy it with
`APP_NEAI_TARGET` set to `APP_NEAI_TARGET_DELTA` (see :doc:`validation_ia`).
The raw ambient makes its prediction jump with every change of the room: use
`preprocess_logs_thermal.py` for new models.

Thermal preprocessing
---------------------

`pretraitement/preprocess_logs_thermal.py` prepares the dataset of the
recommended model. It reuses the EWMA definition of
`preprocess_logs_ewma.py` and changes the target, the inputs, and the number
of rows.

Why
~~~

The validations of the rise model on the Shinano bench showed three faults
that apply to this bench too:

* **The ambient reference.** The DS18B20 follows the air within a minute,
  the motor within tens of minutes. Adding the raw ambient to the predicted
  rise makes the prediction jump with the room or with the warm air of the
  bench, while the motor lags.
* **`motor_id_a`.** The `Id` reference is 0 A (`APP_ID_TARGET_A`): the
  EWMAs of the measured `Id` are offset noise that the z-score turns into a
  strong input. `motor_ud_v`, `speed_current`, `speed_power`, and the
  instantaneous values bring no information on a thermal time scale.
* **The score.** The NanoEdge AI score mixes rows of the same session between
  training and test, ten nearly identical rows per second at 10 Hz: it does
  not predict the error on a new session. The *leave-one-log-out* error
  (each log predicted by a model trained on the others) does.

On the Shinano bench, the thermal target cut the leave-one-log-out error from
0.85 °C (rise model) to 0.37 °C with the 26-minute ambient reference
(0.43 °C with the 14-minute one).

Target
~~~~~~

.. math::

   rise\_t\_c = d6t\_temp\_c - ambient\_ref\_c

.. math::

   ambient\_ref\_c = \mathrm{EWMA}(ds18b20\_temp\_c,\ span_{2Hz} = 6360)

At 10 Hz the span is `31800`, a time constant of about 26 min
(:math:`(span + 1) / 2` samples). It is `ds18b20_temp_c_ewma_31800`, an EWMA
the validation firmware already computes. `AMBIENT_REF_SPAN_INDEX` (Python)
and `APP_AI_MODEL_AMBIENT_REF_SPAN_INDEX` (`app_ai_model.h`) select it and
must stay equal; `validate_preprocess_parity.py` checks it. Changing it
changes the target: retrain the library. The firmware outputs
`ambient_ref_c + predicted rise`, so a change of the room reaches the
prediction with a lag close to the motor's.

Inputs
~~~~~~

The 20 features are the four EWMAs (spans `6600`, `16800`, `31800`, `47400`
at 10 Hz) of five signals, in this order:

.. code-block:: text

   motor_uq_v            then its 4 EWMAs (no instantaneous value)
   motor_speed_mech_rpm  then its 4 EWMAs
   i_s                   then its 4 EWMAs
   S_el                  then its 4 EWMAs
   i_s2                  then its 4 EWMAs

with :math:`i\_s2 = i_s^2 = i_d^2 + i_q^2`, proportional to the copper losses
(:math:`P_{Cu} = 1.5\,R\,i_s^2`). A linear model such as Ridge cannot form
this square from `i_s`. `feature_order_thermal.txt` lists the 20 names next
to the CSV files; the validation firmware computes `i_s2` and its EWMAs in
addition to the 55 features.

Rows
~~~~

The EWMAs are computed on every 10 Hz sample, then one row is written every
`--output-period-s` seconds (1 s by default; `0` writes every sample). The
time constants are 5 to 40 min: ten rows per second only add near-identical
rows. Rows without a finite `d6t_temp_c` or `ds18b20_temp_c` are dropped, as
the firmware gives no prediction for them. Invalid features become `0.0`, as
on the board.

Commands
~~~~~~~~

.. code-block:: powershell

   .\.venv\Scripts\python.exe .\pretraitement\preprocess_logs_thermal.py --evaluate

The files go to `pretraitement/logs_processed_thermal`, named like the input
logs, with `feature_order_thermal.txt`. Options:

`--evaluate`
   Fits a Ridge regression (z-score, as the NanoEdge export) in
   leave-one-log-out and prints, for each held-out log, the mean absolute
   error, the bias, and the maximum error on the D6T (`ambient_ref_c +
   predicted rise`). Needs at least two logs. Run it after every new batch of
   logs and keep the result with the NanoEdge export.

`--ridge-alpha`
   Ridge penalty of `--evaluate` (default `100`).

`--output-period-s`
   Period of the written rows (default `1.0`).

`--include-temperatures`
   Appends `d6t_temp_c`, `ds18b20_temp_c`, and `ambient_ref_c` after the
   features, for analysis only: never import these files into NanoEdge AI.

`--header`, `--include-time`, `--frequency-hz`, `--input-dir`, `--output-dir`, `--pattern`, `--config`
   As for the other scripts. The environment variables are
   `PMSM_THERMAL_INPUT_DIR`, `PMSM_THERMAL_OUTPUT_DIR`, and
   `PMSM_THERMAL_PATTERN`.

For each log, the script prints its duration, the number of motor starts,
the ambient and rise ranges, then a coverage table (mean ± standard
deviation of speed and TB-200S load while the motor runs). It warns when
D6T - DS18B20 exceeds +2 °C at the first row: the motor was still warm when
the log started, while the EWMAs start from the first sample, as on the board
after power-up. A cold motor reads about 2 °C *below* the DS18B20 on this
bench (sensor offset); this is not reported.

Result on the current logs
~~~~~~~~~~~~~~~~~~~~~~~~~~

On the six logs of `datalogging/logs` (27--30 October 2026, 79--258 min,
3000--4000 rpm, TB-200S 0.10--0.20 A), the leave-one-log-out Ridge
(alpha 100) gives a mean error of 1.76 °C on the D6T, between 1.23 and
2.47 °C per log, with a bias of up to ±2.3 °C per log. All six logs follow
the same `All variable` scenario: the model has seen no fixed load, no short
run, and no warm restart.

Recording the training logs
~~~~~~~~~~~~~~~~~~~~~~~~~~~

The bench (D6T pixel, DS18B20 position) stays as it is. The model can only
learn the conditions present in the logs; vary them between logs with the
acquisition dashboard (:doc:`datalogging`):

* fixed loads: `Custom` profile at a fixed speed with a fixed TB-200S load of
  0.10, 0.15, 0.20, then 0.25 A, and the `Stable` profile;
* fixed speeds of 3000, 3500, and 4000 rpm (`Custom`), in addition to the
  variable profiles;
* short runs (10--20 min) followed by a stop and the cooling, and several
  start/stop cycles in the same log;
* warm restarts: **STOP MOTOR** then **START MOTOR** while the log keeps
  recording;
* sessions started in the morning in a cold room, and in the afternoon.

Start each log with a cold motor (D6T close to the DS18B20). Keep the DS18B20
away from the power stage and the brake. Keep at least one log aside, never
used for training, to validate the NanoEdge export before flashing it.

Train it in NanoEdge AI Studio as a regression on the files of
`logs_processed_thermal` (20 axes, one sample per line), then deploy it with
`APP_NEAI_TARGET` set to `APP_NEAI_TARGET_THERMAL` (see :doc:`validation_ia`).
