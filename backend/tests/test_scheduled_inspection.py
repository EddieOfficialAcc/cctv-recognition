from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType
import unittest
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError, URLError
from uuid import uuid4

from PIL import Image

from app import scheduled_inspection as worker
from app.recorder import Recorder, RecorderAuthenticationError, RecorderError, RecorderSettings, cv2


class ScheduledInspectionTest(unittest.TestCase):
    def test_recorder_selection_filters_brand_in_database_query(self) -> None:
        connection = Mock()
        cursor = connection.cursor.return_value
        cursor.execute.return_value.fetchall.return_value = []
        with patch("app.scheduled_inspection.DatabaseSettings"), patch(
            "app.scheduled_inspection.connect", return_value=connection,
        ):
            worker._eligible_recorders(include_missing_addresses=True, brand="HIKVISION")
            sql, *parameters = cursor.execute.call_args.args
            self.assertIn("WHERE brand = ?", sql)
            self.assertEqual(parameters, ["HIKVISION"])
            worker._eligible_recorders(include_missing_addresses=True)
            self.assertIn("brand IN ('DAHAU', 'HIKVISION')", cursor.execute.call_args.args[0])

    def test_cli_delegates_to_shared_frontend_schedules_without_daily_trigger(self) -> None:
        with patch.dict(
            "os.environ", {
                "SCHEDULED_INSPECTION_ENABLED": "true",
                "SCHEDULED_INSPECTION_DAHAU_PASSWORD": "test-only",
                "SNAPSHOT_ANALYSIS_WORKER_ENABLED": "true",
            }, clear=True,
        ), patch("app.scheduled_inspection._run") as run, patch(
            "app.review_schedules.ReviewScheduler",
        ) as scheduler, patch("app.snapshot_analysis.AnalysisWorker") as analysis, patch(
            "app.scheduled_inspection.clock.sleep", side_effect=KeyboardInterrupt,
        ):
            with self.assertRaises(KeyboardInterrupt):
                worker.main()
        scheduler.return_value.start.assert_called_once()
        scheduler.return_value.stop.assert_called_once()
        analysis.return_value.start.assert_called_once()
        analysis.return_value.stop.assert_called_once()
        run.assert_not_called()

    def test_snapshot_uses_each_recorder_address_and_channel(self) -> None:
        with patch("app.recorder.build_opener") as build_opener:
            opener = build_opener.return_value
            opener.open.return_value.__enter__.return_value.read.return_value = b"snapshot"
            self.assertEqual(Recorder("192.0.2.1:8081", "admin", "test-only").snapshot(2), b"snapshot")
            self.assertEqual(Recorder("192.0.2.2", "admin", "test-only").snapshot(1), b"snapshot")
        self.assertEqual(opener.open.call_args_list, [
            call("http://192.0.2.1:8081/cgi-bin/snapshot.cgi?channel=2", timeout=10),
            call("http://192.0.2.2:81/cgi-bin/snapshot.cgi?channel=1", timeout=10),
        ])

    def test_recorder_defers_http_setup_until_capture_and_reuses_it(self) -> None:
        with patch("app.recorder.build_opener") as build_opener:
            build_opener.return_value.open.return_value.__enter__.return_value.read.return_value = b"snapshot"
            recorder = Recorder("192.0.2.1:81", "admin", "test-only")
            build_opener.assert_not_called()
            self.assertEqual(recorder.snapshot(1), b"snapshot")
            self.assertEqual(recorder.snapshot(2), b"snapshot")
            build_opener.assert_called_once()

    def test_hikvision_snapshot_uses_isapi_picture_endpoint(self) -> None:
        with patch("app.recorder.build_opener") as build_opener:
            opener = build_opener.return_value
            opener.open.return_value.__enter__.return_value.read.return_value = b"hikvision-snapshot"
            self.assertEqual(
                Recorder("192.0.2.10:81", "admin", "test-only", "HIKVISION").snapshot(3),
                b"hikvision-snapshot",
            )
        opener.open.assert_called_once_with(
            "http://192.0.2.10:81/ISAPI/Streaming/channels/301/picture",
            timeout=10,
        )

    def test_scheduled_connection_fallback_reuses_rtsp_only_for_this_recorder_instance(self) -> None:
        for brand in ("HIKVISION", "DAHAU"):
            with self.subTest(brand=brand), patch(
                "app.recorder.RecorderSettings",
                return_value=RecorderSettings(_env_file=None, rtsp_stream="sub"),
            ), patch("app.recorder.build_opener") as opener, patch(
                "app.recorder.Recorder._rtsp_snapshot", return_value=b"fresh-jpeg",
            ) as rtsp:
                opener.return_value.open.side_effect = URLError("connection refused")
                recorder = Recorder("192.0.2.10:81", "admin", "test-only", brand)
                with self.assertLogs("app.recorder", level="WARNING"):
                    self.assertEqual(recorder.snapshot(1, allow_rtsp_fallback=True), b"fresh-jpeg")
                self.assertEqual(recorder.snapshot(2, allow_rtsp_fallback=True), b"fresh-jpeg")
                opener.return_value.open.assert_called_once()
                self.assertEqual(rtsp.call_args_list, [call(1), call(2)])
                self.assertEqual((recorder.capture_source, recorder.capture_stream), ("rtsp", "sub"))
                fresh = Recorder("192.0.2.10:81", "admin", "test-only", brand)
                self.assertEqual(fresh.capture_source, "snapshot_api")

    def test_http_connection_fallback_requires_scheduled_opt_in_and_enabled_setting(self) -> None:
        for allowed, enabled in ((False, True), (True, False)):
            with self.subTest(allowed=allowed, enabled=enabled), patch(
                "app.recorder.RecorderSettings",
                return_value=RecorderSettings(_env_file=None, rtsp_fallback_enabled=enabled),
            ), patch("app.recorder.build_opener") as opener, patch(
                "app.recorder.Recorder._rtsp_snapshot",
            ) as rtsp:
                opener.return_value.open.side_effect = TimeoutError()
                recorder = Recorder("192.0.2.10:81", "admin", "test-only", "HIKVISION")
                with self.assertRaisesRegex(RecorderError, "Recorder request failed or timed out"):
                    recorder.snapshot(1, allow_rtsp_fallback=allowed)
                rtsp.assert_not_called()
                self.assertEqual(recorder.capture_source, "snapshot_api")

    def test_http_rejections_and_invalid_responses_do_not_trigger_rtsp_fallback(self) -> None:
        errors = [
            HTTPError("http://192.0.2.10:81", code, "rejected", {}, None)
            for code in (400, 401, 403, 404, 500)
        ] + [ValueError("invalid digest response")]
        for error in errors:
            with self.subTest(error=error), patch(
                "app.recorder.RecorderSettings", return_value=RecorderSettings(_env_file=None),
            ), patch("app.recorder.build_opener") as opener, patch(
                "app.recorder.Recorder._rtsp_snapshot",
            ) as rtsp:
                opener.return_value.open.side_effect = error
                recorder = Recorder("192.0.2.10:81", "admin", "test-only", "HIKVISION")
                with self.assertRaises(RecorderError):
                    recorder.snapshot(1, allow_rtsp_fallback=True)
                rtsp.assert_not_called()
                self.assertEqual(recorder.capture_source, "snapshot_api")

    def test_failed_rtsp_fallback_does_not_retry_http_on_remaining_channels(self) -> None:
        with patch(
            "app.recorder.RecorderSettings", return_value=RecorderSettings(_env_file=None),
        ), patch("app.recorder.build_opener") as opener, patch(
            "app.recorder.Recorder._rtsp_snapshot",
            side_effect=[RecorderError("RTSP stream could not be opened."), b"fresh-jpeg"],
        ) as rtsp:
            opener.return_value.open.side_effect = URLError("connection refused")
            recorder = Recorder("192.0.2.10:81", "admin", "test-only", "HIKVISION")
            with self.assertLogs("app.recorder", level="WARNING"), self.assertRaisesRegex(
                RecorderError, "RTSP stream could not be opened",
            ):
                recorder.snapshot(1, allow_rtsp_fallback=True)
            self.assertEqual(recorder.capture_source, "rtsp")
            self.assertEqual(recorder.snapshot(2, allow_rtsp_fallback=True), b"fresh-jpeg")
            opener.return_value.open.assert_called_once()
            self.assertEqual(rtsp.call_args_list, [call(1), call(2)])

    def test_rtsp_capture_uses_brand_channel_stream_and_latest_decoded_frame(self) -> None:
        cases = (
            ("HIKVISION", "sub", "/Streaming/Channels/302"),
            ("HIKVISION", "main", "/Streaming/Channels/301"),
            ("DAHAU", "sub", "/cam/realmonitor?channel=3&subtype=1"),
            ("DAHAU", "main", "/cam/realmonitor?channel=3&subtype=0"),
        )
        for brand, stream, path in cases:
            with self.subTest(brand=brand, stream=stream), patch.dict("os.environ", {
                "SCHEDULED_INSPECTION_CAPTURE_SOURCE": "rtsp",
                "SCHEDULED_INSPECTION_RTSP_STREAM": stream,
                "SCHEDULED_INSPECTION_RTSP_PORT": "8554",
            }, clear=True):
                capture = Mock()
                frames = [object(), object(), object()]
                capture.isOpened.return_value = True
                capture.read.side_effect = [(True, frame) for frame in frames]
                encoded = Mock()
                encoded.tobytes.return_value = b"fresh-jpeg"
                with patch("app.recorder.cv2.VideoCapture", return_value=capture) as open_stream, patch(
                    "app.recorder.cv2.imencode", return_value=(True, encoded),
                ) as encode:
                    recorder = Recorder("192.0.2.10:81", "camera user", "p@ss", brand)
                    self.assertEqual(recorder.snapshot(3), b"fresh-jpeg")
                open_stream.assert_called_once_with(
                    f"rtsp://camera%20user:p%40ss@192.0.2.10:8554{path}",
                    cv2.CAP_FFMPEG,
                    [
                        cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 8000,
                        cv2.CAP_PROP_READ_TIMEOUT_MSEC, 8000,
                    ],
                )
                self.assertEqual(capture.read.call_count, 3)
                encode.assert_called_once_with(".jpg", frames[-1])
                capture.release.assert_called_once()

    def test_rtsp_capture_fails_closed_without_http_snapshot_fallback(self) -> None:
        with patch.dict("os.environ", {"SCHEDULED_INSPECTION_CAPTURE_SOURCE": "rtsp"}, clear=True):
            capture = Mock()
            capture.isOpened.return_value = False
            with patch("app.recorder.cv2.VideoCapture", return_value=capture), patch(
                "app.recorder.build_opener",
            ) as http_opener:
                recorder = Recorder("192.0.2.10", "admin", "test-only", "DAHAU")
                with self.assertRaisesRegex(RecorderError, "RTSP stream could not be opened"):
                    recorder.snapshot(1)
            http_opener.assert_not_called()
            capture.release.assert_called_once()

    def test_brand_specific_rtsp_settings_override_shared_defaults(self) -> None:
        with patch.dict("os.environ", {
            "SCHEDULED_INSPECTION_CAPTURE_SOURCE": "rtsp",
            "SCHEDULED_INSPECTION_RTSP_STREAM": "sub",
            "SCHEDULED_INSPECTION_RTSP_PORT": "554",
            "SCHEDULED_INSPECTION_HIKVISION_RTSP_STREAM": "main",
            "SCHEDULED_INSPECTION_HIKVISION_RTSP_PORT": "8554",
            "SCHEDULED_INSPECTION_DAHAU_RTSP_STREAM": "main",
            "SCHEDULED_INSPECTION_DAHAU_RTSP_PORT": "9554",
        }, clear=True):
            hikvision = Recorder("192.0.2.10", "admin", "test-only", "HIKVISION")
            dahua = Recorder("192.0.2.11", "admin", "test-only", "DAHAU")
            self.assertEqual((hikvision.capture_stream, hikvision.rtsp_port), ("main", 8554))
            self.assertEqual((dahua.capture_stream, dahua.rtsp_port), ("main", 9554))

    def test_brand_specific_capture_source_allows_a_staged_rtsp_rollout(self) -> None:
        for brand, other_brand in (("HIKVISION", "DAHAU"), ("DAHAU", "HIKVISION")):
            with self.subTest(brand=brand), patch.dict("os.environ", {
                "SCHEDULED_INSPECTION_CAPTURE_SOURCE": "snapshot_api",
                f"SCHEDULED_INSPECTION_{brand}_CAPTURE_SOURCE": "rtsp",
            }, clear=True):
                selected = Recorder("192.0.2.10", "admin", "test-only", brand)
                other = Recorder("192.0.2.11", "admin", "test-only", other_brand)
                self.assertEqual(selected.capture_source, "rtsp")
                self.assertEqual(selected.capture_stream, "main")
                self.assertEqual(other.capture_source, "snapshot_api")
                self.assertIsNone(other.capture_stream)

    def test_enabled_worker_requires_shared_password_before_database_access(self) -> None:
        with patch.dict("os.environ", {"SCHEDULED_INSPECTION_ENABLED": "true"}, clear=True), patch(
            "app.scheduled_inspection.connect",
        ) as connect, patch("app.scheduled_inspection.RecorderSettings",
                           side_effect=lambda: RecorderSettings(_env_file=None)), self.assertLogs(
            "app.scheduled_inspection", level="ERROR",
        ) as logs:
            with self.assertRaises(SystemExit) as exit_context:
                worker.main()
        self.assertEqual(exit_context.exception.code, 1)
        self.assertIn("SCHEDULED_INSPECTION_DAHAU_PASSWORD", logs.output[0])
        connect.assert_not_called()

    def test_shared_password_loads_from_env_file_with_process_override(self) -> None:
        with TemporaryDirectory() as folder, patch.dict("os.environ", {}, clear=True):
            env_file = Path(folder) / "test.env"
            env_file.write_text("SCHEDULED_INSPECTION_DAHAU_PASSWORD=dummy-file-password\n", encoding="utf-8")
            settings = RecorderSettings(_env_file=env_file)
            self.assertEqual(settings.dahau_password.get_secret_value(), "dummy-file-password")
            self.assertNotIn("dummy-file-password", repr(settings))
            with patch.dict("os.environ", {"SCHEDULED_INSPECTION_DAHAU_PASSWORD": "dummy-process-password"}):
                self.assertEqual(RecorderSettings(_env_file=env_file).dahau_password.get_secret_value(),
                                 "dummy-process-password")

    def test_batch_plans_all_channels_before_contacting_any_recorder(self) -> None:
        rows = [("001", "Hong Kong", "192.0.2.1", 2), ("002", "Hong Kong", "192.0.2.2", 3)]
        day = date(2026, 11, 26)
        with TemporaryDirectory() as folder, patch("app.scheduled_inspection._execute"), patch(
            "app.scheduled_inspection._eligible_recorders", return_value=rows,
        ), patch("app.scheduled_inspection.available_shops", return_value=frozenset({"001", "002"})), patch(
            "app.scheduled_inspection._recorder_identifier", side_effect=[str(uuid4()), str(uuid4())],
        ), patch(
            "app.scheduled_inspection._add_item", side_effect=lambda *args: uuid4(),
        ) as add_item, patch("app.scheduled_inspection._capture_channels") as capture:
            def verify_queue(*args):
                self.assertEqual(add_item.call_count, 5)
            capture.side_effect = verify_queue
            worker._run(day, Path(folder), "dummy-password", False)
        self.assertEqual(capture.call_count, 2)

    def test_capture_only_saves_valid_jpeg_and_continues_after_bad_image(self) -> None:
        image = BytesIO()
        Image.new("RGB", (4, 3)).save(image, format="PNG")
        run_date = date(2026, 11, 26)
        recorder_id = str(uuid4())
        with TemporaryDirectory() as folder, patch(
            "app.scheduled_inspection.Recorder", autospec=True,
        ) as recorder_type, patch(
            "app.scheduled_inspection._recorder_identifier", return_value=recorder_id,
        ), patch("app.scheduled_inspection._execute") as execute, patch(
            "app.scheduled_inspection.AnalysisQueue",
        ) as queue:
            recorder = recorder_type.return_value
            recorder.base = "http://192.0.2.1:81"
            recorder.snapshot.side_effect = [b"<html>not a camera image</html>", image.getvalue()]

            worker._process_recorder(
                run_date, 1, ("001", "Hong Kong", "192.0.2.1:81", 2),
                set(), Path(folder), "test-only", False,
            )

            archived = list(Path(folder).rglob("*.jpeg"))
            self.assertEqual(archived, [Path(folder) / "2026-11-26" / recorder_id / "channel-002.jpeg"])
            with Image.open(archived[0]) as saved:
                self.assertEqual((saved.format, saved.size), ("JPEG", (4, 3)))
            recorder_type.assert_called_once_with("192.0.2.1:81", "admin", "test-only")
            self.assertEqual(recorder.snapshot.call_args_list, [call(1), call(2)])
            for item in execute.call_args_list[:2]:
                self.assertEqual(item.args[-2], "configured_count")
            self.assertIn("status='failed'", execute.call_args_list[-2].args[0])
            self.assertEqual(execute.call_args.args[1], "completed")
            queue.return_value.register_capture.assert_called_once()
            queue.return_value.enqueue.assert_not_called()

    def test_snapshot_authentication_failure_marks_remaining_channels_failed_without_retry(self) -> None:
        run_date = date(2026, 11, 26)
        with TemporaryDirectory() as folder, patch(
            "app.scheduled_inspection.Recorder", autospec=True,
        ) as recorder_type, patch(
            "app.scheduled_inspection._recorder_identifier", return_value=str(uuid4()),
        ), patch("app.scheduled_inspection._execute") as execute:
            recorder = recorder_type.return_value
            recorder.base = "http://192.0.2.1:81"
            recorder.snapshot.side_effect = RecorderAuthenticationError("Authentication failed.")

            worker._process_recorder(
                run_date, 1, ("001", "Hong Kong", "192.0.2.1:81", 2),
                set(), Path(folder), "test-only", False,
            )

            recorder.snapshot.assert_called_once_with(1)
            self.assertIn("status='failed'", execute.call_args.args[0])
            self.assertIn("Not attempted", execute.call_args.args[1])
            self.assertEqual(list(Path(folder).rglob("*.jpeg")), [])

    def test_missed_runs_only_record_working_days_after_start_time(self) -> None:
        public_holidays = {date(2026, 12, 25)}
        with patch("app.scheduled_inspection.connect") as connect, patch(
            "app.scheduled_inspection.DatabaseSettings",
        ), patch("app.scheduled_inspection._execute") as execute:
            cursor = connect.return_value.cursor.return_value
            cursor.execute.return_value.fetchone.return_value = (date(2026, 12, 24),)
            worker._mark_missed_and_interrupted(
                datetime(2026, 12, 29, 9, 29, 59, tzinfo=worker.HONG_KONG), public_holidays,
            )
            worker._mark_missed_and_interrupted(
                datetime(2026, 12, 28, 9, 30, tzinfo=worker.HONG_KONG), public_holidays,
            )
        self.assertEqual(
            [call.args[1] for call in execute.call_args_list if "'missed'" in call.args[0]],
            [date(2026, 12, 28), date(2026, 12, 28)],
        )
