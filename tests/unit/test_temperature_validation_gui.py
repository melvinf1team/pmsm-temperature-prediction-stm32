from __future__ import annotations

import math
import queue
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

VALIDATION_GUI_DIR = Path(__file__).resolve().parents[2] / "validation" / "test"
if str(VALIDATION_GUI_DIR) not in sys.path:
    sys.path.insert(0, str(VALIDATION_GUI_DIR))

from temperature_validation_gui import (
    CsvSessionRecorder,
    FaultReportCollector,
    PROFILE_ALL_VARIABLE,
    PROFILE_COLLECT_ONLY,
    PROFILE_STABLE,
    PROFILE_VARIABLE_LOAD,
    PROFILE_VARIABLE_SPEED,
    SessionAccumulator,
    TemperatureValidationApp,
    build_profile_command,
    csv_sample_row,
    is_transient_serial_error,
    normalize_profile,
    parse_control_response,
    parse_validation_line,
)


class FakeSerialConnection:
    def __init__(self, stop_event: threading.Event, responses: list[bytes | Exception]) -> None:
        self.stop_event = stop_event
        self.responses = responses
        self.writes: list[bytes] = []
        self.closed = False

    def read(self, _size: int) -> bytes:
        if not self.responses:
            self.stop_event.set()
            return b""
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def write(self, payload: bytes) -> int:
        self.writes.append(payload)
        return len(payload)

    def flush(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


class DummyWidget:
    def configure(self, **_kwargs: object) -> None:
        return None


class SerialRecoveryTests(unittest.TestCase):
    def test_clear_comm_error_is_transient(self) -> None:
        error = Exception(
            "ClearCommError failed "
            "(PermissionError(13, 'The device does not recognize the command.', None, 22))"
        )

        self.assertTrue(is_transient_serial_error(error))
        self.assertFalse(is_transient_serial_error(Exception("Port is already open")))

    def test_reader_recovers_after_clear_comm_error(self) -> None:
        stop_event = threading.Event()
        connection = FakeSerialConnection(
            stop_event,
            [Exception("ClearCommError failed"), b"31.5;32.25\n"],
        )
        app = SimpleNamespace(events=queue.Queue())

        TemperatureValidationApp.serial_reader_loop(app, connection, stop_event, 4)

        warning_event = app.events.get_nowait()
        sample_event = app.events.get_nowait()
        self.assertEqual(warning_event[0], "serial_warning")
        self.assertEqual(sample_event[0], "sample")
        self.assertEqual(sample_event[1][0], 4)
        self.assertEqual(sample_event[1][2:], (31.5, 32.25, None, None, None))

    def test_reader_accepts_load_aware_frame_and_separates_profile_ack(self) -> None:
        stop_event = threading.Event()
        connection = FakeSerialConnection(
            stop_event,
            [b"ACK,PROFILE,STABLE\n31.5;32.25;0.125;21.5;20.75\n"],
        )
        app = SimpleNamespace(events=queue.Queue())

        TemperatureValidationApp.serial_reader_loop(app, connection, stop_event, 7)

        control_event = app.events.get_nowait()
        sample_event = app.events.get_nowait()
        self.assertEqual(control_event, ("control", (7, "ACK,PROFILE,STABLE")))
        self.assertEqual(sample_event[0], "sample")
        self.assertEqual(sample_event[1][0], 7)
        self.assertEqual(sample_event[1][2:], (31.5, 32.25, 0.125, 21.5, 20.75))


class ProfileProtocolTests(unittest.TestCase):
    def test_builds_the_four_profile_commands(self) -> None:
        expected_commands = {
            PROFILE_STABLE: b"PROFILE,STABLE\n",
            PROFILE_VARIABLE_LOAD: b"PROFILE,VARIABLE_LOAD\n",
            PROFILE_VARIABLE_SPEED: b"PROFILE,VARIABLE_SPEED\n",
            PROFILE_ALL_VARIABLE: b"PROFILE,VARIABLE_ALL\n",
        }
        for profile, expected in expected_commands.items():
            with self.subTest(profile=profile):
                self.assertEqual(build_profile_command(profile), expected)

    def test_collect_only_builds_no_command(self) -> None:
        self.assertIsNone(build_profile_command(PROFILE_COLLECT_ONLY))

    def test_profile_normalization_and_validation(self) -> None:
        self.assertEqual(normalize_profile(" variable LOAD "), PROFILE_VARIABLE_LOAD)
        with self.assertRaises(ValueError):
            build_profile_command("unsupported")

    def test_parses_profile_stop_and_error_responses(self) -> None:
        self.assertEqual(
            parse_control_response("ACK,PROFILE,VARIABLE_SPEED"),
            ("profile_ack", "VARIABLE_SPEED"),
        )
        self.assertEqual(parse_control_response(b"ACK,STOP\n"), ("stop_ack", None))
        self.assertEqual(parse_control_response("ERR,PROFILE"), ("error", None))

    def test_parser_accepts_two_field_lines(self) -> None:
        self.assertEqual(parse_validation_line("30;31"), (30.0, 31.0, None, None, None))
        self.assertEqual(parse_validation_line("30;31;0.2"), (30.0, 31.0, 0.2, None, None))
        with self.assertRaises(ValueError):
            parse_validation_line("30;31;0.3")

    def test_parser_reads_the_ds18b20_fields(self) -> None:
        self.assertEqual(
            parse_validation_line("30;31;0.15;21.25;20.5"), (30.0, 31.0, 0.15, 21.25, 20.5)
        )
        actual, predicted, load, ambient, reference = parse_validation_line("30;31;0.05;nan;20.5")
        self.assertTrue(math.isnan(ambient))
        self.assertEqual(reference, 20.5)
        with self.assertRaises(ValueError):
            parse_validation_line("30;31;0.15;21.25")


class CommandSafetyTests(unittest.TestCase):
    @staticmethod
    def make_disconnection_app(
        connection: FakeSerialConnection,
        *,
        gui_started_motor: bool,
    ) -> SimpleNamespace:
        return SimpleNamespace(
            serial_connection=connection,
            active_profile_token=None,
            pending_control_command=None,
            control_command_error=None,
            gui_started_motor=gui_started_motor,
            connection_generation=1,
            reader_stop_event=connection.stop_event,
            connect_button=DummyWidget(),
            port_combo=DummyWidget(),
            refresh_button=DummyWidget(),
            stop_automatic_export=lambda: None,
            cancel_fault_report_timer=lambda: None,
            fault_collector=FaultReportCollector(),
            motor_fault_text=None,
            update_profile_controls_state=lambda: None,
            set_status=lambda _text, _color: None,
        )

    def test_collect_only_launch_sends_no_command(self) -> None:
        statuses: list[str] = []
        app = SimpleNamespace(
            selected_profile=lambda: PROFILE_COLLECT_ONLY,
            gui_started_motor=False,
            set_status=lambda text, _color: statuses.append(text),
        )

        TemperatureValidationApp.launch_selected_profile(app)

        self.assertFalse(app.gui_started_motor)
        self.assertEqual(statuses, ["Collect only · no motor command sent"])

    def test_unanswered_command_releases_the_profile_buttons(self) -> None:
        refreshed: list[bool] = []
        app = SimpleNamespace(
            pending_control_command="PROFILE,STABLE",
            pending_control_sent_s=100.0,
            control_command_error=None,
            update_profile_controls_state=lambda: refreshed.append(True),
        )
        expire = TemperatureValidationApp.expire_pending_control_command
        self.assertFalse(expire(app, now=102.0))
        self.assertEqual(app.pending_control_command, "PROFILE,STABLE")
        self.assertTrue(expire(app, now=104.0))
        self.assertIsNone(app.pending_control_command)
        self.assertIn("PROFILE,STABLE", app.control_command_error)
        self.assertEqual(refreshed, [True])
        self.assertFalse(expire(app, now=200.0))

    def make_command_app(self) -> SimpleNamespace:
        stop_event = threading.Event()
        connection = FakeSerialConnection(stop_event, [])
        app = SimpleNamespace(
            serial_connection=connection,
            pending_control_command="PROFILE,STABLE",
            pending_control_sent_s=100.0,
            pending_control_last_sent_s=100.0,
            pending_control_bytes=b"PROFILE,STABLE\n",
            pending_control_attempts=1,
            control_command_error=None,
            motor_fault_text=None,
            active_profile_token=None,
            gui_started_motor=False,
            update_profile_controls_state=lambda: None,
            set_status=lambda _text, _color: None,
        )
        return app

    def test_unanswered_command_is_sent_again(self) -> None:
        app = self.make_command_app()
        expire = TemperatureValidationApp.expire_pending_control_command
        self.assertFalse(expire(app, now=100.5))
        self.assertEqual(app.serial_connection.writes, [])
        self.assertFalse(expire(app, now=101.0))
        self.assertFalse(expire(app, now=102.0))
        self.assertFalse(expire(app, now=102.9))
        self.assertEqual(app.serial_connection.writes, [b"PROFILE,STABLE\n"] * 2)
        self.assertTrue(expire(app, now=103.5))
        self.assertIsNone(app.pending_control_command)

    def test_damaged_command_is_sent_again_on_firmware_error(self) -> None:
        app = self.make_command_app()
        handle = TemperatureValidationApp.handle_control_response
        handle(app, "ERR,RX_DAMAGED")
        self.assertEqual(app.pending_control_command, "PROFILE,STABLE")
        self.assertIsNone(app.control_command_error)
        self.assertEqual(app.serial_connection.writes, [b"PROFILE,STABLE\n"])
        handle(app, "ACK,PROFILE,STABLE")
        self.assertIsNone(app.pending_control_command)
        self.assertEqual(app.active_profile_token, "STABLE")

    def test_other_firmware_error_is_reported_at_once(self) -> None:
        app = self.make_command_app()
        TemperatureValidationApp.handle_control_response(app, "ERR,THERMAL_PROTECTION")
        self.assertIsNone(app.pending_control_command)
        self.assertEqual(app.control_command_error, "ERR,THERMAL_PROTECTION")
        self.assertEqual(app.serial_connection.writes, [])

    def test_disconnect_does_not_stop_a_motor_started_outside_the_gui(self) -> None:
        connection = FakeSerialConnection(threading.Event(), [])
        app = self.make_disconnection_app(connection, gui_started_motor=False)

        TemperatureValidationApp.disconnect_serial(app)

        self.assertEqual(connection.writes, [])
        self.assertTrue(connection.closed)

    def test_disconnect_stops_a_profile_started_by_the_gui(self) -> None:
        connection = FakeSerialConnection(threading.Event(), [])
        app = self.make_disconnection_app(connection, gui_started_motor=True)

        TemperatureValidationApp.disconnect_serial(app)

        self.assertEqual(connection.writes, [b"STOP\n"])
        self.assertTrue(connection.closed)

    def test_serial_error_disconnect_does_not_attempt_a_new_command(self) -> None:
        connection = FakeSerialConnection(threading.Event(), [])
        app = self.make_disconnection_app(connection, gui_started_motor=True)

        TemperatureValidationApp.disconnect_serial(app, stop_owned_motor=False)

        self.assertEqual(connection.writes, [])


FAULT_LINE = (
    "#FAULT,MCSDK_FAULT,t_ms=450777,speed_mrpm=3485858,iq_ma=-39,id_ma=-27,"
    "load_ma=177,mc_now=0x0000,mc_occurred=0x0001"
)
DIAG_LINE = (
    "#FAULT_DIAG,break=0,peak_run_da=271,peak_recent_da=167,ocp_da=1100,trace_n=0,"
    "trace_period_us=62,foc_period_ns=62494,foc_max_ns=31000,foc_late_max_ns=13200,"
    "foc_overruns=1,foc_overrun_ns=30500,foc_overrun_late_ns=13200,quiet_timeouts=0"
)


class FirmwareFaultTests(unittest.TestCase):
    @staticmethod
    def make_app(directory: Path) -> TemperatureValidationApp:
        app = object.__new__(TemperatureValidationApp)
        app.pending_control_command = "PROFILE,STABLE"
        app.control_command_error = None
        app.active_profile_token = "STABLE"
        app.gui_started_motor = True
        app.motor_fault_text = None
        app.fault_collector = FaultReportCollector()
        app.fault_report_after_id = None
        app.last_fault_report_path = None
        app.automatic_export = SimpleNamespace(path=directory / "validation_ia_20261027_113719.csv")
        app.after = mock.Mock(return_value="after#1")
        app.after_cancel = mock.Mock()
        app.update_profile_controls_state = mock.Mock()
        app.set_status = mock.Mock()
        return app

    def test_fault_stops_the_motor_state_then_reports_its_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = self.make_app(Path(directory))

            TemperatureValidationApp.handle_control_response(app, FAULT_LINE)

            self.assertFalse(app.gui_started_motor)
            self.assertIsNone(app.active_profile_token)
            self.assertIsNone(app.pending_control_command)
            self.assertEqual(app.motor_fault_text, "Motor stopped by the firmware · MCSDK_FAULT")
            app.after.assert_called_once()

            TemperatureValidationApp.handle_control_response(app, DIAG_LINE)

            app.after_cancel.assert_called_once_with("after#1")
            self.assertIn("MCSDK_FAULT · FOC overrun: interrupt started late", app.motor_fault_text)
            self.assertIn(app.motor_fault_text, app.set_status.call_args.args[0])
            report = app.last_fault_report_path
            self.assertRegex(report.name, r"^validation_ia_20261027_113719_fault_\d{6}\.txt$")
            text = report.read_text(encoding="utf-8")
            self.assertIn("Verdict: FOC overrun: interrupt started late", text)
            self.assertIn(FAULT_LINE, text)
            self.assertIn(DIAG_LINE, text)
            self.assertFalse(app.fault_collector.active)

    def test_timeout_reports_a_firmware_without_diagnostic(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = self.make_app(Path(directory))
            TemperatureValidationApp.handle_control_response(app, FAULT_LINE)

            TemperatureValidationApp.report_fault_source(app)

            self.assertIn("No firmware diagnostic", app.motor_fault_text)

    def test_new_profile_ack_clears_the_fault(self) -> None:
        app = self.make_app(Path("."))
        app.motor_fault_text = "Motor stopped · MCSDK_FAULT"
        app.gui_started_motor = False

        TemperatureValidationApp.handle_control_response(app, "ACK,PROFILE,STABLE")

        self.assertIsNone(app.motor_fault_text)
        self.assertTrue(app.gui_started_motor)


class CsvSessionRecorderTests(unittest.TestCase):
    def test_recorder_writes_and_flushes_sample(self) -> None:
        sample = SessionAccumulator().add(10.0, 30.0, 31.25, 0.125)

        with tempfile.TemporaryDirectory() as directory:
            output_path = Path(directory) / "session.csv"
            recorder = CsvSessionRecorder(output_path)
            recorder.append(sample)

            lines_before_close = output_path.read_text(encoding="utf-8").splitlines()
            recorder.close()

        self.assertEqual(
            lines_before_close,
            [
                "elapsed_s;d6t_temp_c;predicted_temp_c;signed_error_c;"
                "absolute_error_c;cumulative_mae_c;load_setpoint_a;"
                "ds18b20_temp_c;ambient_ref_c",
                "0.000;30.000000;31.250000;1.250000;1.250000;1.250000;0.125000;NaN;NaN",
            ],
        )

    def test_recorder_writes_the_ds18b20_temperatures(self) -> None:
        sample = SessionAccumulator().add(10.0, 30.0, 31.25, 0.15, 21.5, 20.75)

        row = csv_sample_row(sample)

        self.assertEqual(row[-2:], ("21.500000", "20.750000"))


if __name__ == "__main__":
    unittest.main()
