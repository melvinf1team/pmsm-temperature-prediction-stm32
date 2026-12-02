"""Board-independent logic of the Virtual Temperature Sensor demo.

Nothing here depends on Tk: motor state machine, chart phases, board
detection, serial link with automatic reconnection, and a simulated motor for
rehearsals. ``virtual_sensor_demo.py`` builds the interface on top of it.

Serial parsing, error and MAE computation, and CSV recording come from
``validation/test/temperature_validation_gui.py``; fault decoding comes from
``datalogging/fault_diagnostics.py``.
"""

from __future__ import annotations

import math
import queue
import random
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

DEMO_DIRECTORY = Path(__file__).resolve().parent
REPOSITORY_DIRECTORY = DEMO_DIRECTORY.parent
for _shared_directory in (
    REPOSITORY_DIRECTORY / "validation" / "test",
    REPOSITORY_DIRECTORY / "datalogging",
):
    if _shared_directory.is_dir() and str(_shared_directory) not in sys.path:
        sys.path.insert(0, str(_shared_directory))

from temperature_validation_gui import (  # noqa: E402  (needs the path above)
    BAUD_RATE,
    CONTROL_ACK_TIMEOUT_S,
    CONTROL_MAX_ATTEMPTS,
    CONTROL_RETRY_INTERVAL_S,
    SERIAL_RETRY_DELAY_S,
    SERIAL_TRANSIENT_RETRY_LIMIT,
    STALE_DATA_SECONDS,
    CsvSessionRecorder,
    SessionAccumulator,
    ValidationSample,
    format_one_decimal,
    is_retryable_control_error,
    is_transient_serial_error,
    parse_control_response,
    optional_float,
    parse_validation_line,
)
from fault_diagnostics import describe_motor_fault  # noqa: E402
import serial  # noqa: E402
from serial.tools import list_ports  # noqa: E402

__all__ = [
    "CsvSessionRecorder",
    "STALE_DATA_SECONDS",
    "ValidationSample",
    "format_one_decimal",
    "list_ports",
]

DEMO_PROFILE_TOKEN = "VARIABLE_ALL"
START_COMMAND = f"PROFILE,{DEMO_PROFILE_TOKEN}\n".encode("ascii")
STOP_COMMAND = b"STOP\n"

STATE_IDLE = "idle"
STATE_STARTING = "starting"
STATE_RUNNING = "running"
STATE_STOPPING = "stopping"
STATE_COOLING = "cooling"

PHASE_RUNNING = "running"
PHASE_COOLING = "cooling"

# TB-200S brake command: 0.05 A while stopped and during launch, 0.10-0.20 A
# once VARIABLE_ALL runs. Above this value the firmware drives the motor.
LOAD_RUNNING_THRESHOLD_A = 0.075
# Telemetry-based state inference (motor started or stopped outside the GUI).
LOAD_STOP_DEBOUNCE_S = 3.0
STATE_INFERENCE_GRACE_S = 8.0

# Absolute-error levels shown to the audience: < 1 °C, < 2 °C, up to 3 °C, above.
ACCURACY_THRESHOLDS = ((1.0, "EXCELLENT"), (2.0, "GOOD"), (3.0, "FAIR"))
ACCURACY_POOR = "POOR"
ACCURACY_WAITING = "WAITING"

SESSION_MAX_POINTS = 200_000
PORT_SCAN_INTERVAL_S = 2.0
SERIAL_READ_TIMEOUT_S = 0.25
ST_USB_VENDOR_ID = 0x0483

FRIENDLY_FAULTS = {
    "D6T_OVERTEMP": "The motor reached its 70 °C temperature limit.",
    "D6T_UNAVAILABLE": "The infrared temperature sensor stopped answering.",
    "HARD_OVERCURRENT": "The motor current went above its safety limit.",
    "OVERSPEED": "The motor turned faster than its safety limit.",
}
FRIENDLY_ERRORS = {
    "ERR,THERMAL_PROTECTION": (
        "The motor is still too hot",
        "Let it cool down for a moment, then press Start the motor again.",
    ),
    "ERR,PROFILE_REJECTED": (
        "The board could not start the motor",
        "Wait a few seconds, then press Start the motor again.",
    ),
}


