# Virtual Temperature Sensor — demo

Full-screen interface for workshops and customer meetings, in the 2026 ST
brand. It shows, at a glance, the motor temperature **measured** by the D6T
infrared sensor and the one **estimated by the NanoEdge AI model** running on
the STM32 of the B-G473E-ZEST1S, plus a live chart of both.

A single button drives the motor:

| Button | Effect |
|---|---|
| **Start the motor** | Sends `PROFILE,VARIABLE_ALL`: random speed (3000–4000 rpm) and random TB-200S brake load (0.10–0.20 A) every 2–5 s, the same profile as the B2 button. |
| **Stop the motor** | Shown while the motor runs. Sends `STOP`: the motor stops and the brake returns to 0.05 A, but the measurement goes on, so the chart shows the **cooling** phase. |

The space bar does the same.

At start-up, the ST Bloom animation plays (8 s at 30 fps; a click or any key
skips it), fades to Quantum Blue, and slides up to uncover the dashboard:

- **Header**: ST logo, title, *How it works* in three numbered steps, and the
  connection status (`Searching for the board…`, `Waiting for data…`,
  `Live · COMx`).
- **Figures**: measured temperature (white), AI estimate (Amber Flux), and the
  difference with its level and its average since the start.
- **Chart**: last 10 minutes, ±1 °C zone around the measurement, phases
  shaded *Motor running* and *Cooling down*.
- **Footer**: the motor button, the motor state with the time spent in it,
  and the *Let's make it happen.* payoff.

Difference levels:

| Difference | Level |
|---|---|
| < 1 °C | Excellent |
| 1 °C to < 2 °C | Good |
| 2 °C to 3 °C | Fair |
| > 3 °C | Poor |

## Design

Flat and typographic, following the brand pages in [assets/palette/](assets/palette/):

- **Quantum Blue** `#001E91` background, **Photon White** text and figures,
  hairline rules instead of boxes.
- **Amber Flux** `#FAD200` only for highlights and the call to action: the AI
  estimate, step 02 (the AI), the *Start the motor* button and the running
  motor. Never as a background.
- **Secondary palette** for supporting graphics (chart phases).
- **ST Core** typeface: Light for the title and the figures, Regular and
  Medium for the rest.

## Tutorial for non-technical presenters

`0 - Tutorial.pdf` (English) and `0 - Tutoriel.pdf` (French), 10 pages each,
walk a presenter through the whole setup without STM32CubeIDE: prepare the PC,
flash the motor board, run and present the demo, troubleshooting, then finish
and store the bench in its packaging. It relies on these files of this folder:

| File | Role |
|---|---|
| `1 - Flash the motor board.bat` | Flashes `firmware/firmware_validation_motor_board.hex` through the ST-LINK built into the B-G473E-ZEST1S |
| `dist\ST_Virtual_Temperature_Sensor.exe` | The demo itself: the tutorial has the presenter start it directly |
| `Simulation - rehearse without the bench.bat` | Starts the `.exe` with `--simulate` |

The flash launcher calls `firmware/flash_board.ps1`, which finds
`STM32_Programmer_CLI` (STM32CubeProgrammer, or the copy shipped with
STM32CubeIDE), reads the device ID first and refuses to write to another
board (STM32G473 `0x469` expected), then writes and verifies. Its messages are
in French on a French Windows and in English otherwise (`-Language fr|en`
forces one).

The `.hex` file is the Debug build of `firmware_validation`, configured in
`firmware_validation/Inc/app_config.h` as follows:

```c
#define APP_NEAI_MODEL_ENABLED  1U   /* embedded inference: the demo needs the prediction */
#define APP_NEAI_TARGET         0U   /* APP_NEAI_TARGET_ABSOLUTE, the model in AI_Model */
```

`APP_NEAI_TARGET` must match the library in `firmware_validation/AI_Model`
(55-input absolute model, from `preprocess_logs_ewma.py`): see the root
README. Rebuild the `.hex` after any firmware or model change:

```powershell
powershell -ExecutionPolicy Bypass -File .\demo\tools\build_firmware.ps1
```

The script copies the project to a temporary folder and builds it with the
STM32CubeIDE headless builder, so the repository is left untouched.

The tutorial sources are `tutorial/tutorial.html` (English) and
`tutorial/tutoriel.html` (French). They share `tutorial/tutorial.css`, the
screenshots of `tutorial/images/` and ST Core from `resources/fonts/`: keep
both languages in step when editing one. Regenerate the PDFs with Edge:

```powershell
$edge = "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe"
& $edge --headless=new --no-pdf-header-footer --print-to-pdf="$PWD\demo\0 - Tutorial.pdf" "$PWD\demo\tutorial\tutorial.html"
& $edge --headless=new --no-pdf-header-footer --print-to-pdf="$PWD\demo\0 - Tutoriel.pdf" "$PWD\demo\tutorial\tutoriel.html"
```

Check that each PDF still has 10 pages: a page that overflows pushes its end
onto an almost empty extra page. The A5 poster (`poster/poster.html`) is
printed the same way to `poster/Poster A5 - Virtual Temperature Sensor.pdf`.

## Prepare the board

1. Flash `firmware_validation` with `APP_NEAI_MODEL_ENABLED = 1` and the
   `APP_NEAI_TARGET` of the library, or simply run
   `1 - Flash the motor board.bat`, whose `.hex` has this configuration (see
   [validation/README.md](../validation/README.md)). If you use a Debug
   session, resume it (F8): the board must stream telemetry.
