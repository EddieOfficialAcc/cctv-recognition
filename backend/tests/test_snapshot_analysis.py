import base64
from contextlib import closing, nullcontext
from datetime import datetime, timedelta, timezone
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
import time
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image
import pyodbc

from app import snapshot_analysis as analysis, snapshot_batches as batches, scheduled_inspection as scheduled
from app.auth import SessionUser, require_superuser, require_user
from app.inspection import ScreenshotAnalysis, analyze_screenshot as real_analyze_screenshot
from app.main import app
from app.recognition_models import RecognitionCheck
from app.recorder import RecorderSettings
from app.vision_analysis import AnalysisError, RetryableAnalysisError, VisionResponse, VisionSettings
from app.vision_config import VisionConnection
from app.checking_rules import RuleValues


from tests.sqlserver_support import SqlServerArchiveTestCase


@patch.dict(os.environ, {"SNAPSHOT_ANALYSIS_WORKER_ENABLED": "false"})
class SnapshotAnalysisTest(SqlServerArchiveTestCase):
    def setUp(self):
        super().setUp()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.queue = analysis.AnalysisQueue(self.root)
        buffer = BytesIO()
        Image.new("RGB", (32, 24), "gray").save(buffer, "JPEG")
        self.image = buffer.getvalue()
        self.captured = datetime(2026, 11, 26, 1, 30, tzinfo=timezone.utc)
        self.source = f"batch:{uuid4()}"
        self.owner = str(uuid4())
        self.result = ScreenshotAnalysis(
            evidence=self.image, width=32, height=24, analyzer_version="vision-llm-v2",
            checks=[RecognitionCheck(category=category, status="flagged", explanation="Test evidence")
                    for category in ("signal", "timestamp", "scene")],
        )
        for target, result in (
            ("repository.get_record", None), ("repository.recorder_identifier", "stable-recorder"),
            ("repository.save_record", None),
            ("analyze_screenshot", self.result),
        ):
            mock = patch(f"app.snapshot_analysis.{target}", return_value=result)
            self.addCleanup(mock.stop)
            setattr(self, target.split(".")[-1], mock.start())
        self.queue.lead(self.owner, time.time())

    def enqueue(self):
        item_id = uuid4()
        path = self.root / f"{item_id}.jpeg"
        path.write_bytes(self.image)
        self.queue.enqueue(self.source, item_id, path, "001", "Hong Kong", 1, self.captured,
                           recorder_key="ab" * 32)
        return item_id, path

    def process(self):
        row = self.queue.claim(self.owner)
        self.assertIsNotNone(row)
        analysis.process_item(self.queue, row)
        return row

    def test_saved_image_time_and_missing_previous_capture_are_reused_without_recapture(self):
        item_id, path = self.enqueue()
        self.process()
        self.analyze_screenshot.assert_called_once_with(self.image, self.captured, previous_capture=None, daily=True)
        record, image = self.save_record.call_args.args
        self.assertEqual((record.id, record.captured_at, image), (item_id, self.captured, self.image))
        reopened = analysis.AnalysisQueue(self.root)
        reopened.enqueue(self.source, item_id, path, "001", "Hong Kong", 1, self.captured, recorder_key="ab" * 32)
        reopened.retry_failed(self.source)
        self.assertIsNone(reopened.claim(self.owner))
        report = reopened.page(self.source)
        self.assertEqual((report.summary.total, report.summary.completed, report.summary.flagged), (1, 1, 1))
        self.assertEqual(report.items[0].record.id, item_id)
        self.assertEqual(report.items[0].record.captured_at, self.captured)

    def test_permanent_ai_failure_remains_failed_until_explicit_retry(self):
        self.enqueue()
        self.analyze_screenshot.side_effect = AnalysisError("Vision analysis service rejected the request.")
        self.process()
        self.save_record.assert_not_called()
        reopened = analysis.AnalysisQueue(self.root)
        report = reopened.page(self.source, status="failed")
        self.assertEqual((report.summary.completed, report.summary.failed), (0, 1))
        self.assertIsNone(report.items[0].record)
        self.assertIn("rejected", report.items[0].message)
        self.assertIsNone(self.queue.claim(self.owner))
        self.analyze_screenshot.assert_called_once()
        reopened.retry_failed(self.source)
        self.analyze_screenshot.side_effect = None
        self.process()
        self.assertEqual(reopened.page(self.source).summary.completed, 1)
        self.assertEqual(self.analyze_screenshot.call_count, 2)

    def test_existing_rejections_are_requeued_once_without_resuming_stopped_reports(self):
        rejected, _ = self.enqueue()
        self.analyze_screenshot.side_effect = AnalysisError("Vision analysis service rejected the request.")
        self.process()
        other, _ = self.enqueue()
        self.analyze_screenshot.side_effect = AnalysisError("Vision analysis is not configured.")
        self.process()
        self.queue.stop_source(self.source)
        self.queue.recover_rejected_reviews()
        states = {item.id: item.status for item in self.queue.page(self.source).items}
        self.assertEqual(states, {rejected: "stopped", other: "failed"})
        self.queue.resume_source(self.source)
        self.analyze_screenshot.side_effect = AnalysisError("Vision analysis service rejected the request.")
        self.process()
        self.queue.recover_rejected_reviews()
        self.assertEqual(self.queue.page(self.source, status="failed").total, 2)

    def test_changed_capture_does_not_trigger_ai_review(self):
        _, path = self.enqueue()
        path.write_bytes(b"changed")
        self.process()
        self.analyze_screenshot.assert_not_called()
        self.assertEqual(self.queue.page(self.source).summary.failed, 1)

    def test_existing_queue_with_retired_local_evidence_columns_keeps_ai_retry_working(self):
        selected, _ = self.enqueue()
        self.queue.fail(self.queue.claim(self.owner), "AI review rejected.")
        with self.queue.connection() as db:
            db.execute("IF COL_LENGTH('dbo.snapshot_jobs','timestamp_fallback') IS NULL "
                       "ALTER TABLE dbo.snapshot_jobs ADD timestamp_fallback NVARCHAR(MAX)")
            db.execute("IF COL_LENGTH('dbo.snapshot_jobs','local_signal') IS NULL "
                       "ALTER TABLE dbo.snapshot_jobs ADD local_signal NVARCHAR(MAX)")
            db.execute("UPDATE dbo.snapshot_jobs SET timestamp_fallback='retired evidence', local_signal='retired evidence'")
        reopened = analysis.AnalysisQueue(self.root)
        item = reopened.page(self.source).items[0].model_dump()
        self.assertNotIn("timestamp_fallback", item)
        self.assertNotIn("local_signal", item)
        reopened.retry_failed(self.source, selected)
        self.process()
        self.assertEqual(reopened.page(self.source).summary.completed, 1)
        self.analyze_screenshot.assert_called_once()

    def test_single_failed_retry_leaves_all_other_jobs_untouched(self):
        completed, _ = self.enqueue()
        self.process()
        selected, _ = self.enqueue()
        self.queue.fail(self.queue.claim(self.owner), "Selected failure.")
        other_failed, _ = self.enqueue()
        self.queue.fail(self.queue.claim(self.owner), "Other failure.")
        analyzing, _ = self.enqueue()
        self.queue.claim(self.owner)
        queued, _ = self.enqueue()
        with self.queue.connection() as db:
            before = {row["id"]: dict(row) for row in db.execute("SELECT * FROM dbo.snapshot_jobs")}
        with self.assertRaises(analysis.AnalysisRetryConflict):
            self.queue.retry_failed(f"batch:{uuid4()}", selected)
        self.queue.retry_failed(self.source, selected)
        with self.assertRaises(analysis.AnalysisRetryConflict):
            self.queue.retry_failed(self.source, selected)
        with self.queue.connection() as db:
            after = {row["id"]: dict(row) for row in db.execute("SELECT * FROM dbo.snapshot_jobs")}
        for item_id in (completed, other_failed, analyzing, queued):
            self.assertEqual(after[str(item_id)], before[str(item_id)])
        self.assertEqual(after[str(selected)]["status"], "queued")
        self.assertEqual(after[str(selected)]["attempts"], 0)
        self.analyze_screenshot.reset_mock()
        self.process()
        self.analyze_screenshot.assert_called_once_with(self.image, self.captured, previous_capture=None, daily=True)
        with self.assertRaises(analysis.AnalysisRetryConflict):
            self.queue.retry_failed(self.source, selected)
        self.assertEqual(self.queue.page(self.source).summary.completed, 2)

    def test_single_failed_retry_reuses_cached_ai_after_storage_failure(self):
        selected, _ = self.enqueue()
        self.save_record.side_effect = pyodbc.OperationalError("test storage outage")
        for _ in range(3):
            with self.queue.connection() as db:
                db.execute("UPDATE dbo.snapshot_jobs SET available=0")
            self.process()
        self.assertEqual(self.queue.page(self.source).summary.queued, 1)
        self.analyze_screenshot.assert_called_once()
        with self.queue.connection() as db:
            db.execute("UPDATE dbo.snapshot_jobs SET status='failed', available=0 WHERE id=?", (str(selected),))
        self.save_record.side_effect = None
        self.queue.retry_failed(self.source, selected)
        self.process()
        self.assertEqual(self.queue.page(self.source).summary.completed, 1)
        self.analyze_screenshot.assert_called_once()

    def test_single_failed_retry_respects_stopped_report(self):
        selected, _ = self.enqueue()
        self.queue.fail(self.queue.claim(self.owner), "Failed.")
        self.queue.stop_source(self.source)
        self.queue.retry_failed(self.source, selected)
        self.assertEqual(self.queue.page(self.source).summary.stopped, 1)
        self.assertIsNone(self.queue.claim(self.owner))

    def test_comparison_selects_latest_strictly_earlier_capture_for_same_recorder_and_channel(self):
        item_id, _ = self.enqueue()
        older = self.captured - timedelta(days=1, hours=2)
        latest = self.captured - timedelta(minutes=5)
        for captured, key, channel, colour in (
            (older, "ab" * 32, 1, "red"),
            (latest, "ab" * 32, 1, "green"),
            (latest + timedelta(minutes=2), "cd" * 32, 1, "blue"),
            (latest + timedelta(minutes=2), "ab" * 32, 2, "blue"),
            (self.captured, "ab" * 32, 1, "blue"),
            (self.captured + timedelta(hours=1), "ab" * 32, 1, "blue"),
            (self.captured - timedelta(days=2), "ab" * 32, 1, "blue"),
        ):
            capture_id = uuid4()
            path = self.root / f"{capture_id}.jpeg"
            buffer = BytesIO()
            Image.new("RGB", (32, 24), colour).save(buffer, "JPEG")
            path.write_bytes(buffer.getvalue())
            self.queue.register_capture(capture_id, path, key, channel, captured)
        self.process()
        comparison = self.queue.comparison(item_id)
        self.assertIsNotNone(comparison)
        self.assertEqual(comparison[0], latest)
        self.assertEqual(self.analyze_screenshot.call_args.kwargs["previous_capture"], comparison[1])
        with Image.open(BytesIO(comparison[1])) as image:
            red, green, blue = image.getpixel((0, 0))
            self.assertGreater(green, max(red, blue))

    def test_comparison_is_pinned_across_retry_and_unusable_latest_does_not_fall_back(self):
        item_id, _ = self.enqueue()
        older_id = uuid4()
        older_path = self.root / f"{older_id}.jpeg"
        older_path.write_bytes(self.image)
        self.queue.register_capture(older_id, older_path, "ab" * 32, 1,
                                    self.captured - timedelta(days=1, hours=1))
        latest_id = uuid4()
        path = self.root / f"{latest_id}.jpeg"
        path.write_bytes(self.image)
        self.queue.register_capture(latest_id, path, "ab" * 32, 1, self.captured - timedelta(days=1))
        self.analyze_screenshot.side_effect = RetryableAnalysisError("Retry.")
        self.process()
        comparison = self.queue.comparison(item_id)
        self.assertIsNotNone(comparison)
        path.unlink()
        self.analyze_screenshot.side_effect = None
        with self.queue.connection() as db:
            db.execute("UPDATE dbo.snapshot_jobs SET available=0")
        self.process()
        self.assertEqual(self.queue.comparison(item_id), comparison)
        self.assertEqual(self.analyze_screenshot.call_args.kwargs["previous_capture"], comparison[1])

        self.enqueue()
        self.process()
        self.assertIsNone(self.analyze_screenshot.call_args.kwargs["previous_capture"])

    def test_comparison_can_use_capture_older_than_yesterday(self):
        self.captured = datetime.fromisoformat("2026-11-25T16:01:00+00:00")
        item_id, _ = self.enqueue()
        for timestamp, colour in (
            ("2026-11-24T15:59:59+00:00", "red"),
            ("2026-11-23T16:00:00+00:00", "blue"),
        ):
            capture_id = uuid4()
            path = self.root / f"{capture_id}.jpeg"
            buffer = BytesIO()
            Image.new("RGB", (32, 24), colour).save(buffer, "JPEG")
            path.write_bytes(buffer.getvalue())
            self.queue.register_capture(capture_id, path, "ab" * 32, 1, datetime.fromisoformat(timestamp))
        self.process()
        comparison = self.queue.comparison(item_id)
        self.assertEqual(comparison[0], datetime.fromisoformat("2026-11-24T15:59:59+00:00"))

    def test_historical_capture_only_batch_is_indexed_for_later_comparison(self):
        report = self.api_setup(quantity=1)
        report.auto_analyze = False
        batches._write_report(self.root, report)
        batches.index_capture_history(self.queue)
        self.captured += timedelta(days=1)
        item_id, _ = self.enqueue()
        with self.queue.connection() as db:
            key = report.recorder_keys[report.items[0].recorder_index]
            row = db.execute("SELECT input FROM dbo.snapshot_jobs WHERE id=?", (str(item_id),)).fetchone()
            entry = analysis.AnalysisInput.model_validate_json(row["input"])
            entry.recorder_key = key
            db.execute("UPDATE dbo.snapshot_jobs SET input=? WHERE id=?", (entry.model_dump_json(), str(item_id)))
        self.process()
        self.assertEqual(self.queue.comparison(item_id)[0], report.items[0].captured_at)

    def test_comparison_endpoints_return_pinned_evidence_or_404(self):
        item_id, _ = self.enqueue()
        prior = uuid4()
        path = self.root / f"{prior}.jpeg"
        path.write_bytes(self.image)
        self.queue.register_capture(prior, path, "ab" * 32, 1, self.captured - timedelta(days=1))
        self.process()
        settings = RecorderSettings(_env_file=None, snapshot_dir=self.root, dahau_password="test-only")
        app.dependency_overrides[require_user] = lambda: "operator"
        self.addCleanup(app.dependency_overrides.pop, require_user, None)
        with patch("app.recognition.RecorderSettings", return_value=settings), patch(
            "app.recognition.repository.get_record", return_value=self.save_record.call_args.args[0],
        ), TestClient(app) as client:
            meta = client.get(f"/api/recognitions/{item_id}/comparison")
            evidence = client.get(f"/api/recognitions/{item_id}/comparison/evidence")
            self.assertEqual(meta.status_code, 200)
            self.assertEqual(datetime.fromisoformat(meta.json()["captured_at"]),
                             self.captured - timedelta(days=1))
            self.assertEqual(evidence.content, self.queue.comparison(item_id)[1])
            self.assertEqual(evidence.headers["cache-control"], "no-store")
            self.assertEqual(client.get(f"/api/recognitions/{uuid4()}/comparison").status_code, 404)

    def test_analysis_preserves_review_images_and_adds_timestamp_details(self):
        item_id, _ = self.enqueue()
        previous = uuid4()
        path = self.root / f"{previous}.jpeg"
        path.write_bytes(self.image)
        self.queue.register_capture(previous, path, "ab" * 32, 1, self.captured - timedelta(days=1))
        explanation = {"en": "View changed.", "zh_hant": "畫面改變。", "zh_hans": "画面改变。"}
        response = VisionResponse.model_validate({
            "signal": {"status": "pass", "explanation": explanation},
            "scene": {"status": "flagged", "explanation": explanation},
            "timestamp": {"state": "missing", "reading": None, "comparison": "not_assessed"},
        })
        self.analyze_screenshot.side_effect = real_analyze_screenshot
        with patch.dict(os.environ, {"VISION_API_KEY": "test-key"}), patch(
            "app.vision_analysis.load_checking_rules", return_value=RuleValues(),
        ), patch("app.vision_analysis._request", return_value=response) as request:
            self.process()
        record, saved_image = self.save_record.call_args.args
        self.assertEqual(record.analyzer_version, "vision-llm-daily-v1")
        self.assertEqual(record.outcome, "flagged")
        self.assertEqual(saved_image, self.image)
        content = request.call_args.args[1]
        images = [base64.b64decode(part["image_url"]["url"].split(",", 1)[1])
                  for part in content if part["type"] == "image_url"]
        self.assertEqual(len(images), 4)
        self.assertEqual(images[0], saved_image)
        self.assertEqual(images[-1], self.queue.comparison(item_id)[1])

    def test_sql_failure_reuses_cached_analysis_on_retry(self):
        self.enqueue()
        self.save_record.side_effect = pyodbc.OperationalError("test database outage")
        start = time.time()
        for index in range(6):
            with patch("app.snapshot_analysis.time.time", return_value=start + index * 400):
                self.queue.lead(self.owner, start + index * 400)
                self.process()
        self.assertEqual(self.queue.page(self.source).summary.queued, 1)
        self.analyze_screenshot.assert_called_once()
        self.save_record.side_effect = None
        with patch("app.snapshot_analysis.time.time", return_value=start + 2400):
            self.queue.lead(self.owner, start + 2400)
            self.process()
        self.assertEqual(self.queue.page(self.source).summary.completed, 1)
        self.analyze_screenshot.assert_called_once()

    def test_dual_evidence_survives_sql_retry_and_is_available_until_record_deletion(self):
        item_id, _ = self.enqueue()
        settings = VisionSettings(
            endpoint="https://primary.example/v1", deployment="first", api_key="first-secret",
            dual_verification=True, secondary=VisionConnection(
                endpoint="https://secondary.example/v1", deployment="second", api_key="second-secret",
            ),
        )
        response = VisionResponse.model_validate({
            "signal": {"status": "pass", "explanation": {"en": "Visible.", "zh_hant": "可見。", "zh_hans": "可见。"}},
            "scene": {"status": "pass", "explanation": {"en": "Visible.", "zh_hant": "可見。", "zh_hans": "可见。"}},
            "timestamp": {"state": "unreadable", "reading": None, "comparison": "not_assessed"},
        })
        self.analyze_screenshot.side_effect = real_analyze_screenshot
        self.save_record.side_effect = pyodbc.OperationalError("test outage")
        with patch("app.vision_analysis.load_vision_settings", return_value=settings), patch(
            "app.vision_analysis.load_checking_rules", return_value=RuleValues(),
        ), patch("app.vision_analysis._request", return_value=response) as request:
            self.process()
            cached = self.queue.verification(item_id)
            self.assertEqual([review.model for review in cached.reviews], ["first", "second"])
            self.assertEqual(request.call_count, 2)
            self.save_record.side_effect = None
            with self.queue.connection() as db:
                db.execute("UPDATE dbo.snapshot_jobs SET available=0")
            self.process()
            self.assertEqual(request.call_count, 2)
        record = self.save_record.call_args.args[0]
        self.assertEqual(record.analyzer_version, "vision-llm-daily-dual-v1")
        self.assertEqual(self.queue.verification(item_id), cached)
        app.dependency_overrides[require_user] = lambda: "test-user"
        self.addCleanup(app.dependency_overrides.pop, require_user, None)
        self.get_record.return_value = record.model_copy(update={"verification": None})
        with patch.dict(os.environ, {"SCHEDULED_INSPECTION_SNAPSHOT_DIR": str(self.root)}), TestClient(app) as client:
            result = client.get(f"/api/recognitions/{item_id}/verification")
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.headers["cache-control"], "no-store")
            self.assertEqual(result.json(), cached.model_dump())
            self.assertNotIn("secret", result.text)
        with patch("app.snapshot_analysis.repository.delete_records", return_value=1):
            self.queue.delete_records(item_id)
        self.assertIsNone(self.queue.verification(item_id))

    def test_expired_worker_recovers_cached_work_and_does_not_repeat_completed_jobs(self):
        self.enqueue()
        self.process()
        self.enqueue()
        row = self.queue.claim(self.owner)
        self.save_record.side_effect = pyodbc.OperationalError("test outage")
        analysis.process_item(self.queue, row)
        with self.queue.connection() as db:
            db.execute("UPDATE dbo.snapshot_jobs SET status='analyzing' WHERE id=?", (row["id"],))
        reopened = analysis.AnalysisQueue(self.root)
        self.assertFalse(reopened.lead("replacement", time.time()))
        self.assertTrue(reopened.lead("replacement", time.time() + analysis.LEASE_SECONDS + 1))
        self.save_record.side_effect = None
        with self.queue.connection() as db:
            db.execute("UPDATE dbo.snapshot_jobs SET available=0")
        resumed = reopened.claim("replacement")
        analysis.process_item(reopened, resumed)
        self.assertEqual(reopened.page(self.source).summary.completed, 2)
        self.assertEqual(self.analyze_screenshot.call_count, 2)
        self.assertIsNone(reopened.claim("replacement"))

    def test_transient_retry_limit_honors_retry_after_and_allows_manual_retry(self):
        self.enqueue()
        self.analyze_screenshot.side_effect = RetryableAnalysisError("HTTP 429", 900, True)
        start = int(time.time())
        for index in range(6):
            now = start + 1001 * index
            with patch("app.snapshot_analysis.time.time", return_value=now):
                self.queue.lead(self.owner, now)
                self.process()
                self.assertIsNone(self.queue.claim(self.owner))
                item = self.queue.page(self.source).items[0]
                self.assertEqual(item.attempts, index + 1)
                if index < 5:
                    self.assertEqual(item.status, "queued")
                    self.assertEqual(item.retry_at.timestamp(), now + 900)
                else:
                    self.assertEqual(item.status, "failed")
                    self.assertIsNone(item.retry_at)
                    self.assertIn("retry manually", item.message)
        self.assertEqual(self.analyze_screenshot.call_count, 6)
        self.assertEqual(self.queue.page(self.source).summary.failed, 1)
        self.queue.retry_failed(self.source)
        self.assertEqual(self.queue.page(self.source).items[0].attempts, 0)
        self.analyze_screenshot.side_effect = None
        with patch("app.snapshot_analysis.time.time", return_value=start + 6006):
            self.queue.lead(self.owner, start + 6006)
            self.process()
            self.assertIsNone(self.queue.claim(self.owner))
        self.assertEqual(self.queue.page(self.source).summary.completed, 1)
        self.assertEqual(self.analyze_screenshot.call_count, 7)

    def test_retry_backoff_allows_stop_and_restart_recovery(self):
        self.enqueue()
        self.analyze_screenshot.side_effect = RetryableAnalysisError("HTTP 503")
        with self.queue.connection() as db:
            db.execute("UPDATE dbo.snapshot_jobs SET attempts=3")
        now = int(time.time())
        with patch("app.snapshot_analysis.time.time", return_value=now):
            self.process()
            item = self.queue.page(self.source).items[0]
            self.assertEqual(item.status, "queued")
            self.assertEqual(item.attempts, 4)
            self.assertEqual(item.retry_at.timestamp(), now + 32)
            self.assertIsNone(self.queue.claim(self.owner))
            self.queue.stop_source(self.source)
            self.assertEqual(self.queue.page(self.source).summary.stopped, 1)
            self.queue.resume_source(self.source)
            self.queue.claim(self.owner)
            self.queue.release(self.owner)
            self.assertTrue(self.queue.lead("replacement", now))
            self.assertEqual(self.queue.page(self.source).summary.queued, 1)
            self.assertIsNotNone(self.queue.claim("replacement"))

    def test_permanent_failure_retry_preserves_other_states(self):
        completed, _ = self.enqueue()
        self.process()
        failed, _ = self.enqueue()
        self.analyze_screenshot.side_effect = AnalysisError("Model rejected the image.")
        self.process()
        queued, _ = self.enqueue()
        self.queue.retry_failed(self.source)
        states = {item.id: item.status for item in self.queue.page(self.source).items}
        self.assertEqual(states, {completed: "completed", failed: "queued", queued: "queued"})
        self.assertEqual(self.queue.page(self.source, status="completed").total, 1)

    def test_deleting_one_and_all_removes_corresponding_jobs_and_comparisons(self):
        app.dependency_overrides[require_superuser] = lambda: SessionUser(username="admin", is_superuser=True)
        self.addCleanup(app.dependency_overrides.pop, require_superuser, None)
        first, first_path = self.enqueue()
        self.queue.register_capture(first, first_path, "ab" * 32, 1, self.captured)
        self.process()
        second, _ = self.enqueue()
        self.process()
        app.dependency_overrides[require_user] = lambda: "operator"
        self.addCleanup(app.dependency_overrides.pop, require_user, None)
        settings = RecorderSettings(_env_file=None, snapshot_dir=self.root, dahau_password="test-only")
        with patch("app.recognition.RecorderSettings", return_value=settings), patch(
            "app.recognition.repository.delete_records", side_effect=[1, 0],
        ), patch(
            "app.snapshot_batches._acquire_lock", return_value=MagicMock(),
        ), TestClient(app) as client:
            response = client.delete(f"/api/recognitions/{first}")
            self.assertEqual((response.status_code, response.json()), (200, {"deleted": 1}))
            self.assertEqual([item.id for item in self.queue.page(self.source).items], [second])
            with self.queue.connection() as db:
                self.assertIsNone(db.execute("SELECT 1 FROM dbo.snapshot_comparisons WHERE job_id=?", (str(first),)).fetchone())
                self.assertIsNotNone(db.execute("SELECT 1 FROM dbo.snapshot_comparisons WHERE job_id=?", (str(second),)).fetchone())
            response = client.delete("/api/recognitions")
            self.assertEqual((response.status_code, response.json()), (200, {"deleted": 0}))
            self.assertEqual(self.queue.page(self.source).summary.total, 0)
            with self.queue.connection() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM dbo.snapshot_comparisons").fetchone()[0], 0)
                self.assertIsNotNone(db.execute("SELECT 1 FROM dbo.snapshot_captures WHERE id=?", (str(first),)).fetchone())
            self.assertTrue(first_path.is_file())

    def test_delete_failure_keeps_ai_results(self):
        app.dependency_overrides[require_superuser] = lambda: SessionUser(username="admin", is_superuser=True)
        self.addCleanup(app.dependency_overrides.pop, require_superuser, None)
        self.enqueue()
        self.process()
        settings = RecorderSettings(_env_file=None, snapshot_dir=self.root, dahau_password="test-only")
        app.dependency_overrides[require_user] = lambda: "operator"
        self.addCleanup(app.dependency_overrides.pop, require_user, None)
        with patch("app.recognition.RecorderSettings", return_value=settings), patch(
            "app.snapshot_cleanup._delete_sql", side_effect=pyodbc.Error("unavailable"),
        ), patch(
            "app.snapshot_batches._acquire_lock", return_value=MagicMock(),
        ), TestClient(app) as client:
            self.assertEqual(client.delete("/api/recognitions").status_code, 503)
        self.assertEqual(self.queue.page(self.source).summary.completed, 1)

    def test_deletion_cancels_inflight_job_even_if_same_snapshot_is_requeued(self):
        app.dependency_overrides[require_superuser] = lambda: SessionUser(username="admin", is_superuser=True)
        self.addCleanup(app.dependency_overrides.pop, require_superuser, None)
        item_id, path = self.enqueue()
        entered, release = Event(), Event()
        def analyze(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("Test did not release model.")
            return self.result
        self.analyze_screenshot.side_effect = analyze
        row = self.queue.claim(self.owner)
        worker = Thread(target=analysis.process_item, args=(self.queue, row))
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(5))
        settings = RecorderSettings(_env_file=None, snapshot_dir=self.root, dahau_password="test-only")
        app.dependency_overrides[require_user] = lambda: "operator"
        self.addCleanup(app.dependency_overrides.pop, require_user, None)
        with patch("app.recognition.RecorderSettings", return_value=settings), patch(
            "app.recognition.repository.delete_records", return_value=0,
        ), patch(
            "app.snapshot_batches._acquire_lock", return_value=MagicMock(),
        ), TestClient(app) as client:
            self.assertEqual(client.delete("/api/recognitions").status_code, 200)
        self.queue.enqueue(self.source, item_id, path, "001", "Hong Kong", 1, self.captured,
                           recorder_key="ab" * 32)
        release.set()
        worker.join(5)
        self.assertFalse(worker.is_alive())
        self.save_record.assert_not_called()
        item = self.queue.page(self.source).items[0]
        self.assertEqual((item.status, item.record), ("queued", None))

    def test_cancelled_worker_failure_does_not_change_requeued_job(self):
        item_id, path = self.enqueue()
        entered, release = Event(), Event()
        def analyze(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("Test did not release model.")
            raise RetryableAnalysisError("Retry.", 60, True)
        self.analyze_screenshot.side_effect = analyze
        worker = Thread(target=analysis.process_item, args=(self.queue, self.queue.claim(self.owner)))
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(5))
        self.queue.delete_records()
        self.queue.enqueue(self.source, item_id, path, "001", "Hong Kong", 1, self.captured,
                           recorder_key="ab" * 32)
        release.set()
        worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.queue.page(self.source).items[0].status, "queued")
        self.assertIsNotNone(self.queue.claim(self.owner))

    def test_existing_queue_gets_stable_job_generations(self):
        from app.migrate_archive_sqlserver import migrate

        self.queue.release(self.owner)
        root = self.root / "legacy"
        root.mkdir()
        with closing(sqlite3.connect(root / "analysis.sqlite3")) as db, db:
            db.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, source TEXT NOT NULL, input TEXT NOT NULL, "
                       "status TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0, "
                       "available REAL NOT NULL DEFAULT 0, message TEXT NOT NULL DEFAULT '', result TEXT, created REAL NOT NULL)")
            db.execute("INSERT INTO jobs(id, source, input, created) VALUES('legacy', 'source', '{}', 0)")
        migrate(root)
        migrated = analysis.AnalysisQueue(root)
        with migrated.connection() as db:
            generation = db.execute("SELECT generation FROM dbo.snapshot_jobs WHERE id='legacy'").fetchone()[0]
        self.assertTrue(generation)
        with analysis.AnalysisQueue(root).connection() as db:
            self.assertEqual(db.execute("SELECT generation FROM dbo.snapshot_jobs WHERE id='legacy'").fetchone()[0], generation)

    def test_delete_waits_for_inflight_result_commit_then_clears_it(self):
        self.enqueue()
        saving, release, deleted = Event(), Event(), Event()
        def save(*args):
            saving.set()
            if not release.wait(5):
                raise TimeoutError("Test did not release database save.")
        self.save_record.side_effect = save
        worker = Thread(target=analysis.process_item, args=(self.queue, self.queue.claim(self.owner)))
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(release.set)
        self.assertTrue(saving.wait(5))
        def delete():
            self.queue.delete_records()
            deleted.set()
        from app.snapshot_cleanup import _delete_sql
        with patch("app.snapshot_cleanup._delete_sql", wraps=_delete_sql) as remove:
            deleting = Thread(target=delete)
            deleting.start()
            try:
                self.assertFalse(deleted.wait(0.1))
                remove.assert_not_called()
                release.set()
                deleting.join(5)
                worker.join(5)
                self.assertTrue(deleted.is_set())
                remove.assert_called_once()
            finally:
                release.set()
                deleting.join(5)
        self.assertEqual(self.queue.page(self.source).summary.total, 0)

    def test_changed_or_missing_images_fail_before_any_model_call(self):
        for changed in (True, False):
            _, path = self.enqueue()
            if changed:
                path.write_bytes(b"modified")
            else:
                path.unlink()
            self.process()
        self.analyze_screenshot.assert_not_called()
        self.assertEqual(self.queue.page(self.source).summary.failed, 2)
        with self.assertRaises(analysis.QueueError):
            self.queue.enqueue(self.source, uuid4(), self.root.parent / "outside.jpeg",
                               "001", "Hong Kong", 1, self.captured)

    def test_multiple_workers_share_concurrency_bound(self):
        for _ in range(4):
            self.enqueue()
        self.queue.release(self.owner)
        entered, release, finished = Event(), Event(), Event()
        lock = Lock()
        active = maximum = count = 0

        def model(*args, **kwargs):
            nonlocal active, maximum, count
            with lock:
                active += 1
                maximum = max(maximum, active)
                if active == 2:
                    entered.set()
            if not release.wait(5):
                raise TimeoutError("Test did not release model.")
            with lock:
                active -= 1
                count += 1
                if count == 4:
                    finished.set()
            return self.result

        self.analyze_screenshot.side_effect = model
        first = analysis.AnalysisWorker(self.root, 2)
        second = analysis.AnalysisWorker(self.root, 4)
        first.start()
        try:
            self.assertTrue(entered.wait(5))
            second.start()
            release.set()
            self.assertTrue(finished.wait(5))
        finally:
            release.set()
            first.stop()
            if second.thread.ident is not None:
                second.stop()
        self.assertEqual((maximum, count), (2, 4))
        self.assertEqual(self.queue.page(self.source).summary.completed, 4)

    def test_worker_starts_next_review_promptly_when_slot_frees(self):
        self.enqueue()
        self.enqueue()
        self.queue.release(self.owner)
        first_started, release, waiting, second_started = Event(), Event(), Event(), Event()
        calls = 0
        real_wait = analysis.wait

        def model(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                first_started.set()
                if not release.wait(5):
                    raise TimeoutError("Test did not release model.")
            else:
                second_started.set()
            return self.result

        def observing_wait(*args, **kwargs):
            waiting.set()
            return real_wait(*args, **kwargs)

        self.analyze_screenshot.side_effect = model
        worker = analysis.AnalysisWorker(self.root, 1)
        with patch("app.snapshot_analysis.wait", side_effect=observing_wait):
            worker.start()
            try:
                self.assertTrue(first_started.wait(5))
                self.assertTrue(waiting.wait(5))
                release.set()
                self.assertTrue(second_started.wait(0.8))
            finally:
                release.set()
                worker.stop()
        self.assertEqual(self.queue.page(self.source).summary.completed, 2)

    def test_stopping_worker_drains_inflight_without_starting_queued_reviews(self):
        for _ in range(4):
            self.enqueue()
        self.queue.release(self.owner)
        entered, release, completed = Event(), Event(), Event()
        lock = Lock()
        started = finished = 0

        def model(*args, **kwargs):
            nonlocal started, finished
            with lock:
                started += 1
                if started == 2:
                    entered.set()
            if not release.wait(5):
                raise TimeoutError("Test did not release model.")
            with lock:
                finished += 1
                if finished == 2:
                    completed.set()
            return self.result

        self.analyze_screenshot.side_effect = model
        worker = analysis.AnalysisWorker(self.root, 2)
        worker.start()
        try:
            self.assertTrue(entered.wait(5))
            self.queue.stop_source(self.source)
            self.enqueue()
            self.assertEqual(self.queue.page(self.source).summary.stopped, 3)
            release.set()
            self.assertTrue(completed.wait(5))
            self.assertFalse(worker.stopped.wait(1.5))
        finally:
            release.set()
            worker.stop()
        summary = self.queue.page(self.source).summary
        self.assertEqual((started, summary.completed, summary.stopped, summary.queued), (2, 2, 3, 0))

    def test_worker_recovery_does_not_restart_stopped_inflight_review(self):
        self.enqueue()
        self.assertIsNotNone(self.queue.claim(self.owner))
        self.queue.stop_source(self.source)
        self.queue.release(self.owner)
        replacement = str(uuid4())
        self.assertTrue(self.queue.lead(replacement, time.time()))
        summary = self.queue.page(self.source).summary
        self.assertEqual((summary.stopped, summary.analyzing, summary.queued), (1, 0, 0))
        self.assertIsNone(self.queue.claim(replacement))
        self.queue.resume_source(self.source)
        self.assertIsNotNone(self.queue.claim(replacement))

    def api_setup(self, quantity=26):
        settings = RecorderSettings(_env_file=None, snapshot_dir=self.root, dahau_password="test-only")
        for target, result in (
            ("app.snapshot_batches.RecorderSettings", settings),
            ("app.snapshot_analysis_api.RecorderSettings", settings),
            ("app.snapshot_batches._eligible_recorders", [("001", "Hong Kong", "192.0.2.1:81", quantity)]),
            ("app.snapshot_batches.available_shops", frozenset({"001"})),
            ("app.snapshot_analysis_api.vision_configured", True),
        ):
            mock = patch(target, return_value=result)
            self.addCleanup(mock.stop)
            mock.start()
        app.dependency_overrides[require_user] = lambda: "operator"
        self.addCleanup(app.dependency_overrides.pop, require_user, None)
        report, _ = batches._plan_batch("test-only", self.root)
        for item in report.items:
            item.status = "completed"
            item.captured_at = self.captured
            item.has_evidence = True
            path = batches._evidence_path(self.root, report, item)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self.image)
        report.status = "completed"
        batches._write_report(self.root, report)
        return report

    def test_api_pilot_then_all_idempotency_reports_and_settings(self):
        report = self.api_setup()
        base = f"/api/snapshot-analysis/batch/{report.id}"
        with TestClient(app) as client, patch("app.snapshot_batches.Recorder.snapshot") as snapshot:
            endpoint = f"/api/snapshot-batches/{report.id}/analysis"
            for _ in range(2):
                response = client.post(endpoint, json={"limit": 20})
                self.assertEqual(response.status_code, 202)
                self.assertEqual(response.json()["summary"]["total"], 20)
            response = client.post(endpoint, json={"limit": None})
            self.assertEqual(response.json()["summary"]["total"], 26)
            page = client.get(base + "?page=2&page_size=20").json()
            self.assertEqual((len(page["items"]), page["summary"]["queued"]), (6, 26))
            self.assertEqual(client.get(base + "?status=failed").json()["total"], 0)
            exported = client.get(base + "/report")
            self.assertEqual(len(exported.json()["items"]), 26)
            self.assertIn("attachment", exported.headers["content-disposition"])
            self.assertEqual(exported.headers["cache-control"], "no-store")
            self.assertNotIn("192.0.2", exported.text)
            self.assertNotIn("path", exported.text)
            self.assertEqual(client.patch("/api/snapshot-analysis/settings", json={"auto_analyze": True}).status_code, 200)
            self.assertTrue(analysis.AnalysisQueue(self.root).auto_analyze())
            self.assertEqual(client.post(base + "/retry").status_code, 202)
            self.assertEqual(client.post(endpoint, json={"limit": 100000}).status_code, 422)
            with patch("app.snapshot_analysis_api.vision_configured", return_value=False):
                self.assertEqual(client.post(endpoint, json={"limit": 20}).status_code, 503)
                self.assertEqual(client.patch("/api/snapshot-analysis/settings", json={"auto_analyze": False}).status_code, 200)
            snapshot.assert_not_called()
        self.analyze_screenshot.assert_not_called()

    def test_api_single_retry_only_accepts_failed_snapshot_from_selected_report(self):
        report = self.api_setup(3)
        base = f"/api/snapshot-analysis/batch/{report.id}"
        with TestClient(app) as client, patch("app.snapshot_batches.Recorder.snapshot") as snapshot:
            client.post(f"/api/snapshot-batches/{report.id}/analysis", json={"limit": None})
            completed = self.process()["id"]
            selected = self.queue.claim(self.owner)
            self.queue.fail(selected, "Failure to retry.")
            other = self.queue.claim(self.owner)
            self.queue.fail(other, "Other failure.")
            endpoint = f"{base}/items/{selected['id']}/retry"
            self.assertEqual(client.post(f"{base}/items/{completed}/retry").status_code, 409)
            self.assertEqual(client.post(f"{base}/items/{uuid4()}/retry").status_code, 409)
            self.assertEqual(client.post(
                f"/api/snapshot-analysis/batch/{uuid4()}/items/{selected['id']}/retry",
            ).status_code, 409)
            with patch("app.snapshot_analysis_api.vision_configured", return_value=False):
                self.assertEqual(client.post(endpoint).status_code, 503)
            result = client.post(endpoint)
            self.assertEqual(result.status_code, 202)
            self.assertEqual(result.headers["cache-control"], "no-store")
            states = {item["id"]: item["status"] for item in result.json()["items"]}
            self.assertEqual(states, {completed: "completed", selected["id"]: "queued", other["id"]: "failed"})
            self.assertEqual(client.post(endpoint).status_code, 409)
            self.assertEqual(client.post(f"{base}/items/not-a-uuid/retry").status_code, 422)
            self.process()
            self.assertEqual(client.post(endpoint).status_code, 409)
            self.assertEqual(self.analyze_screenshot.call_count, 2)
            snapshot.assert_not_called()

    def test_retired_local_analysis_endpoints_are_unavailable(self):
        report = self.api_setup(1)
        base = f"/api/snapshot-analysis/batch/{report.id}/items/{report.items[0].id}"
        with TestClient(app) as client:
            self.assertEqual(client.post(base + "/timestamp-fallback").status_code, 404)
            self.assertEqual(client.post(base + "/local-signal").status_code, 404)
        self.analyze_screenshot.assert_not_called()

    def test_api_selects_only_requested_saved_snapshots_without_recapture(self):
        report = self.api_setup(26)
        endpoint = f"/api/snapshot-batches/{report.id}/analysis"
        selected = [str(report.items[1].id), str(report.items[24].id)]
        with TestClient(app) as client, patch("app.snapshot_batches.Recorder.snapshot") as snapshot:
            for _ in range(2):
                response = client.post(endpoint, json={"item_ids": selected})
                self.assertEqual(response.status_code, 202)
                self.assertEqual(response.json()["summary"]["total"], 2)
            items = client.get(f"/api/snapshot-analysis/batch/{report.id}/report").json()["items"]
            self.assertEqual({item["id"] for item in items}, set(selected))
            snapshot.assert_not_called()

    def test_api_rejects_invalid_selection_without_queuing_any_snapshots(self):
        report = self.api_setup(3)
        report.items[1].has_evidence = False
        batches._write_report(self.root, report)
        endpoint = f"/api/snapshot-batches/{report.id}/analysis"
        valid = str(report.items[0].id)
        for body in (
            {"item_ids": []},
            {"item_ids": [valid, str(uuid4())]},
            {"item_ids": [valid, str(report.items[1].id)]},
            {"item_ids": [valid, valid]},
            {"item_ids": [valid], "limit": 20},
        ):
            with self.subTest(body=body), TestClient(app) as client:
                self.assertEqual(client.post(endpoint, json=body).status_code, 422)
                self.assertEqual(self.queue.page(f"batch:{report.id}").summary.total, 0)

    def test_api_selected_missing_file_does_not_partially_enqueue(self):
        report = self.api_setup(2)
        batches._evidence_path(self.root, report, report.items[1]).unlink()
        endpoint = f"/api/snapshot-batches/{report.id}/analysis"
        with TestClient(app) as client:
            response = client.post(endpoint, json={"item_ids": [str(item.id) for item in report.items]})
            self.assertEqual(response.status_code, 503)
        self.assertEqual(self.queue.page(f"batch:{report.id}").summary.total, 0)

    def test_api_selection_rolls_back_if_later_queued_snapshot_changed(self):
        report = self.api_setup(2)
        endpoint = f"/api/snapshot-batches/{report.id}/analysis"
        first, second = report.items
        with TestClient(app) as client:
            response = client.post(endpoint, json={"item_ids": [str(second.id)]})
            self.assertEqual(response.status_code, 202)
            batches._evidence_path(self.root, report, second).write_bytes(self.image + b"changed")
            response = client.post(endpoint, json={"item_ids": [str(first.id), str(second.id)]})
            self.assertEqual(response.status_code, 503)
            items = client.get(f"/api/snapshot-analysis/batch/{report.id}/report").json()["items"]
        self.assertEqual([item["id"] for item in items], [str(second.id)])

    def test_stop_and_resume_preserves_inflight_and_future_jobs_for_one_source(self):
        report = self.api_setup(1)
        self.source = f"batch:{report.id}"
        for _ in range(4):
            self.enqueue()
        first = self.queue.claim(self.owner)
        second = self.queue.claim(self.owner)
        base = f"/api/snapshot-analysis/batch/{report.id}"
        with TestClient(app) as client:
            response = client.post(base + "/stop")
            self.assertEqual(response.status_code, 202)
            self.assertEqual((response.json()["summary"]["analyzing"], response.json()["summary"]["stopped"]), (2, 2))
            self.assertTrue(response.json()["summary"]["stop_requested"])
            self.assertIsNone(self.queue.claim(self.owner))
            self.enqueue()
            analysis.process_item(self.queue, first)
            self.queue.fail(second, "Retry later.", delay=1)
            summary = self.queue.page(self.source).summary
            self.assertEqual((summary.completed, summary.stopped, summary.queued), (1, 4, 0))
            self.assertIsNone(self.queue.claim(self.owner))
            other_source = f"batch:{uuid4()}"
            other_id = uuid4()
            other_path = self.root / f"{other_id}.jpeg"
            other_path.write_bytes(self.image)
            self.queue.enqueue(other_source, other_id, other_path, "002", "Hong Kong", 1, self.captured)
            self.assertEqual(self.queue.claim(self.owner)["id"], str(other_id))
            response = client.post(base + "/resume")
            self.assertEqual(response.status_code, 202)
            self.assertFalse(response.json()["summary"]["stop_requested"])
            self.assertEqual(response.json()["summary"]["queued"], 4)
            self.assertIsNotNone(self.queue.claim(self.owner))

    def test_authentication_and_csrf_protect_queue_mutations(self):
        report = self.api_setup()
        app.dependency_overrides.pop(require_user)
        with TestClient(app) as client:
            self.assertEqual(client.get("/api/snapshot-analysis/settings").status_code, 401)
            for endpoint in (f"/api/snapshot-batches/{report.id}/analysis",
                             f"/api/snapshot-analysis/batch/{report.id}/retry",
                             f"/api/snapshot-analysis/batch/{report.id}/stop",
                             f"/api/snapshot-analysis/batch/{report.id}/resume",
                             f"/api/snapshot-batches/{report.id}/stop/DAHAU"):
                self.assertEqual(client.post(endpoint, json={}).status_code, 403)
                self.assertEqual(client.post(endpoint, json={}, headers={"X-Requested-With": "XMLHttpRequest"}).status_code, 401)
            self.assertEqual(client.patch("/api/snapshot-analysis/settings", json={"auto_analyze": True}).status_code, 403)

    def test_manual_auto_enqueue_failure_does_not_fail_capture(self):
        report = self.api_setup(2)
        for item in report.items:
            item.status = "pending"
            item.has_evidence = False
        report.auto_analyze = True
        recorder = MagicMock()
        recorder.snapshot.return_value = self.image
        with patch("app.snapshot_analysis.AnalysisQueue.enqueue", side_effect=analysis.QueueError("Queue unavailable")):
            batches._capture_batch(self.root, report, {1: recorder}, MagicMock())
        self.assertEqual((report.status, report.summary().completed, report.summary().saved), ("completed", 2, 2))
        self.assertEqual(report.analysis_error, "Queue unavailable")
        self.assertFalse(report.error)

    def test_auto_setting_enqueues_new_capture_and_results_are_independent(self):
        self.api_setup(2)
        self.queue.set_auto_analyze(True)
        with TestClient(app) as client, patch(
            "app.snapshot_batches.Recorder.snapshot", return_value=self.image,
        ), patch("app.snapshot_batches._acquire_lock", return_value=MagicMock()):
            with patch("app.snapshot_analysis_api.vision_configured", return_value=False):
                response = client.post("/api/snapshot-batches")
            self.assertEqual(response.status_code, 202)
            batch_id = response.json()["id"]
            source = f"batch:{batch_id}"
            self.assertEqual(self.queue.page(source).summary.queued, 2)
            self.analyze_screenshot.assert_not_called()
            self.process()
            result = client.get(f"/api/snapshot-analysis/batch/{batch_id}").json()
            self.assertEqual((result["summary"]["completed"], result["summary"]["queued"]), (1, 1))
            capture = batches._read_report(self.root, response.json()["id"])
            self.assertEqual((capture.summary().completed, capture.summary().failed), (2, 0))

    def test_sql_committed_before_worker_restart_is_not_analyzed_again(self):
        _, path = self.enqueue()
        self.process()
        record = self.save_record.call_args.args[0]
        with self.queue.connection() as db:
            db.execute("UPDATE dbo.snapshot_jobs SET status='queued', result=NULL")
        self.get_record.return_value = record
        path.unlink()
        self.process()
        self.analyze_screenshot.assert_called_once()
        self.save_record.assert_called_once()
        self.assertEqual(self.queue.page(self.source).summary.completed, 1)

    def test_scheduled_analysis_queues_without_running_model_and_keeps_capture_status(self):
        recorder = MagicMock()
        recorder.base = "http://192.0.2.1:81"
        recorder.snapshot.return_value = self.image
        item_id = uuid4()
        day = self.captured.date()
        with patch("app.scheduled_inspection._execute") as execute:
            scheduled._capture_channels(recorder, "stable", "001", "Hong Kong",
                                        [(1, "Channel 1 [stable]", item_id)], day, self.root, True)
        self.assertEqual(execute.call_args.args[1], "completed")
        page = self.queue.page(f"scheduled:{day}")
        self.assertEqual((page.summary.queued, page.items[0].id), (1, item_id))
        self.analyze_screenshot.assert_not_called()
        self.save_record.assert_not_called()


