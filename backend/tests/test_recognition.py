from datetime import datetime, timezone
from io import BytesIO
import unittest
import os
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pyodbc
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app.inspection import InvalidScreenshot, MAX_UPLOAD_BYTES, analyze_screenshot
from app.vision_analysis import VisionAnalysisResult
from app.main import app
from app.auth import SessionUser, require_superuser, require_user
from app import recognition_repository as repository
from app.recognition_models import RecognitionCheck, RecognitionPage, RecognitionRecord, RecognitionSummary


def screenshot(color="black", textured=False, format="PNG") -> bytes:
    image = Image.new("RGB", (160, 90), color)
    if textured:
        draw = ImageDraw.Draw(image)
        for x in range(0, 160, 16):
            draw.rectangle((x, 10, x + 8, 80), fill="white")
    buffer = BytesIO()
    image.save(buffer, format=format)
    return buffer.getvalue()


def make_record() -> RecognitionRecord:
    return RecognitionRecord(
        id=uuid4(), shop_code="TEST-001", camera_name="CH01", region="Hong Kong",
        filename="test.png", uploaded_at=datetime.now(timezone.utc), captured_at=None,
        width=160, height=90, outcome="flagged", analyzer_version="vision-llm-v1", checks=checks(),
    )


def checks(signal="flagged"):
    return [
        RecognitionCheck(category="signal", status=signal, explanation="signal"),
        RecognitionCheck(category="timestamp", status="not_assessed", explanation="time"),
        RecognitionCheck(category="scene", status="not_assessed", explanation="scene"),
    ]


@patch.dict(os.environ, {"TIMESTAMP_OCR_ENABLED": "false"})
class ScreenshotTest(unittest.TestCase):
    def test_screenshot_is_converted_and_sent_once(self) -> None:
        with patch("app.inspection.analyze", return_value=VisionAnalysisResult(checks())) as analyze:
            analysis = analyze_screenshot(screenshot())
        self.assertEqual(analysis.analyzer_version, "vision-llm-v2")
        self.assertEqual(analyze.call_count, 1)
        self.assertEqual(analyze.call_args.args, (analysis.evidence, [], None, None))
        with Image.open(BytesIO(analysis.evidence)) as evidence:
            self.assertEqual(evidence.format, "JPEG")
            self.assertEqual(evidence.size, (160, 90))

    def test_invalid_oversized_and_unsupported_images_are_rejected(self) -> None:
        for content in (b"", b"not an image", b"x" * (MAX_UPLOAD_BYTES + 1), screenshot(format="GIF")):
            with self.subTest(size=len(content)):
                with self.assertRaises(InvalidScreenshot):
                    analyze_screenshot(content)
        with patch("app.inspection.MAX_IMAGE_PIXELS", 100):
            with self.assertRaisesRegex(InvalidScreenshot, "20 megapixels"):
                analyze_screenshot(screenshot())

    def test_animated_images_rejected(self) -> None:
        buffer = BytesIO()
        Image.new("RGB", (8, 8), "red").save(
            buffer, format="PNG", save_all=True,
            append_images=[Image.new("RGB", (8, 8), "blue")],
        )
        with self.assertRaisesRegex(InvalidScreenshot, "animated"):
            analyze_screenshot(buffer.getvalue())