2. Switch on the bench power supply and the TB-200S brake controller: without
   the brake, the motor runs unloaded and barely heats up.
3. Close every other tool that uses the COM port (validation GUI, dashboard,
   serial terminal).

## Launch

**Stand-alone `.exe`** (no Python needed): double-click
`demo\dist\ST_Virtual_Temperature_Sensor.exe` (this is what the tutorial asks
presenters to do). It can be copied alone to
another Windows PC. A blue start-up image shows while it unpacks (about 3 s).
Windows SmartScreen may warn the first time, because the `.exe` is not signed.

**From the sources**:

```powershell
.\.venv\Scripts\python.exe .\demo\virtual_sensor_demo.py
```

The board is detected automatically: the demo picks the ST-LINK virtual COM
port, connects to it at 115200 baud, and reconnects by itself if the USB cable
is unplugged.

| Option (sources or `.exe`) | Effect |
|---|---|
| `--port COM5` | Use this port instead of automatic detection |
| `--simulate` | Simulated motor, no board needed (to rehearse a workshop) |
| `--windowed` | Start in a window instead of full screen |
| `--no-intro` | Skip the Bloom animation |
| `--no-record` | Do not save the session CSV |

Keyboard: `Space` starts or stops the motor, `F11` turns full screen on or
off, `Esc` leaves full screen, `Ctrl+R` clears the chart.

The ⚙ button (top right) opens the settings: manual port selection, automatic
detection, clear the chart, full screen, **Replay the intro**, **Open the
GitHub repository**, and **Exit the demo**.

## Behaviour

- **Safety stop**: when the firmware stops the motor (`#FAULT`, for example
  the 70 °C D6T limit), a white banner explains why (in place of the three
  steps) and the chart switches to *Cooling down*. The button offers *Start
  the motor* again. The firmware answers `ERR,THERMAL_PROTECTION` while the
  motor is still too hot.
- **B2 button**: a start or stop from the board button (`#B2,...`) is
  followed by the demo too. A motor already running when the demo starts is
  detected from the brake command reported in the telemetry: above 0.075 A
  (the firmware reports 0.05 A while stopped and while the motor launches).
- **Lost or damaged commands**: a `PROFILE` or `STOP` without answer is sent
  again (up to three attempts within 3 s), as is a command the firmware
  reports damaged (`ERR,RX_DAMAGED`).
- **Closing**: if the demo started the motor, closing it sends `STOP` first.
- **Recording**: each session is saved as `demo_session_*.csv`, in
  `demo/sessions/` from the sources or in a `sessions` folder next to the
  `.exe`. The format is the one of the validation GUI (with the DS18B20
  temperature and the model's ambient reference), so
  `validation/plot_validation_ia.py <file>` turns it into a report.
  `Ctrl+R` starts a new file.
- **Easter egg**: five quick clicks on the ST logo, or a click on the version
  line at the bottom of the settings, open the CV of the demo's author
  (`resources/cv.pdf`).

## Files

| Path | Role |
|---|---|
| `virtual_sensor_demo.py` | Interface (Tk canvas, matplotlib chart, GDI intro) |
| `sensor_core.py` | Logic without Tk: motor state machine, chart phases, board detection, serial link, simulation |
| `assets/` | ST brand source files the demo is built from |
| `resources/` | Screen-ready copies used at run time (fonts, logo, payoff, icon, splash, intro, CV) |
| `tools/build_resources.py` | Rebuilds `resources/` from `assets/` |
| `0 - Tutorial.pdf`, `0 - Tutoriel.pdf`, `tutorial/` | Presenter tutorial (English, French) and its HTML sources |
| `poster/` | A5 poster (HTML source and PDF) |
| `1 - Flash the motor board.bat`, `Simulation - rehearse without the bench.bat` | Double-click launchers used by the tutorial |
| `firmware/` | Ready-to-flash `.hex` and `flash_board.ps1` |
| `tools/build_firmware.ps1` | Rebuilds the `.hex` |
| `virtual_sensor_demo.spec`, `build_exe.bat` | PyInstaller build of the `.exe` |
| `dist/` | The built `.exe`, versioned so that a clone runs the demo without Python (`dist/sessions/` is ignored) |

## Rebuild

If `assets/` changes, regenerate the resources. The intro needs PyAV, which
only this step uses:

```powershell
python -m pip install av pillow
python .\demo\tools\build_resources.py
```

`cv.pdf` is not generated: it is versioned in `demo/resources/`.

Then build the `.exe`: double-click `demo\build_exe.bat`. It creates the
project `.venv` (from `requirements.txt`) and installs PyInstaller when they
are missing, then keeps its window open to show the result.

The result is `demo\dist\ST_Virtual_Temperature_Sensor.exe` (about 45 MB).
Commit it with the sources: the other PCs use it as is.
To keep start-up short, the spec leaves out files the demo never uses
(time zones, Tcl/Tk message catalogs, matplotlib icons and sample data).

## Tests

```powershell
.\.venv\Scripts\python.exe .\tests\unit\test_virtual_sensor_demo.py
```

They cover port detection, motor state changes (ACK, STOP, ERR, FAULT, B2,
missing or damaged commands), difference levels, phase tracking, the
simulated thermal model, and serial line routing. They do not check the visual
rendering, the `.exe`, or a real COM port.
