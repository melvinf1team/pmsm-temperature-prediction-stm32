from __future__ import annotations

import math
import queue
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

DEMO_DIR = Path(__file__).resolve().parents[2] / "demo"
if str(DEMO_DIR) not in sys.path:
    sys.path.insert(0, str(DEMO_DIR))

from sensor_core import (  # noqa: E402
    CONTROL_ACK_TIMEOUT_S,
    CONTROL_RETRY_INTERVAL_S,
    PHASE_COOLING,
    PHASE_RUNNING,
    START_COMMAND,
    STATE_COOLING,
    STATE_IDLE,
    STATE_RUNNING,
    STATE_STARTING,
    STATE_STOPPING,
    STOP_COMMAND,
    DemoController,
    MotorPhaseTracker,
    SerialLink,
    SimulatedMotorThermalModel,
    accuracy_level,
    find_board_port,
    format_clock,
)


def port(device: str, description: str = "", vid: int | None = None, manufacturer: str = "") -> SimpleNamespace:
    return SimpleNamespace(device=device, description=description, vid=vid, manufacturer=manufacturer,
                           product="", interface="")


class PortDetectionTest(unittest.TestCase):
    def test_prefers_stlink_virtual_com_port(self) -> None:
        ports = [
            port("COM1", "Communications Port (COM1)"),
            port("COM7", "USB Serial Device (COM7)", vid=0x0483),
            port("COM5", "STMicroelectronics STLink Virtual COM Port (COM5)", vid=0x0483,
                 manufacturer="STMicroelectronics"),
        ]
        self.assertEqual(find_board_port(ports), "COM5")

    def test_ignores_non_st_ports(self) -> None:
        self.assertIsNone(find_board_port([port("COM1", "Communications Port"), port("COM3", "Bluetooth link")]))
        self.assertIsNone(find_board_port([]))


class ControllerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.controller = DemoController(now=100.0)

    def test_start_then_ack_runs_motor_and_opens_running_phase(self) -> None:
        self.assertEqual(self.controller.request_start(101.0), START_COMMAND)
        self.assertEqual(self.controller.state, STATE_STARTING)
        self.assertIsNone(self.controller.request_start(101.1), "no double start while waiting")
        self.controller.on_control_line("ACK,PROFILE,VARIABLE_ALL", 101.2)
        self.assertEqual(self.controller.state, STATE_RUNNING)
        self.assertTrue(self.controller.started_by_gui)
        self.assertEqual(self.controller.phases.current, PHASE_RUNNING)

    def test_stop_keeps_session_and_opens_cooling_phase(self) -> None:
        self.controller.request_start(101.0)
        self.controller.on_control_line("ACK,PROFILE,VARIABLE_ALL", 101.2)
        self.controller.on_sample(110.0, 40.0, 40.3, 0.15)
        self.assertEqual(self.controller.request_stop(130.0), STOP_COMMAND)
        self.assertEqual(self.controller.state, STATE_STOPPING)
        self.controller.on_control_line("ACK,STOP", 130.1)
        self.assertEqual(self.controller.state, STATE_COOLING)
        self.assertFalse(self.controller.started_by_gui)
        self.controller.on_sample(131.0, 39.9, 40.1, 0.05)
        self.assertEqual(len(self.controller.samples), 2, "acquisition continues after STOP")
        kinds = [segment.kind for segment in self.controller.phases.segments]
        self.assertEqual(kinds, [PHASE_RUNNING, PHASE_COOLING])
        self.assertTrue(self.controller.can_start)

    def test_missing_ack_releases_the_button(self) -> None:
        self.controller.request_start(101.0)
        self.controller.tick(101.0 + CONTROL_ACK_TIMEOUT_S + 0.1)
        self.assertEqual(self.controller.state, STATE_IDLE)
        self.assertIsNone(self.controller.pending_command)
        self.assertIsNotNone(self.controller.notice)
        self.assertTrue(self.controller.can_start)

    def test_lost_command_is_sent_again_then_released(self) -> None:
        self.controller.request_start(101.0)
        self.assertIsNone(self.controller.tick(101.5))
        first_retry_s = 101.0 + CONTROL_RETRY_INTERVAL_S + 0.01
        self.assertEqual(self.controller.tick(first_retry_s), START_COMMAND)
        self.assertEqual(self.controller.tick(first_retry_s + CONTROL_RETRY_INTERVAL_S + 0.01), START_COMMAND)
        self.assertIsNone(self.controller.tick(101.0 + 2.95), "no more than the maximum attempts")
        self.assertEqual(self.controller.state, STATE_STARTING)
        self.controller.on_control_line("ACK,PROFILE,VARIABLE_ALL", 103.0)
        self.assertEqual(self.controller.state, STATE_RUNNING)
        self.assertIsNone(self.controller.notice)

    def test_damaged_command_is_sent_again_without_notice(self) -> None:
        self.controller.request_stop(101.0)  # not running: no stop to send
        self.controller.request_start(101.0)
        self.assertEqual(self.controller.on_control_line("ERR,RX_DAMAGED", 101.1), START_COMMAND)
        self.assertEqual(self.controller.on_control_line("ERR,UNKNOWN_COMMAND", 101.2), START_COMMAND)
        self.assertEqual(self.controller.state, STATE_STARTING)
        self.assertIsNone(self.controller.notice)
        # Attempts exhausted: the error is shown.
        self.assertIsNone(self.controller.on_control_line("ERR,BAD_PROFILE", 101.3))
        self.assertEqual(self.controller.state, STATE_IDLE)
        self.assertIsNotNone(self.controller.notice)

    def test_stop_is_sent_again_when_damaged(self) -> None:
        self.controller.request_start(101.0)
        self.controller.on_control_line("ACK,PROFILE,VARIABLE_ALL", 101.1)
        self.controller.request_stop(120.0)
        self.assertEqual(self.controller.on_control_line("ERR,RX_DAMAGED", 120.1), STOP_COMMAND)
        self.controller.on_control_line("ACK,STOP", 120.2)
        self.assertEqual(self.controller.state, STATE_COOLING)

    def test_running_load_confirms_a_start_whose_ack_was_lost(self) -> None:
        self.controller.request_start(101.0)
        self.controller.on_sample(101.5, 30.0, 30.1, 0.15)
        self.assertEqual(self.controller.state, STATE_RUNNING)
        self.assertTrue(self.controller.started_by_gui)
        self.assertIsNone(self.controller.tick(103.0))

    def test_launch_brake_command_does_not_confirm_a_start(self) -> None:
        # 0.05 A is reported while stopped and while the motor launches.
        self.controller.request_start(101.0)
        self.controller.on_sample(101.5, 30.0, 30.1, 0.05)
        self.assertEqual(self.controller.state, STATE_STARTING)
        self.controller.on_sample(102.0, 30.0, 30.1, 0.05)
        self.assertEqual(self.controller.state, STATE_STARTING)

    def test_thermal_protection_error_is_explained(self) -> None:
        self.controller.request_start(101.0)
        self.controller.on_control_line("ERR,THERMAL_PROTECTION", 101.1)
        self.assertEqual(self.controller.state, STATE_IDLE)
        self.assertIn("too hot", self.controller.notice.title)

    def test_fault_stops_motor_and_shows_safety_notice(self) -> None:
        self.controller.request_start(101.0)
        self.controller.on_control_line("ACK,PROFILE,VARIABLE_ALL", 101.1)
        self.controller.on_control_line("#FAULT,D6T_OVERTEMP,t_ms=1234", 150.0)
        self.assertEqual(self.controller.state, STATE_COOLING)
        self.assertEqual(self.controller.notice.title, "Motor stopped for safety")
        self.assertIn("70", self.controller.notice.detail)
        self.assertTrue(self.controller.can_start)

    def test_board_button_start_and_stop_are_followed(self) -> None:
        self.controller.on_control_line("#B2,START,random_rpm=3000-4000", 101.0)
        self.assertEqual(self.controller.state, STATE_RUNNING)
        self.assertFalse(self.controller.started_by_gui)
        self.controller.on_control_line("#B2,STOP,motor_off", 120.0)
        self.assertEqual(self.controller.state, STATE_COOLING)

    def test_running_motor_is_inferred_from_load(self) -> None:
        self.controller.on_sample(101.0, 35.0, 35.2, 0.15)
        self.assertEqual(self.controller.state, STATE_RUNNING)
        for step in range(5):
            self.controller.on_sample(102.0 + step, 35.0, 35.2, 0.05)
        self.assertEqual(self.controller.state, STATE_RUNNING, "grace period after a state change")
        for step in range(6):
            self.controller.on_sample(110.0 + step, 35.0, 35.2, 0.05)
        self.assertEqual(self.controller.state, STATE_COOLING)

    def test_late_load_sample_after_stop_does_not_restart(self) -> None:
        self.controller.request_start(101.0)
        self.controller.on_control_line("ACK,PROFILE,VARIABLE_ALL", 101.1)
        self.controller.request_stop(120.0)
        self.controller.on_control_line("ACK,STOP", 120.1)
        self.controller.on_sample(120.2, 41.0, 41.1, 0.15)
        self.assertEqual(self.controller.state, STATE_COOLING)

    def test_mae_and_reset(self) -> None:
        self.controller.on_sample(101.0, 30.0, 30.5, None)
        self.controller.on_sample(102.0, 30.0, 29.0, None)
        self.assertAlmostEqual(self.controller.mae_c, 0.75)
        self.assertAlmostEqual(self.controller.samples[-1].elapsed_s, 2.0)
        self.controller.reset_session(200.0)
        self.assertTrue(math.isnan(self.controller.mae_c))
        self.assertEqual(len(self.controller.samples), 0)

    def test_stop_ack_while_idle_is_harmless(self) -> None:
        self.controller.on_control_line("ACK,STOP", 101.0)
        self.assertEqual(self.controller.state, STATE_IDLE)
        self.assertEqual(self.controller.phases.segments, [])

    def test_stop_requested_during_start(self) -> None:
        self.controller.request_start(101.0)
        self.assertEqual(self.controller.request_stop(101.5), STOP_COMMAND)
        self.assertEqual(self.controller.state, STATE_STOPPING)
        self.controller.on_control_line("ACK,PROFILE,VARIABLE_ALL", 101.6)
        self.controller.on_control_line("ACK,STOP", 101.7)
        self.assertEqual(self.controller.state, STATE_COOLING)