@dataclass(frozen=True)
class Notice:
    """Banner message shown under the header."""

    title: str
    detail: str = ""


@dataclass
class PhaseSegment:
    kind: str
    start_s: float
    end_s: float | None = None


def accuracy_level(error_c: float) -> str:
    """Return the public accuracy label for an absolute error in °C."""
    error = abs(float(error_c))
    if not math.isfinite(error):
        return ACCURACY_WAITING
    for upper_bound, label in ACCURACY_THRESHOLDS:
        if error < upper_bound:
            return label
    if error <= ACCURACY_THRESHOLDS[-1][0]:
        return ACCURACY_THRESHOLDS[-1][1]
    return ACCURACY_POOR


def format_clock(seconds: float) -> str:
    """Format a duration as m:ss (or h:mm:ss beyond one hour)."""
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def port_score(port: object) -> int:
    """Score how likely a COM port is the ST-LINK virtual COM port of the board."""
    text = " ".join(
        str(getattr(port, attribute, "") or "")
        for attribute in ("description", "manufacturer", "product", "interface")
    ).casefold()
    score = 0
    if "stlink" in text or "st-link" in text:
        score += 4
    if "stmicroelectronics" in text:
        score += 2
    if getattr(port, "vid", None) == ST_USB_VENDOR_ID:
        score += 1
    return score


def find_board_port(ports: object) -> str | None:
    """Return the most likely board port, or None when no ST port is present."""
    best_device: str | None = None
    best_score = 0
    for port in ports:  # type: ignore[attr-defined]
        score = port_score(port)
        if score > best_score:
            best_device = str(port.device)
            best_score = score
    return best_device


class MotorPhaseTracker:
    """Contiguous motor phases on the session time axis, for chart shading."""

    def __init__(self) -> None:
        self.segments: list[PhaseSegment] = []

    def clear(self) -> None:
        self.segments.clear()

    @property
    def current(self) -> str | None:
        if self.segments and self.segments[-1].end_s is None:
            return self.segments[-1].kind
        return None

    def switch(self, kind: str, at_s: float) -> None:
        if self.segments and self.segments[-1].end_s is None:
            if self.segments[-1].kind == kind:
                return
            self.segments[-1].end_s = max(at_s, self.segments[-1].start_s)
        self.segments.append(PhaseSegment(kind, at_s))

    def visible(self, t_min: float, t_max: float) -> list[tuple[str, float, float]]:
        visible: list[tuple[str, float, float]] = []
        for segment in self.segments:
            end_s = t_max if segment.end_s is None else segment.end_s
            if end_s <= t_min or segment.start_s >= t_max:
                continue
            visible.append((segment.kind, max(segment.start_s, t_min), min(end_s, t_max)))
        return visible