class SnapshotRetryUnitTest(unittest.TestCase):
    def test_provider_and_storage_failures_stop_after_five_automatic_retries(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            image = b"archived snapshot"
            (root / "image.jpeg").write_bytes(image)
            item = analysis.AnalysisInput(
                id=uuid4(), shop_code="001", region="Hong Kong", channel=1,
                captured_at=datetime.now(timezone.utc), path="image.jpeg",
                digest=hashlib.sha256(image).hexdigest(),
            )
            row = {"id": str(item.id), "input": item.model_dump_json(), "result": None,
                   "generation": "generation", "attempts": 0}
            queue = analysis.AnalysisQueue(root)
            db = MagicMock()
            db.execute.return_value.rowcount = 1
            for error in (RetryableAnalysisError("Provider rejected request."),
                          pyodbc.OperationalError("Storage unavailable")):
                with self.subTest(error=type(error).__name__), patch.object(
                    queue, "connection", side_effect=lambda: nullcontext(db),
                ), patch("app.snapshot_analysis.repository.get_record", return_value=None), patch.object(
                    queue, "select_comparison", return_value=None,
                ), patch("app.snapshot_analysis.analyze_screenshot", side_effect=error) as review, patch(
                    "app.snapshot_analysis.time.time", return_value=100,
                ):
                    for attempt in range(6):
                        row["attempts"] = attempt
                        db.reset_mock()
                        analysis.process_item(queue, row)
                        parameters = db.execute.call_args.args[1]
                        self.assertEqual(parameters[:2], (attempt < 5, attempt < 5))
                        self.assertEqual(parameters[3], 100 + 4 * 2 ** attempt if attempt < 5 else 0)
                    self.assertIn("retry manually", parameters[2])
                    self.assertEqual(review.call_count, 6)

    def test_rejected_review_is_retried_with_archived_image_and_can_complete(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            image = b"archived snapshot"
            (root / "image.jpeg").write_bytes(image)
            item = analysis.AnalysisInput(
                id=uuid4(), shop_code="001", region="Hong Kong", channel=1,
                captured_at=datetime.now(timezone.utc), path="image.jpeg",
                digest=hashlib.sha256(image).hexdigest(),
            )
            row = {"id": str(item.id), "input": item.model_dump_json(), "result": None,
                   "generation": "generation", "attempts": 0}
            queue = MagicMock(root=root)
            queue.select_comparison.return_value = None
            queue.cache_result.return_value = True
            result = ScreenshotAnalysis(
                evidence=image, width=32, height=24, analyzer_version="vision-llm-v2",
                checks=[RecognitionCheck(category="signal", status="pass", explanation="Visible.")],
            )
            with patch("app.snapshot_analysis.repository.get_record", return_value=None), patch(
                "app.snapshot_analysis.analyze_screenshot",
                side_effect=[RetryableAnalysisError("Provider rejected request."), result],
            ) as review:
                analysis.process_item(queue, row)
                queue.fail.assert_called_once_with(row, "Provider rejected request.", delay=4, rate_limited=False)
                queue.finish.assert_not_called()
                row["attempts"] = 1
                analysis.process_item(queue, row)
            self.assertEqual(review.call_count, 2)
            self.assertEqual([call.args[0] for call in review.call_args_list], [image, image])
            self.assertEqual(queue.finish.call_args.args[1].id, item.id)
            self.assertEqual(queue.finish.call_args.args[2], image)

    def test_http_rejection_then_success_runs_real_review_pipeline(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            buffer = BytesIO()
            Image.new("RGB", (32, 24), "gray").save(buffer, "JPEG")
            image = buffer.getvalue()
            (root / "image.jpeg").write_bytes(image)
            item = analysis.AnalysisInput(
                id=uuid4(), shop_code="001", region="Hong Kong", channel=1,
                captured_at=datetime.now(timezone.utc), path="image.jpeg",
                digest=hashlib.sha256(image).hexdigest(),
            )
            row = {"id": str(item.id), "input": item.model_dump_json(), "result": None,
                   "generation": "generation", "attempts": 0}
            queue = MagicMock(root=root)
            queue.select_comparison.return_value = None
            queue.cache_result.return_value = True
            explanation = {"en": "Visible.", "zh_hant": "可見。", "zh_hans": "可见。"}
            result = {
                "signal": {"status": "pass", "explanation": explanation},
                "scene": {"status": "not_assessed", "explanation": explanation},
                "timestamp": {"state": "missing", "reading": None, "comparison": "not_assessed"},
            }
            rejected, accepted = MagicMock(), MagicMock()
            rejected.status = 400
            rejected.getheader.return_value = None
            accepted.status = 200
            accepted.read.return_value = json.dumps({
                "choices": [{"message": {"content": json.dumps(result)}}],
            }).encode()
            with patch("app.snapshot_analysis.repository.get_record", return_value=None), patch(
                "app.vision_analysis.load_vision_settings", return_value=VisionSettings(api_key="test-key"),
            ), patch("app.vision_analysis.load_checking_rules", return_value=RuleValues()), patch(
                "app.vision_analysis.HTTPSConnection",
            ) as factory:
                factory.return_value.getresponse.side_effect = [rejected, accepted]
                analysis.process_item(queue, row)
                self.assertEqual(queue.fail.call_args.kwargs["delay"], 4)
                self.assertFalse(queue.finish.called)
                row["attempts"] = 1
                analysis.process_item(queue, row)
            self.assertEqual(factory.return_value.request.call_count, 2)
            self.assertEqual(queue.finish.call_args.args[1].id, item.id)
            self.assertEqual(queue.finish.call_args.args[2], image)