@patch.dict(os.environ, {"SNAPSHOT_ANALYSIS_WORKER_ENABLED": "false"})
class RecognitionApiTest(unittest.TestCase):
    def setUp(self) -> None:
        app.dependency_overrides[require_user] = lambda: "test-user"
        self.addCleanup(app.dependency_overrides.pop, require_user, None)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_manual_snapshot_upload_is_not_available(self) -> None:
        with patch("app.recognition.repository.save_record") as save:
            response = self.client.post(
                "/api/recognitions", data={"region": "Hong Kong"},
                files={"screenshot": ("test.png", screenshot(), "image/png")},
            )
        self.assertEqual(response.status_code, 405)
        save.assert_not_called()

    def test_existing_record_and_evidence_remain_accessible(self) -> None:
        record = make_record()
        with patch("app.recognition.repository.get_record", return_value=record):
            response = self.client.get(f"/api/recognitions/{record.id}")
        self.assertEqual(response.json()["id"], str(record.id))
        with patch("app.recognition.repository.get_evidence", return_value=b"evidence"):
            response = self.client.get(f"/api/recognitions/{record.id}/evidence")
        self.assertEqual(response.content, b"evidence")
        self.assertEqual(response.headers["content-type"], "image/jpeg")
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_existing_burst_evidence_remains_accessible(self) -> None:
        record_id = uuid4()
        with patch("app.recognition.repository.get_burst_info", return_value=(6, 2.0)):
            response = self.client.get(f"/api/recognitions/{record_id}/burst")
        self.assertEqual(response.json(), {"frame_count": 6, "duration_seconds": 2.0})
        with patch("app.recognition.repository.get_burst_frame", return_value=b"frame"):
            response = self.client.get(f"/api/recognitions/{record_id}/burst/1")
        self.assertEqual(response.content, b"frame")
        self.assertEqual(response.headers["cache-control"], "no-store")
        with patch("app.recognition.repository.get_burst_frame", return_value=None):
            self.assertEqual(self.client.get(f"/api/recognitions/{record_id}/burst/1").status_code, 404)
            self.assertEqual(self.client.get(f"/api/recognitions/{record_id}/burst/0").status_code, 422)

    def test_list_validates_pagination_and_filters(self) -> None:
        with patch("app.recognition.repository.list_records") as listing:
            for query in ("page=0", "page_size=101", "outcome=healthy", "region=bad"):
                with self.subTest(query=query):
                    self.assertEqual(self.client.get(f"/api/recognitions?{query}").status_code, 422)
            listing.assert_not_called()

    def test_missing_records_are_explicit(self) -> None:
        record_id = uuid4()
        with patch("app.recognition.repository.get_record", return_value=None):
            self.assertEqual(self.client.get(f"/api/recognitions/{record_id}").status_code, 404)
        with patch("app.recognition.repository.get_evidence", return_value=None):
            self.assertEqual(self.client.get(f"/api/recognitions/{record_id}/evidence").status_code, 404)

    def test_delete_one_and_all_records_and_missing_record(self) -> None:
        app.dependency_overrides[require_superuser] = lambda: SessionUser(username="admin", is_superuser=True)
        self.addCleanup(app.dependency_overrides.pop, require_superuser, None)
        record_id = uuid4()
        with patch("app.recognition.AnalysisQueue") as queue, patch(
            "app.recognition.delete_all_records", return_value=3,
        ) as delete_all:
            delete = queue.return_value.delete_records
            delete.side_effect = [1, 0]
            response = self.client.delete(f"/api/recognitions/{record_id}")
            self.assertEqual((response.status_code, response.json()), (200, {"deleted": 1}))
            self.assertEqual(self.client.delete(f"/api/recognitions/{record_id}").status_code, 404)
            response = self.client.delete("/api/recognitions")
            self.assertEqual((response.status_code, response.json()), (200, {"deleted": 3}))
            self.assertEqual(delete.call_args_list[0].args, (record_id,))
            delete_all.assert_called_once()
        with patch("app.recognition.delete_all_records", side_effect=pyodbc.Error("private")):
            response = self.client.delete("/api/recognitions")
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("private", response.text)

    def test_only_superusers_can_delete_one_or_all_records(self) -> None:
        record = make_record()
        with patch("app.auth.user_profile", return_value=SessionUser(username="test-user", is_superuser=False)), \
                patch("app.recognition.AnalysisQueue") as queue, \
                patch("app.recognition.delete_all_records") as delete_all, \
                patch("app.recognition.repository.get_record", return_value=record):
            self.assertEqual(self.client.delete(f"/api/recognitions/{record.id}").status_code, 403)
            self.assertEqual(self.client.delete("/api/recognitions").status_code, 403)
            self.assertEqual(self.client.get(f"/api/recognitions/{record.id}").status_code, 200)
            queue.assert_not_called()
            delete_all.assert_not_called()

        with patch("app.auth.user_profile", return_value=SessionUser(username="test-user", is_superuser=True)), \
                patch("app.recognition.AnalysisQueue") as queue, \
                patch("app.recognition.delete_all_records", return_value=2) as delete_all:
            queue.return_value.delete_records.return_value = 1
            self.assertEqual(self.client.delete(f"/api/recognitions/{record.id}").json(), {"deleted": 1})
            self.assertEqual(self.client.delete("/api/recognitions").json(), {"deleted": 2})
            queue.return_value.delete_records.assert_called_once_with(record.id)
            delete_all.assert_called_once()

    def test_baseline_endpoints_are_removed(self) -> None:
        record_id = uuid4()
        self.assertEqual(self.client.get(f"/api/recognitions/{record_id}/baseline").status_code, 404)
        self.assertEqual(self.client.post(f"/api/recognitions/{record_id}/baseline").status_code, 404)

    def test_records_and_summary_no_longer_expose_operator_review(self) -> None:
        record = make_record()
        legacy = RecognitionRecord.model_validate({
            **record.model_dump(),
            "review_status": "false_positive", "review_note": "Unlit store, feed working.",
            "reviewed_at": datetime.now(timezone.utc), "reviewed_by": "test-user",
        })
        self.assertEqual(legacy, record)
        with patch("app.recognition.repository.get_record", return_value=legacy):
            response = self.client.get(f"/api/recognitions/{record.id}")
        self.assertEqual(response.json(), record.model_dump(mode="json"))
        for field in ("review_status", "review_note", "reviewed_at", "reviewed_by"):
            self.assertNotIn(field, response.json())
        page = RecognitionPage(
            records=[record], total=1, page=1, page_size=20,
            summary=RecognitionSummary(total=1, flagged=1, needs_review=0),
        )
        with patch("app.recognition.repository.list_records", return_value=page) as listing:
            response = self.client.get("/api/recognitions?search=TEST&outcome=flagged&region=Hong%20Kong")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), page.model_dump(mode="json"))
        listing.assert_called_once_with(1, 20, "TEST", "flagged", "Hong Kong", False)
        self.assertNotIn("unreviewed", response.json()["summary"])

    def test_latest_scope_is_forwarded_and_validated(self) -> None:
        page = RecognitionPage(records=[], total=0, page=1, page_size=20,
                               summary=RecognitionSummary(total=0, flagged=0, needs_review=0))
        with patch("app.recognition.repository.list_records", return_value=page) as listing:
            self.assertEqual(self.client.get("/api/recognitions?latest_only=true").status_code, 200)
            listing.assert_called_once_with(1, 20, "", None, None, True)
            self.assertEqual(self.client.get("/api/recognitions?latest_only=invalid").status_code, 422)

    def test_operator_review_endpoints_are_removed(self) -> None:
        record_id = uuid4()
        self.assertEqual(self.client.get(f"/api/recognitions/{record_id}/review-history").status_code, 404)
        self.assertEqual(self.client.patch(
            f"/api/recognitions/{record_id}/review", json={"status": "acknowledged"},
            headers={"X-Requested-With": "XMLHttpRequest"},
        ).status_code, 404)