class DemoController:
    """Motor state, samples and phases of the demo, without any Tk dependency.

    Every method takes ``now`` (``time.monotonic()`` seconds) so that tests can
    drive the controller without waiting.
    """

    def __init__(self, now: float) -> None:
        self.state = STATE_IDLE
        self.state_since_s = now
        self.state_before_command = STATE_IDLE
        self.pending_command: str | None = None
        self.pending_since_s: float | None = None
        self.pending_bytes: bytes | None = None
        self.pending_attempts = 0
        self.pending_sent_s: float | None = None
        self.started_by_gui = False
        self.notice: Notice | None = None
        self.phases = MotorPhaseTracker()
        self.samples: deque[ValidationSample] = deque(maxlen=SESSION_MAX_POINTS)
        self.accumulator = SessionAccumulator()
        self.latest: ValidationSample | None = None
        self.last_sample_s: float | None = None
        self.zero_load_since_s: float | None = None
        self.origin_s = now
        self.reset_session(now)

    # ---- session ----------------------------------------------------------
    def reset_session(self, now: float) -> None:
        """Clear the chart and MAE; the motor state is kept."""
        self.origin_s = now
        self.samples.clear()
        self.accumulator.reset()
        self.accumulator.started_at_s = now
        self.latest = None
        self.phases.clear()
        if self.state in (STATE_RUNNING, STATE_STOPPING):
            self.phases.switch(PHASE_RUNNING, 0.0)
        elif self.state == STATE_COOLING:
            self.phases.switch(PHASE_COOLING, 0.0)

    def elapsed(self, now: float) -> float:
        return max(0.0, now - self.origin_s)

    def is_stale(self, now: float) -> bool:
        return self.last_sample_s is None or (now - self.last_sample_s) > STALE_DATA_SECONDS

    @property
    def mae_c(self) -> float:
        if self.accumulator.count == 0:
            return math.nan
        return self.accumulator.total_absolute_error_c / self.accumulator.count

    # ---- buttons ----------------------------------------------------------
    @property
    def can_start(self) -> bool:
        return self.pending_command is None and self.state in (STATE_IDLE, STATE_COOLING)

    @property
    def can_stop(self) -> bool:
        return self.state in (STATE_RUNNING, STATE_STARTING) and self.pending_command != "stop"

    def request_start(self, now: float) -> bytes | None:
        if not self.can_start:
            return None
        self._begin_command("start", STATE_STARTING, now, START_COMMAND)
        return START_COMMAND

    def request_stop(self, now: float) -> bytes | None:
        if not self.can_stop:
            return None
        self._begin_command("stop", STATE_STOPPING, now, STOP_COMMAND)
        return STOP_COMMAND

    def command_not_sent(self) -> None:
        self._revert_command()
        self.notice = Notice(
            "The board cannot be reached",
            "Check the USB cable of the board, then try again.",
        )

    def _begin_command(self, command: str, state: str, now: float, data: bytes) -> None:
        if self.pending_command is None:
            self.state_before_command = self.state
        self.pending_command = command
        self.pending_since_s = now
        self.pending_bytes = data
        self.pending_attempts = 1
        self.pending_sent_s = now
        self.state = state
        self.notice = None

    def _clear_pending(self) -> None:
        self.pending_command = None
        self.pending_since_s = None
        self.pending_bytes = None
        self.pending_attempts = 0
        self.pending_sent_s = None

    def _revert_command(self) -> None:
        self.state = self.state_before_command
        self._clear_pending()

    def _retry(self, now: float) -> bytes | None:
        """Bytes to send again for the pending command, or None."""
        if self.pending_bytes is None or self.pending_attempts >= CONTROL_MAX_ATTEMPTS:
            return None
        self.pending_attempts += 1
        self.pending_sent_s = now
        return self.pending_bytes

    def tick(self, now: float) -> bytes | None:
        """Send a lost command again, or release it when it got no ACK/ERR in time."""
        if self.pending_command is None or self.pending_since_s is None:
            return None
        if (now - self.pending_since_s) <= CONTROL_ACK_TIMEOUT_S:
            sent_s = self.pending_since_s if self.pending_sent_s is None else self.pending_sent_s
            if (now - sent_s) >= CONTROL_RETRY_INTERVAL_S:
                return self._retry(now)
            return None
        self._revert_command()
        self.notice = Notice(
            "The board did not answer",
            "Check that the board runs the validation firmware, then try again.",
        )
        return None

    def on_link_lost(self) -> None:
        if self.pending_command is not None:
            self._revert_command()

    # ---- firmware lines ---------------------------------------------------
    def on_control_line(self, line: str, now: float) -> bytes | None:
        """Follow a firmware line; return bytes to send again, if any."""
        line = line.strip()
        if line.startswith("#FAULT,"):
            reason, _detail = describe_motor_fault(line)
            self._enter_cooling(now)
            self.notice = Notice(
                "Motor stopped for safety",
                FRIENDLY_FAULTS.get(reason, f"A protection stopped the motor ({reason})."),
            )
            return
        if line.startswith(("#PROFILE,START", "#B2,START")):
            self.started_by_gui = self.started_by_gui or self.pending_command == "start"
            self._enter_running(now)
            return
        if line.startswith("#B2,STOP"):
            self._enter_cooling(now)
            return
        if line.startswith("#"):
            return

        kind, _token = parse_control_response(line)
        if kind == "profile_ack":
            self.started_by_gui = True
            self._enter_running(now)
        elif kind == "stop_ack":
            was_driving = self.state in (STATE_RUNNING, STATE_STARTING) or (
                self.state == STATE_STOPPING
                and self.state_before_command in (STATE_RUNNING, STATE_STARTING)
            )
            if was_driving:
                self._enter_cooling(now)
            elif self.pending_command == "stop":
                self._revert_command()
        elif kind == "error":
            if self.pending_command is not None and is_retryable_control_error(line):
                retry = self._retry(now)
                if retry is not None:
                    return retry
            if self.pending_command is not None:
                self._revert_command()
            title, detail = FRIENDLY_ERRORS.get(
                line, ("The board refused the command", line)
            )
            self.notice = Notice(title, detail)
        return None

    def on_sample(
        self,
        now: float,
        actual_c: float,
        predicted_c: float,
        load_setpoint_a: float | None,
        ambient_c: float | None = None,
        ambient_ref_c: float | None = None,
    ) -> ValidationSample:
        load = optional_float(load_setpoint_a)
        sample = self.accumulator.add(
            now, actual_c, predicted_c, load, optional_float(ambient_c), optional_float(ambient_ref_c)
        )
        self.samples.append(sample)
        self.latest = sample
        self.last_sample_s = now
        if (
            self.pending_command == "start"
            and math.isfinite(load)
            and load > LOAD_RUNNING_THRESHOLD_A
        ):
            # The motor runs: the ACK was lost on the link.
            self.started_by_gui = True
            self._enter_running(now)
        self._infer_state_from_load(now, load)
        return sample

    def _infer_state_from_load(self, now: float, load_a: float) -> None:
        """Follow a motor started or stopped without an ACK (B2, earlier session)."""
        if not math.isfinite(load_a):
            return
        settled = (now - self.state_since_s) >= STATE_INFERENCE_GRACE_S
        if load_a > LOAD_RUNNING_THRESHOLD_A:
            self.zero_load_since_s = None
            if self.pending_command is None and self.state in (STATE_IDLE, STATE_COOLING):
                if self.state == STATE_IDLE or settled:
                    self._enter_running(now)
            return
        if self.zero_load_since_s is None:
            self.zero_load_since_s = now
        if (
            self.state == STATE_RUNNING
            and self.pending_command is None
            and settled
            and (now - self.zero_load_since_s) >= LOAD_STOP_DEBOUNCE_S
        ):
            self._enter_cooling(now)

    def _enter_running(self, now: float) -> None:
        self._clear_pending()
        self.notice = None
        if self.state != STATE_RUNNING:
            self.state = STATE_RUNNING
            self.state_since_s = now
        self.phases.switch(PHASE_RUNNING, self.elapsed(now))

    def _enter_cooling(self, now: float) -> None:
        self._clear_pending()
        self.started_by_gui = False
        if self.state != STATE_COOLING:
            self.state = STATE_COOLING
            self.state_since_s = now
            self.phases.switch(PHASE_COOLING, self.elapsed(now))