class PhaseTrackerTest(unittest.TestCase):
    def test_segments_are_contiguous_and_clipped(self) -> None:
        tracker = MotorPhaseTracker()
        tracker.switch(PHASE_RUNNING, 10.0)
        tracker.switch(PHASE_RUNNING, 20.0)
        tracker.switch(PHASE_COOLING, 60.0)
        self.assertEqual(len(tracker.segments), 2)
        self.assertEqual(
            tracker.visible(30.0, 100.0),
            [(PHASE_RUNNING, 30.0, 60.0), (PHASE_COOLING, 60.0, 100.0)],
        )
        self.assertEqual(tracker.visible(0.0, 5.0), [])


class HelpersTest(unittest.TestCase):
    def test_accuracy_levels(self) -> None:
        self.assertEqual(accuracy_level(0.2), "EXCELLENT")
        self.assertEqual(accuracy_level(-0.99), "EXCELLENT")
        self.assertEqual(accuracy_level(1.0), "GOOD")
        self.assertEqual(accuracy_level(1.9), "GOOD")
        self.assertEqual(accuracy_level(2.5), "FAIR")
        self.assertEqual(accuracy_level(3.0), "FAIR")
        self.assertEqual(accuracy_level(3.1), "POOR")
        self.assertEqual(accuracy_level(math.nan), "WAITING")

    def test_format_clock(self) -> None:
        self.assertEqual(format_clock(0), "0:00")
        self.assertEqual(format_clock(192.4), "3:12")
        self.assertEqual(format_clock(3725), "1:02:05")


class SimulationTest(unittest.TestCase):
    def test_motor_heats_when_loaded_and_cools_when_stopped(self) -> None:
        model = SimulatedMotorThermalModel(ambient_c=24.0, seed=1)
        start = model.temperature_c
        for _ in range(1200):
            model.step(0.1, 0.15)
        hot = model.temperature_c
        self.assertGreater(hot, start + 10.0)
        for _ in range(1200):
            model.step(0.1, 0.05)
        self.assertLess(model.temperature_c, hot - 5.0)
        self.assertLess(abs(model.prediction_c - model.temperature_c), 1.0)


class FakeConnection:
    def __init__(self, chunks: list[bytes], done: threading.Event) -> None:
        self.chunks = chunks
        self.done = done
        self.writes: list[bytes] = []

    def read(self, _size: int) -> bytes:
        if self.chunks:
            return self.chunks.pop(0)
        self.done.set()
        raise OSError("device unplugged")

    def write(self, data: bytes) -> None:
        self.writes.append(data)

    def flush(self) -> None:
        pass

    def reset_input_buffer(self) -> None:
        pass

    def close(self) -> None:
        pass


class SerialLinkTest(unittest.TestCase):
    def test_routes_samples_and_control_lines_then_reports_unplug(self) -> None:
        events: queue.Queue = queue.Queue()
        done = threading.Event()
        connection = FakeConnection(
            [b"31.4;30.9;0.15;21.5;20.75\r\nACK,PRO", b"FILE,VARIABLE_ALL\r\ngarbage\r\n"], done
        )
        link = SerialLink(
            events,
            port_lister=lambda: [port("COM5", "STLink Virtual COM Port", vid=0x0483)],
            serial_factory=lambda **_kwargs: connection,
        )
        link.start()
        self.assertTrue(done.wait(3.0))
        received = []
        while True:
            try:
                received.append(events.get(timeout=1.0))
            except queue.Empty:
                break
            if received[-1][:2] == ("link", "disconnected"):
                break
        link.close()
        kinds = [event[0] for event in received]
        self.assertEqual(received[0], ("link", "connected", "COM5"))
        sample = next(event for event in received if event[0] == "sample")
        self.assertEqual(sample[2:], (31.4, 30.9, 0.15, 21.5, 20.75))
        control = next(event for event in received if event[0] == "control")
        self.assertEqual(control[2], "ACK,PROFILE,VARIABLE_ALL")
        self.assertIn("invalid", kinds)
        self.assertEqual(received[-1][:2], ("link", "disconnected"))


if __name__ == "__main__":
    unittest.main()