class RecognitionRepositoryTest(unittest.TestCase):
    def test_deletion_is_scoped_and_atomic(self) -> None:
        for record_id in (uuid4(), None):
            with self.subTest(record_id=record_id):
                connection = MagicMock()
                cursor = connection.cursor.return_value
                cursor.execute.return_value = cursor
                cursor.fetchone.return_value = (1 if record_id else 3,)
                with patch("app.recognition_repository.DatabaseSettings"), \
                     patch("app.recognition_repository.connect", return_value=connection):
                    count = repository.delete_records(record_id)
                self.assertEqual(count, 1 if record_id else 3)
                legacy_baseline, records = cursor.execute.call_args_list
                self.assertIn("IF OBJECT_ID(N'dbo.recognition_baselines', N'U') IS NOT NULL", legacy_baseline.args[0])
                self.assertIn("DELETE FROM dbo.recognition_baselines", legacy_baseline.args[0])
                self.assertIn("DELETE FROM dbo.recognition_records", records.args[0])
                self.assertEqual(legacy_baseline.args[1:], (str(record_id),) if record_id else ())
                self.assertEqual(records.args[1:], (str(record_id),) if record_id else ())
                self.assertEqual("WHERE id = ?" in records.args[0], record_id is not None)
                connection.commit.assert_called_once()

    def test_delete_failure_rolls_back_legacy_baseline_cleanup(self) -> None:
        connection = MagicMock()
        connection.cursor.return_value.execute.side_effect = [None, pyodbc.Error("delete failed")]
        with patch("app.recognition_repository.DatabaseSettings"), \
             patch("app.recognition_repository.connect", return_value=connection):
            with self.assertRaises(pyodbc.Error):
                repository.delete_records(uuid4())
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()

    def test_save_is_atomic_and_rolls_back_partial_checks(self) -> None:
        for fail in (False, True):
            with self.subTest(fail=fail):
                connection = MagicMock()
                cursor = connection.cursor.return_value
                if fail:
                    cursor.execute.side_effect = [None, None, pyodbc.Error("check failed")]
                record = make_record()
                with patch("app.recognition_repository.DatabaseSettings"):
                    with patch("app.recognition_repository.connect", return_value=connection):
                        if fail:
                            with self.assertRaises(pyodbc.Error):
                                repository.save_record(record, b"evidence")
                            connection.commit.assert_not_called()
                            connection.rollback.assert_called_once()
                        else:
                            repository.save_record(record, b"evidence")
                            self.assertEqual(cursor.execute.call_count, 4)
                            insert = cursor.execute.call_args_list[0].args
                            self.assertEqual(len(insert), 13)
                            self.assertNotIn("review_status", insert[0])
                            self.assertNotIn("review_note", insert[0])
                            connection.commit.assert_called_once()
                self.assertFalse(connection.autocommit)
                cursor.close.assert_called_once()
                connection.close.assert_called_once()

    def test_list_binds_search_filters_and_returns_checks_with_utc_times(self) -> None:
        connection = MagicMock()
        cursor = connection.cursor.return_value
        record = make_record()
        values = [getattr(record, name) for name in repository.FIELD_NAMES]
        values[0] = str(record.id)
        values[5] = record.uploaded_at.replace(tzinfo=None)
        cursor.execute.return_value = cursor
        cursor.fetchone.side_effect = [(1, 1, 0), (1,)]
        cursor.fetchall.side_effect = [
            [tuple(values)], [(str(record.id), c.category, c.status, c.explanation) for c in record.checks],
        ]
        search = "'; DROP TABLE recognition_records; --"
        with patch("app.recognition_repository.DatabaseSettings"), \
             patch("app.snapshot_batches._matching_snapshot_shops", return_value=[("001", "Hong Kong")]):
            with patch("app.recognition_repository.connect", return_value=connection):
                result = repository.list_records(2, 20, search, "flagged", "Hong Kong")
        self.assertEqual(result.records[0], record)
        summary_query = cursor.execute.call_args_list[0]
        self.assertNotIn("ROW_NUMBER()", summary_query.args[0])
        self.assertIn("FROM dbo.recognition_records", summary_query.args[0])
        count_query = cursor.execute.call_args_list[1]
        self.assertIn("OPENJSON(?)", count_query.args[0])
        query = cursor.execute.call_args_list[2]
        self.assertIn("source.batch_id", query.args[0])
        self.assertNotIn(search, query.args[0])
        self.assertEqual(query.args[1:], (search, search, search, '[["001", "Hong Kong"]]',
                                          "flagged", "Hong Kong", 20, 20))

    def test_latest_scope_ranks_before_filters(self) -> None:
        connection = MagicMock()
        cursor = connection.cursor.return_value
        cursor.execute.return_value = cursor
        cursor.fetchone.side_effect = [(0, 0, 0), (0,)]
        cursor.fetchall.return_value = []
        with patch("app.recognition_repository.DatabaseSettings"), \
             patch("app.recognition_repository.connect", return_value=connection):
            repository.list_records(1, 20, "", "flagged", None, True)
        for call in cursor.execute.call_args_list:
            self.assertIn("ROW_NUMBER() OVER", call.args[0])
            self.assertIn("record_rank = 1", call.args[0])

    def test_record_metadata_identifies_its_batch_and_schedule(self) -> None:
        connection = MagicMock()
        cursor = connection.cursor.return_value
        record, batch = make_record(), uuid4()
        values = [getattr(record, name) for name in repository.FIELD_NAMES]
        values[0] = str(record.id)
        values[5] = record.uploaded_at.replace(tzinfo=None)
        cursor.execute.return_value = cursor
        cursor.fetchall.side_effect = [
            [tuple(values + [str(batch), "Weekly"])],
            [(str(record.id), c.category, c.status, c.explanation) for c in record.checks],
        ]
        with patch("app.recognition_repository.DatabaseSettings"), \
             patch("app.recognition_repository.connect", return_value=connection):
            result = repository.get_record(record.id)
        self.assertEqual((result.batch_id, result.schedule_name), (batch, "Weekly"))