# --------------------------------------------------------------------------
# Board links: real serial port, or simulation
# --------------------------------------------------------------------------
class SerialLink:
    """Find the board, read its telemetry and reconnect after an unplug.

    Events put on ``events``:
    ``("link", "connected", port)``, ``("link", "disconnected", port, reason)``,
    ``("link", "error", port, message)``, ``("sample", t, actual, predicted, load)``,
    ``("control", t, line)`` and ``("invalid",)``.
    """

    simulated = False

    def __init__(
        self,
        events: queue.Queue,
        forced_port: str | None = None,
        *,
        port_lister=list_ports.comports,
        serial_factory=serial.Serial,
    ) -> None:
        self.events = events
        self.forced_port = forced_port
        self.port_lister = port_lister
        self.serial_factory = serial_factory
        self._lock = threading.Lock()
        self._connection = None
        self._stop_event = threading.Event()
        self._reconnect_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="demo-serial", daemon=True)
        self._thread.start()

    def set_forced_port(self, port: str | None) -> None:
        self.forced_port = port
        self._reconnect_event.set()

    def write(self, data: bytes) -> bool:
        with self._lock:
            connection = self._connection
            if connection is None:
                return False
            try:
                connection.write(data)
                connection.flush()
            except Exception:
                return False
        return True

    def close(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        with self._lock:
            connection, self._connection = self._connection, None
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass

    def _run(self) -> None:
        while not self._stop_event.is_set():
            self._reconnect_event.clear()
            port = self.forced_port
            if port is None:
                try:
                    port = find_board_port(self.port_lister())
                except Exception:
                    port = None
            if port is None:
                self._stop_event.wait(PORT_SCAN_INTERVAL_S)
                continue
            try:
                connection = self.serial_factory(
                    port=port,
                    baudrate=BAUD_RATE,
                    timeout=SERIAL_READ_TIMEOUT_S,
                    write_timeout=1.0,
                )
                self._stop_event.wait(0.2)
                connection.reset_input_buffer()
            except Exception as exc:
                self.events.put(("link", "error", port, str(exc)))
                self._stop_event.wait(PORT_SCAN_INTERVAL_S)
                continue

            with self._lock:
                self._connection = connection
            self.events.put(("link", "connected", port))
            reason = self._read_loop(connection)
            with self._lock:
                self._connection = None
            try:
                connection.close()
            except Exception:
                pass
            if self._stop_event.is_set():
                break
            self.events.put(("link", "disconnected", port, reason))
            if not self._reconnect_event.is_set():
                self._stop_event.wait(PORT_SCAN_INTERVAL_S)

    def _read_loop(self, connection) -> str:
        buffer = b""
        transient_errors = 0
        while not self._stop_event.is_set():
            if self._reconnect_event.is_set():
                return "port changed"
            try:
                chunk = connection.read(512)
            except Exception as exc:
                if is_transient_serial_error(exc) and transient_errors < SERIAL_TRANSIENT_RETRY_LIMIT:
                    transient_errors += 1
                    if self._stop_event.wait(SERIAL_RETRY_DELAY_S):
                        break
                    continue
                return str(exc)
            transient_errors = 0
            if not chunk:
                continue
            buffer += chunk
            while b"\n" in buffer:
                raw_line, buffer = buffer.split(b"\n", 1)
                self._dispatch_line(raw_line, time.monotonic())
            if len(buffer) > 4096:
                buffer = b""
        return "closed"

    def _dispatch_line(self, raw_line: bytes, now: float) -> None:
        line = raw_line.strip()
        if not line:
            return
        if line.startswith((b"ACK,", b"ERR,", b"#")):
            self.events.put(("control", now, line.decode("ascii", errors="replace")))
            return
        try:
            frame = parse_validation_line(line)
        except ValueError:
            self.events.put(("invalid",))
            return
        self.events.put(("sample", now, *frame))


class SimulatedMotorThermalModel:
    """First-order motor heating/cooling with a lagging, slightly noisy AI estimate.

    Time constants are shortened so that a full heat/cool cycle fits in a few
    minutes of rehearsal.
    """

    HEAT_TAU_S = 140.0
    COOL_TAU_S = 180.0
    # Rise per ampere of TB-200S brake command: ~30 degC at the 0.15 A average.
    HEAT_GAIN_C_PER_A = 200.0
    AI_LAG_TAU_S = 5.0

    def __init__(self, ambient_c: float = 24.0, seed: int | None = None) -> None:
        self.ambient_c = ambient_c
        self.temperature_c = ambient_c + 1.5
        self.prediction_c = self.temperature_c
        self.elapsed_s = 0.0
        self.rng = random.Random(seed)

    def target_c(self, load_a: float) -> float:
        if load_a <= LOAD_RUNNING_THRESHOLD_A:
            return self.ambient_c
        return self.ambient_c + self.HEAT_GAIN_C_PER_A * load_a

    def step(self, dt_s: float, load_a: float) -> tuple[float, float]:
        self.elapsed_s += dt_s
        tau = self.HEAT_TAU_S if load_a > LOAD_RUNNING_THRESHOLD_A else self.COOL_TAU_S
        target = self.target_c(load_a)
        self.temperature_c += (target - self.temperature_c) * (1.0 - math.exp(-dt_s / tau))
        self.prediction_c += (self.temperature_c - self.prediction_c) * (
            1.0 - math.exp(-dt_s / self.AI_LAG_TAU_S)
        )
        measured = round(self.temperature_c + self.rng.gauss(0.0, 0.05), 1)
        bias = 0.22 * math.sin(self.elapsed_s / 37.0)
        predicted = self.prediction_c + bias + self.rng.gauss(0.0, 0.08)
        return measured, predicted


class SimulatedBoard:
    """Stand-in for the board: answers START/STOP and streams 10 Hz telemetry."""

    simulated = True
    SAMPLE_PERIOD_S = 0.1
    # VARIABLE_ALL keeps the TB-200S at 0.05 A while the motor launches, and
    # the firmware reports 0.05 A while it is stopped.
    LAUNCH_DURATION_S = 3.0
    IDLE_LOAD_A = 0.05
    MIN_LOAD_A = 0.10
    MAX_LOAD_A = 0.20

    def __init__(self, events: queue.Queue, seed: int | None = None) -> None:
        self.events = events
        self.model = SimulatedMotorThermalModel(seed=seed)
        self.rng = random.Random(seed)
        self.forced_port: str | None = None
        self._commands: queue.Queue[bytes] = queue.Queue()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.running = False
        self.run_elapsed_s = 0.0
        self.load_a = self.IDLE_LOAD_A
        self.next_load_change_s = 0.0

    def start(self) -> None:
        self.events.put(("link", "connected", "Simulation"))
        self._thread = threading.Thread(target=self._run, name="demo-simulation", daemon=True)
        self._thread.start()

    def set_forced_port(self, port: str | None) -> None:
        self.forced_port = port

    def write(self, data: bytes) -> bool:
        self._commands.put(data)
        return True

    def close(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)

    def _handle_command(self, data: bytes, now: float) -> None:
        command = data.decode("ascii", errors="replace").strip()
        if command == START_COMMAND.decode().strip():
            self.running = True
            self.run_elapsed_s = 0.0
            self.next_load_change_s = 0.0
            self.events.put(("control", now, f"ACK,PROFILE,{DEMO_PROFILE_TOKEN}"))
        elif command == "STOP":
            self.running = False
            self.events.put(("control", now, "ACK,STOP"))
        else:
            self.events.put(("control", now, "ERR,UNKNOWN_COMMAND"))

    def _current_load(self, dt_s: float) -> float:
        if not self.running:
            return self.IDLE_LOAD_A
        self.run_elapsed_s += dt_s
        if self.run_elapsed_s < self.LAUNCH_DURATION_S:
            return self.IDLE_LOAD_A
        if self.run_elapsed_s >= self.next_load_change_s:
            self.load_a = round(self.rng.uniform(self.MIN_LOAD_A, self.MAX_LOAD_A), 2)
            self.next_load_change_s = self.run_elapsed_s + self.rng.uniform(2.0, 5.0)
        return self.load_a

    def _run(self) -> None:
        previous = time.monotonic()
        while not self._stop_event.wait(self.SAMPLE_PERIOD_S):
            now = time.monotonic()
            while True:
                try:
                    self._handle_command(self._commands.get_nowait(), now)
                except queue.Empty:
                    break
            dt_s = now - previous
            previous = now
            load_a = self._current_load(dt_s)
            measured, predicted = self.model.step(dt_s, load_a)
            ambient_c = self.model.ambient_c
            self.events.put(("sample", now, measured, predicted, load_a, ambient_c, ambient_c))


