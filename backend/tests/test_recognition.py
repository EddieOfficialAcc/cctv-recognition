from datetime import datetime, timezone
from io import BytesIO
import unittest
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
from app.recognition_models import RecognitionCheck, RecognitionRecord, ReviewHistoryEntry, ReviewHistoryPage, ReviewUpdate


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
        width=160, height=90, outcome="flagged", review_status="new", review_note="",
        reviewed_at=None, analyzer_version="vision-llm-v1", checks=checks(),
    )


def checks(signal="flagged"):
    return [
        RecognitionCheck(category="signal", status=signal, explanation="signal"),
        RecognitionCheck(category="timestamp", status="not_assessed", explanation="time"),
        RecognitionCheck(category="scene", status="not_assessed", explanation="scene"),
    ]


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
            for query in ("page=0", "page_size=101", "review_status=bad", "outcome=healthy", "region=bad"):
                with self.subTest(query=query):
                    self.assertEqual(self.client.get(f"/api/recognitions?{query}").status_code, 422)
            listing.assert_not_called()

    def test_missing_records_and_invalid_review_are_explicit(self) -> None:
        record_id = uuid4()
        with patch("app.recognition.repository.get_record", return_value=None):
            self.assertEqual(self.client.get(f"/api/recognitions/{record_id}").status_code, 404)
        with patch("app.recognition.repository.get_evidence", return_value=None):
            self.assertEqual(self.client.get(f"/api/recognitions/{record_id}/evidence").status_code, 404)
        with patch("app.recognition.repository.update_review", return_value=None) as update:
            self.assertEqual(self.client.patch(
                f"/api/recognitions/{record_id}/review", json={"status": "acknowledged", "note": "checked"},
            ).status_code, 404)
            self.assertEqual(update.call_args.args[1].note, "checked")
            self.assertEqual(update.call_args.args[2], "test-user")
            for body in ({"status": "healthy"}, {"status": "new", "note": "x" * 1001}):
                self.assertEqual(self.client.patch(f"/api/recognitions/{record_id}/review", json=body).status_code, 422)

    def test_delete_one_and_all_records_and_missing_record(self) -> None:
        app.dependency_overrides[require_superuser] = lambda: SessionUser(username="admin", is_superuser=True)
        self.addCleanup(app.dependency_overrides.pop, require_superuser, None)
        record_id = uuid4()
        with patch("app.recognition.AnalysisQueue") as queue, patch(
            "app.snapshot_batches.AnalysisQueue", queue,
        ), patch("app.snapshot_batches._acquire_lock", return_value=MagicMock()):
            delete = queue.return_value.delete_records
            delete.side_effect = [1, 0, 3]
            response = self.client.delete(f"/api/recognitions/{record_id}")
            self.assertEqual((response.status_code, response.json()), (200, {"deleted": 1}))
            self.assertEqual(self.client.delete(f"/api/recognitions/{record_id}").status_code, 404)
            response = self.client.delete("/api/recognitions")
            self.assertEqual((response.status_code, response.json()), (200, {"deleted": 3}))
            self.assertEqual(delete.call_args_list[0].args, (record_id,))
            self.assertEqual(delete.call_args_list[2].args, ())
        with patch("app.snapshot_batches.AnalysisQueue") as queue, patch(
            "app.snapshot_batches._acquire_lock", return_value=MagicMock(),
        ):
            queue.return_value.delete_records.side_effect = pyodbc.Error("private")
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

    def test_review_returns_saved_operator_decision_without_changing_checks(self) -> None:
        record = make_record()
        updated = record.model_copy(update={
            "review_status": "false_positive", "review_note": "Unlit store, feed working.",
            "reviewed_at": datetime.now(timezone.utc), "reviewed_by": "test-user",
        })
        with patch("app.recognition.repository.update_review", return_value=updated) as update:
            response = self.client.patch(
                f"/api/recognitions/{record.id}/review",
                json={"status": "false_positive", "note": "Unlit store, feed working."},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["review_status"], "false_positive")
        self.assertEqual(response.json()["checks"], [c.model_dump() for c in record.checks])
        self.assertEqual(response.json()["outcome"], "flagged")
        self.assertEqual(response.json()["reviewed_by"], "test-user")
        self.assertEqual(update.call_args.args[2], "test-user")

    def test_client_cannot_choose_reviewer_or_review_time(self) -> None:
        record_id = uuid4()
        with patch("app.recognition.repository.update_review") as update:
            for field, value in [("reviewed_by", "admin"), ("saved_at", "2026-01-01T00:00:00Z"),
                                 ("username", "admin")]:
                with self.subTest(field=field):
                    response = self.client.patch(f"/api/recognitions/{record_id}/review",
                                                 json={"status": "acknowledged", field: value})
                    self.assertEqual(response.status_code, 422)
            update.assert_not_called()

    def test_review_history_is_paginated_authenticated_and_not_cached(self) -> None:
        record_id = uuid4()
        history = ReviewHistoryPage(entries=[
            ReviewHistoryEntry(id=uuid4(), reviewed_by="admin", saved_at=datetime.now(timezone.utc),
                               review_status="acknowledged", review_note="Checked"),
        ], total=21, page=2, page_size=20)
        with patch("app.recognition.repository.list_review_history", return_value=history) as listing:
            response = self.client.get(f"/api/recognitions/{record_id}/review-history?page=2")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), history.model_dump(mode="json"))
            self.assertEqual(response.headers["cache-control"], "no-store")
            listing.assert_called_once_with(record_id, 2, 20)
            for query in ("page=0", "page_size=101"):
                self.assertEqual(self.client.get(f"/api/recognitions/{record_id}/review-history?{query}").status_code, 422)
        with patch("app.recognition.repository.list_review_history", return_value=None):
            self.assertEqual(self.client.get(f"/api/recognitions/{record_id}/review-history").status_code, 404)
        with patch("app.recognition.repository.list_review_history", side_effect=pyodbc.Error("private details")):
            response = self.client.get(f"/api/recognitions/{record_id}/review-history")
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("private details", response.text)
        app.dependency_overrides.pop(require_user)
        self.assertEqual(self.client.get(f"/api/recognitions/{record_id}/review-history").status_code, 401)
        self.assertEqual(self.client.patch(
            f"/api/recognitions/{record_id}/review", json={"status": "acknowledged"},
            headers={"X-Requested-With": "XMLHttpRequest"},
        ).status_code, 401)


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
                            self.assertEqual(len(cursor.execute.call_args_list[0].args), 17)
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
        cursor.fetchone.side_effect = [(1, 1, 0, 1), (1,)]
        cursor.fetchall.side_effect = [
            [tuple(values)], [(str(record.id), c.category, c.status, c.explanation) for c in record.checks],
        ]
        search = "'; DROP TABLE recognition_records; --"
        with patch("app.recognition_repository.DatabaseSettings"):
            with patch("app.recognition_repository.connect", return_value=connection):
                result = repository.list_records(2, 20, search, "flagged", "new", "Hong Kong")
        self.assertEqual(result.records[0], record)
        summary_query = cursor.execute.call_args_list[0]
        self.assertIn("ROW_NUMBER() OVER (PARTITION BY shop_code, region, camera_name", summary_query.args[0])
        self.assertIn("ORDER BY COALESCE(captured_at, uploaded_at) DESC", summary_query.args[0])
        self.assertIn("FROM latest_records WHERE record_rank = 1", summary_query.args[0])
        count_query = cursor.execute.call_args_list[1]
        self.assertIn("WHERE record_rank = 1 AND", count_query.args[0])
        query = cursor.execute.call_args_list[2]
        self.assertIn("WHERE record_rank = 1 AND", query.args[0])
        self.assertNotIn(search, query.args[0])
        self.assertEqual(query.args[1:], (search, search, search, "flagged", "new", "Hong Kong", 20, 20))

    def test_review_and_history_are_saved_atomically_including_resets(self) -> None:
        for status in ("acknowledged", "new"):
            with self.subTest(status=status):
                connection = MagicMock()
                cursor = connection.cursor.return_value
                cursor.execute.return_value = cursor
                record = make_record().model_copy(update={
                    "review_status": status, "review_note": "verified", "reviewed_by": "test-user",
                })
                cursor.fetchone.return_value = (str(record.id),)
                cursor.fetchall.side_effect = [
                    [tuple(getattr(record, name) for name in repository.FIELD_NAMES)],
                    [(str(record.id), c.category, c.status, c.explanation) for c in record.checks],
                ]
                with patch("app.recognition_repository.DatabaseSettings"), \
                     patch("app.recognition_repository.connect", return_value=connection):
                    result = repository.update_review(
                        record.id, ReviewUpdate(status=status, note=" verified "), "test-user",
                    )
                self.assertEqual(result, record)
                lock, query, history, _, _ = cursor.execute.call_args_list
                self.assertIn("UPDLOCK", lock.args[0])
                self.assertNotIn("outcome =", query.args[0])
                self.assertNotIn("recognition_checks", query.args[0])
                self.assertEqual(query.args[1:3], (status, "verified"))
                self.assertEqual(query.args[4:], ("test-user", str(record.id)))
                self.assertIn("INSERT INTO dbo.recognition_review_history", history.args[0])
                self.assertEqual(history.args[2:4], (str(record.id), "test-user"))
                self.assertIsInstance(history.args[4], datetime)
                self.assertEqual(history.args[5:], (status, "verified"))
                self.assertEqual(query.args[3], history.args[4] if status != "new" else None)
                self.assertFalse(connection.autocommit)
                connection.commit.assert_called_once()
                connection.rollback.assert_not_called()

    def test_missing_record_or_history_failure_never_commits_partial_review(self) -> None:
        for missing in (True, False):
            with self.subTest(missing=missing):
                connection = MagicMock()
                cursor = connection.cursor.return_value
                cursor.execute.return_value = cursor
                cursor.fetchone.return_value = None if missing else (str(uuid4()),)
                if not missing:
                    cursor.execute.side_effect = [cursor, cursor, pyodbc.Error("history insert failed")]
                with patch("app.recognition_repository.DatabaseSettings"), \
                     patch("app.recognition_repository.connect", return_value=connection):
                    if missing:
                        self.assertIsNone(repository.update_review(uuid4(), ReviewUpdate(status="new"), "admin"))
                        self.assertEqual(cursor.execute.call_count, 1)
                    else:
                        with self.assertRaises(pyodbc.Error):
                            repository.update_review(uuid4(), ReviewUpdate(status="acknowledged"), "admin")
                connection.rollback.assert_called_once()
                connection.commit.assert_not_called()

    def test_history_binds_record_and_pagination_and_returns_utc_events(self) -> None:
        connection = MagicMock()
        cursor = connection.cursor.return_value
        cursor.execute.return_value = cursor
        record_id, event_id = uuid4(), uuid4()
        saved_at = datetime(2026, 12, 1, 1, 30)
        cursor.fetchone.side_effect = [(str(record_id),), (21,)]
        cursor.fetchall.return_value = [(str(event_id), "operator", saved_at, "new", "Reset for another check")]
        with patch("app.recognition_repository.DatabaseSettings"), \
             patch("app.recognition_repository.connect", return_value=connection):
            history = repository.list_review_history(record_id, 2, 20)
        self.assertEqual((history.page, history.page_size, history.total), (2, 20, 21))
        self.assertEqual(history.entries[0].reviewed_by, "operator")
        self.assertEqual(history.entries[0].saved_at, saved_at.replace(tzinfo=timezone.utc))
        query = cursor.execute.call_args
        self.assertIn("ORDER BY saved_at DESC, id DESC", query.args[0])
        self.assertEqual(query.args[1:], (str(record_id), 20, 20))

    def test_legacy_record_has_no_invented_reviewer_or_history(self) -> None:
        record = make_record().model_copy(update={"review_status": "acknowledged", "reviewed_at": datetime.now(timezone.utc)})
        self.assertIsNone(record.reviewed_by)
        connection = MagicMock()
        cursor = connection.cursor.return_value
        cursor.execute.return_value = cursor
        cursor.fetchone.side_effect = [(str(record.id),), (0,)]
        cursor.fetchall.return_value = []
        with patch("app.recognition_repository.DatabaseSettings"), \
             patch("app.recognition_repository.connect", return_value=connection):
            history = repository.list_review_history(record.id, 1, 20)
        self.assertEqual(history.entries, [])
        self.assertEqual(history.total, 0)
