from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
import os
import sys
import json
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import MagicMock, call, patch
from urllib.error import HTTPError
from uuid import uuid4

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from app import snapshot_batches as batches
from app import channel_management as channels
from app.archive_database import ArchiveRow
from app.auth import SessionUser, require_superuser, require_user
from app.channel_exclusions import ChannelExclusions, ChannelObservation, recorder_key
from app.main import app
from app.recorder import Recorder, RecorderAuthenticationError, RecorderChannelNotFoundError, RecorderError, RecorderSettings
from app import scheduled_inspection as worker
from app.snapshot_storage import SnapshotCapacityError, SnapshotStorageError, save_snapshot
from app.snapshot_analysis import AnalysisInput, AnalysisQueue, QueueError
from app.snapshot_catalog import SnapshotCatalog
from tests.sqlserver_support import SqlServerArchiveTestCase


class CaptureReviewApiTest(unittest.TestCase):
    def setUp(self) -> None:
        api = FastAPI()
        api.include_router(batches.router)
        api.dependency_overrides[require_user] = lambda: "operator"
        self.client = TestClient(api)
        self.addCleanup(self.client.close)
        template = batches.Item(
            id=uuid4(), recorder_index=1, shop_code="001", channel=1, camera_name="Entrance",
            region="Hong Kong", status="completed", coverage_method="configured_count",
            message="", captured_at=None, has_evidence=True, has_record=False,
        )
        items = [template.model_copy(update={"id": uuid4(), "channel": index + 1}) for index in range(22)]
        for index, status, reason in (
            (1, "failed", "Recorder authentication failed."),
            (2, "skipped", "Excluded by operator."),
            (3, "failed", "Recorder request timed out."),
        ):
            items.append(template.model_copy(update={
                "id": uuid4(), "recorder_index": index, "channel": len(items) + 1,
                "status": status, "message": reason, "has_evidence": False,
            }))
        self.report = batches.BatchReport(
            id=uuid4(), started_at=datetime.now(timezone.utc), status="completed", items=items,
            recorder_brands={1: "DAHAU", 2: "HIKVISION"},
        )
        for name, value in (
            ("_refresh_reports", None), ("_read_report", self.report),
            ("_matching_snapshot_shops", []),
            ("_report_recorder_keys", {1: "recorder-one", 2: "recorder-two"}),
            ("RecorderSettings", RecorderSettings(_env_file=None, snapshot_dir=Path("unused-test-archive"))),
        ):
            mock = patch(f"app.snapshot_batches.{name}", return_value=value)
            self.addCleanup(mock.stop)
            mock.start()
        exclusions = patch("app.snapshot_batches.ChannelExclusions")
        self.addCleanup(exclusions.stop)
        self.exclusions = exclusions.start().return_value
        self.exclusions.get.side_effect = lambda key: {24: "operator"} if key == "recorder-two" else {}
        self.exclusions.get_many.side_effect = lambda keys: {
            key: {24: "operator"} for key in keys if key == "recorder-two"
        }

    def test_capture_page_only_fetches_relevant_exclusions_once(self) -> None:
        self.report.recorder_keys = {index: f"recorder-{index}" for index in range(1, 201)}
        with patch("app.snapshot_batches._report_recorder_keys") as resolve:
            response = self.client.get(f"/api/snapshot-batches/{self.report.id}/items",
                                       params={"status": "skipped"})
        resolve.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.exclusions.get_many.assert_called_once_with({"recorder-2"})
        self.exclusions.get.assert_not_called()

    def test_empty_capture_page_does_not_read_exclusions(self) -> None:
        response = self.client.get(f"/api/snapshot-batches/{self.report.id}/items",
                                   params={"status": "skipped", "brand": "DAHAU"})
        self.assertEqual(response.status_code, 200)
        self.exclusions.get_many.assert_not_called()
        self.exclusions.get.assert_not_called()

    def test_legacy_recorder_keys_are_resolved_when_needed(self) -> None:
        response = self.client.get(f"/api/snapshot-batches/{self.report.id}/items",
                                   params={"status": "skipped"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["items"][0]["excluded"])
        self.assertTrue(response.json()["items"][0]["can_exclude"])
        self.exclusions.get_many.assert_called_once_with({"recorder-two"})

    def test_exclusion_read_failure_is_reported(self) -> None:
        self.exclusions.get_many.side_effect = SnapshotStorageError("Archive unavailable.")
        response = self.client.get(f"/api/snapshot-batches/{self.report.id}/items",
                                   params={"status": "skipped"})
        self.assertEqual(response.status_code, 503)

    def test_capture_filters_apply_before_pagination_and_keep_recorded_reasons(self) -> None:
        url = f"/api/snapshot-batches/{self.report.id}/items"
        first = self.client.get(url, params={"status": "issues", "page_size": 1}).json()
        self.assertEqual((first["total"], len(first["items"])), (3, 1))
        self.assertEqual(first["items"][0]["message"], "Recorder authentication failed.")
        second = self.client.get(url, params={"status": "issues", "page_size": 1, "page": 2}).json()
        self.assertEqual(second["items"][0]["status"], "skipped")
        self.assertEqual(second["items"][0]["message"], "Excluded by operator.")
        self.assertTrue(second["items"][0]["excluded"])
        self.assertTrue(second["items"][0]["can_exclude"])
        for status, brand, reason in (
            ("failed", "DAHAU", "Recorder authentication failed."),
            ("skipped", "HIKVISION", "Excluded by operator."),
            ("failed", "UNKNOWN", "Recorder request timed out."),
        ):
            with self.subTest(status=status, brand=brand):
                result = self.client.get(url, params={"status": status, "brand": brand}).json()
                self.assertEqual(result["total"], 1)
                self.assertEqual(result["items"][0]["message"], reason)
        self.assertEqual(self.client.get(url).json()["total"], 25)
        empty = self.client.get(url, params={"status": "skipped", "brand": "DAHAU"}).json()
        self.assertEqual((empty["total"], empty["items"]), (0, []))
        self.report.items[0].status = "capturing"
        active = self.client.get(url, params={"status": "capturing"}).json()
        self.assertEqual(active["total"], 1)
        self.assertEqual(active["items"][0]["id"], str(self.report.items[0].id))

    def test_capture_filters_validate_input_and_do_not_hide_missing_batches(self) -> None:
        url = f"/api/snapshot-batches/{self.report.id}/items"
        for params in ({"status": "invalid"}, {"brand": "invalid"}, {"page": 0}):
            self.assertEqual(self.client.get(url, params=params).status_code, 422)
        with patch("app.snapshot_batches._read_report", side_effect=HTTPException(404, "Snapshot batch not found.")):
            self.assertEqual(self.client.get(url, params={"status": "failed"}).status_code, 404)

    def test_capture_item_api_preserves_rtsp_source_and_stream_metadata(self) -> None:
        item = self.report.items[0].model_copy(update={
            "status": "completed", "has_evidence": True,
            "capture_source": "rtsp", "capture_stream": "sub",
        })
        self.report.items = [item]
        result = self.client.get(f"/api/snapshot-batches/{self.report.id}/items").json()["items"][0]
        self.assertEqual((result["capture_source"], result["capture_stream"]), ("rtsp", "sub"))
        restored = batches.BatchReport.model_validate_json(self.report.model_dump_json()).items[0]
        self.assertEqual((restored.capture_source, restored.capture_stream), ("rtsp", "sub"))

    def test_capture_classification_preserves_legacy_reports_without_health_inferences(self) -> None:
        template = self.report.items[0]
        cases = [
            ("failed", "Recorder request failed or timed out.", False, "unavailable", "network"),
            ("failed", "Recorder authentication failed or digest is unsupported.", False, "unavailable", "authentication"),
            ("failed", "Not attempted: recorder authentication failed on a previous channel.",
             False, "not_attempted", "authentication_blocked"),
            ("failed", "Recorder returned HTTP 404.", False, "unavailable", "endpoint"),
            ("failed", "Recorder returned HTTP 404 for the configured channel.", False, "unavailable", "endpoint"),
            ("failed", "Recorder returned HTTP 400.", False, "unavailable", "endpoint"),
            ("failed", "Recorder returned HTTP 503.", False, "unavailable", "request"),
            ("failed", "The screenshot is corrupt or cannot be decoded safely.", False, "unavailable", "invalid_image"),
            ("failed", "Could not write snapshot to the local archive.", False, "unavailable", "storage"),
            ("failed", "Unrecognized historical error.", False, "unavailable", "unknown"),
            ("completed", "", True, "saved", "none"),
            ("failed", "Historical AI analysis failed.", True, "saved", "none"),
            ("pending", "", False, "pending", "none"),
            ("capturing", "", False, "capturing", "none"),
            ("stopped", "Stopped by user.", False, "stopped", "none"),
            ("interrupted", "Worker interrupted.", False, "interrupted", "none"),
        ]
        for status, message, saved, outcome, issue in cases:
            with self.subTest(message=message, status=status):
                item = template.model_copy(update={"status": status, "message": message, "has_evidence": saved})
                self.report.items = [item]
                response = self.client.get(f"/api/snapshot-batches/{self.report.id}/items")
                self.assertEqual(response.status_code, 200)
                result = response.json()["items"][0]
                self.assertEqual((result["capture_status"], result["capture_issue"]), (outcome, issue))
                self.assertEqual((result["status"], result["message"]), (status, message))
                restored = batches.BatchReport.model_validate_json(self.report.model_dump_json()).items[0]
                self.assertEqual((restored.capture_status, restored.capture_issue), (outcome, issue))
        for coverage, issue in (("none", "configuration"), ("excluded", "excluded")):
            item = template.model_copy(update={
                "status": "skipped", "coverage_method": coverage, "has_evidence": False,
            })
            self.assertEqual((item.capture_status, item.capture_issue), ("not_attempted", issue))

    def test_capture_issue_filter_combines_with_search_brand_and_pagination(self) -> None:
        template = self.report.items[-1]
        self.report.items = [
            template.model_copy(update={
                "id": uuid4(), "recorder_index": index, "shop_code": shop, "message": message,
            })
            for index, shop, message in (
                (1, "001", "Recorder returned HTTP 404."),
                (1, "001", "Recorder returned HTTP 400."),
                (1, "002", "Recorder returned HTTP 404."),
                (2, "001", "Recorder returned HTTP 404."),
                (1, "001", "Recorder request failed or timed out."),
            )
        ]
        url = f"/api/snapshot-batches/{self.report.id}/items"
        result = self.client.get(url, params={
            "status": "failed", "brand": "DAHAU", "search": "001", "issue": "endpoint",
            "page_size": 1, "page": 2,
        }).json()
        self.assertEqual((result["total"], len(result["items"])), (2, 1))
        self.assertEqual(result["items"][0]["message"], "Recorder returned HTTP 400.")
        self.assertEqual(self.client.get(url, params={"issue": "offline"}).status_code, 422)

    def test_capture_search_combines_filters_before_pagination(self) -> None:
        url = f"/api/snapshot-batches/{self.report.id}/items"
        result = self.client.get(url, params={"status": "failed", "search": "24", "page_size": 1}).json()
        self.assertEqual((result["total"], result["items"]), (0, []))
        result = self.client.get(url, params={"status": "failed", "search": "25", "page_size": 1}).json()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["channel"], 25)
        result = self.client.get(url, params={"status": "failed", "brand": "DAHAU", "search": " ENTRANCE "}).json()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["channel"], 23)
        self.assertEqual(self.client.get(url, params={"status": "failed", "search": "001"}).json()["total"], 2)
        self.assertEqual(self.client.get(url, params={"search": "x" * 101}).status_code, 422)

    def test_capture_search_matches_shop_name_before_pagination_and_by_region(self) -> None:
        self.report.items[1].region = "Macau"
        url = f"/api/snapshot-batches/{self.report.id}/items"
        with patch("app.snapshot_batches._matching_snapshot_shops", return_value=[("001", "Hong Kong")]) as lookup:
            result = self.client.get(url, params={"search": " Central ", "page_size": 1, "page": 2}).json()
        lookup.assert_called_once_with(" Central ", include_numeric=True)
        self.assertEqual(result["total"], 24)
        self.assertEqual(result["items"][0]["id"], str(self.report.items[2].id))

    def test_capture_report_is_available_inline_without_download_headers(self) -> None:
        response = self.client.get(f"/api/snapshot-batches/{self.report.id}/report")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("content-disposition", response.headers)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json(), self.report.model_dump(mode="json"))


class ShopNameLookupTest(unittest.TestCase):
    def test_numeric_and_ambiguous_names(self) -> None:
        with patch("app.snapshot_batches.connect") as connect, patch("app.snapshot_batches.DatabaseSettings"):
            connect.return_value.cursor.return_value.execute.return_value.fetchall.return_value = [
                ("001", "Hong Kong", "Central 123"), ("001", "Macau", "Other"),
                ("002", "Hong Kong", "Central 123"), ("002", "Hong Kong", None),
            ]
            self.assertEqual(batches._matching_snapshot_shops(" 123 ", include_numeric=True),
                             [("001", "Hong Kong")])
            self.assertEqual(batches._matching_snapshot_shops("123"), [])


class ChannelExclusionBatchReadTest(unittest.TestCase):
    def test_bulk_read_uses_one_connection_and_groups_current_exclusions(self) -> None:
        store = ChannelExclusions(Path("unused-test-archive"))
        with patch.object(store, "_connection") as connection:
            db = connection.return_value.__enter__.return_value
            names = ("recorder_key", "channel", "reason")
            db.execute.return_value = [ArchiveRow(names, values) for values in (
                ("a", 1, "user"), ("a", 3, "not_found"), ("b", 2, "user"),
            )]
            self.assertEqual(store.get_many({"a", "b", "missing"}), {
                "a": {1: "user", 3: "not_found"}, "b": {2: "user"},
            })
            connection.assert_called_once()
            db.execute.assert_called_once()
            sql, parameters = db.execute.call_args.args
            self.assertIn("OPENJSON(?)", sql)
            self.assertEqual(set(json.loads(parameters[0])), {"a", "b", "missing"})
            self.assertEqual(store.get_many(set()), {})
            connection.assert_called_once()


class ChannelExclusionBatchReadSqlTest(SqlServerArchiveTestCase):
    def test_bulk_read_returns_current_requested_recorder_exclusions(self) -> None:
        with TemporaryDirectory() as root:
            store = ChannelExclusions(Path(root))
            store.set_skipped("a", 1, True)
            store.set_skipped("b", 2, True)
            store.set_skipped("other", 3, True)
            self.assertEqual(store.get_many({"a", "b", "missing"}), {"a": {1: "user"}, "b": {2: "user"}})
            store.set_skipped("a", 1, False)
            self.assertEqual(store.get_many({"a", "b"}), {"b": {2: "user"}})


@patch.dict(os.environ, {"SNAPSHOT_ANALYSIS_WORKER_ENABLED": "false"})
class SnapshotBatchesTest(SqlServerArchiveTestCase):
    def setUp(self) -> None:
        super().setUp()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        settings = RecorderSettings(_env_file=None, snapshot_dir=self.root, dahau_password="test-only",
                                    capture_concurrency=1)
        for target, value in (
            ("RecorderSettings", settings),
            ("_acquire_lock", MagicMock()),
            ("_eligible_recorders", [("001", "Hong Kong", "192.0.2.1:81", 3)]),
        ):
            mock = patch(f"app.snapshot_batches.{target}", return_value=value)
            self.addCleanup(mock.stop)
            setattr(self, target, mock.start())
        for target, value in (
            ("RecorderSettings", self.RecorderSettings),
            ("_eligible_recorders", self._eligible_recorders),
        ):
            mock = patch(f"app.channel_management.{target}", value)
            self.addCleanup(mock.stop)
            mock.start()
        app.dependency_overrides[require_user] = lambda: "operator"
        self.addCleanup(app.dependency_overrides.pop, require_user, None)
        app.dependency_overrides[require_superuser] = lambda: SessionUser(username="admin", is_superuser=True)
        self.addCleanup(app.dependency_overrides.pop, require_superuser, None)
        image = BytesIO()
        Image.new("RGB", (4, 3)).save(image, format="PNG")
        self.image = image.getvalue()

    def catalog_report(self, count=3):
        report, _ = batches._plan_batch("test-only")
        template = report.items[0]
        report.items = [template.model_copy(update={
            "id": uuid4(), "channel": index + 1, "camera_name": f"Camera {index + 1}",
            "status": "completed", "has_evidence": True, "captured_at": report.started_at,
        }) for index in range(count)]
        report.status = "completed"
        report.finished_at = report.started_at
        return report

    def test_catalog_backfills_once_and_pages_beyond_one_hundred_without_reading_reports(self) -> None:
        identifiers = []
        for index in range(102):
            report = self.catalog_report()
            report.started_at = datetime(2026, 11, 1, tzinfo=timezone.utc) + timedelta(hours=index)
            directory = self.root / "batches" / str(report.id)
            directory.mkdir(parents=True)
            (directory / "report.json").write_text(report.model_dump_json(), encoding="utf-8")
            identifiers.append(str(report.id))
        with TestClient(app) as client:
            first = client.get("/api/snapshot-batches/library").json()
            self.assertEqual((first["total"], len(first["items"])), (102, 6))
            self.assertEqual(first["items"][0]["id"], identifiers[-1])
            with patch.object(Path, "read_text", side_effect=AssertionError("Must use indexed metadata")):
                last = client.get("/api/snapshot-batches/library?page=17").json()
                self.assertEqual([row["id"] for row in last["items"]], list(reversed(identifiers[:6])))
                self.assertEqual(client.get(f"/api/snapshot-batches/{identifiers[0]}").json()["id"], identifiers[0])
                gallery = client.get(f"/api/snapshot-batches/{identifiers[0]}/gallery").json()
                self.assertEqual((gallery["total"], len(gallery["items"])), (3, 3))
                self.assertEqual(len(client.get("/api/snapshot-batches").json()), 100)

    def test_catalog_filters_before_pagination_and_uses_inclusive_hong_kong_dates(self) -> None:
        reports = [self.catalog_report() for _ in range(3)]
        for report, hour in zip(reports, (15, 16, 17)):
            report.started_at = datetime(2026, 11, 30, hour, tzinfo=timezone.utc)
        reports[1].schedule_name = reports[2].schedule_name = "Weekly"
        reports[2].status = "stopped"
        for report in reports:
            batches._write_report(self.root, report)
        with TestClient(app) as client:
            response = client.get("/api/snapshot-batches/library", params={
                "source": "scheduled", "schedule": "Weekly", "status": "completed",
                "from_date": "2026-12-01", "to_date": "2026-12-01", "page_size": 1,
            })
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["total"], 1)
            self.assertEqual(response.json()["items"][0]["id"], str(reports[1].id))
            self.assertEqual(response.json()["schedules"], ["Weekly"])
            self.assertEqual(client.get("/api/snapshot-batches/library?page_size=101").status_code, 422)
            self.assertEqual(client.get("/api/snapshot-batches/library?from_date=2026-12-02&to_date=2026-12-01").status_code, 422)

    def test_gallery_paginates_saved_and_unsaved_items_and_filters_joined_ai_status(self) -> None:
        report = self.catalog_report(32)
        report.items[-1].has_evidence = False
        report.items[-1].status = "failed"
        batches._write_report(self.root, report)
        queue = AnalysisQueue(self.root)
        with queue.connection() as db:
            for item, status, outcome in zip(report.items, ("completed", "completed", "failed", "queued"),
                                              ("flagged", "needs_review", None, None)):
                entry = AnalysisInput(id=item.id, shop_code=item.shop_code, region=item.region,
                                      channel=item.channel, captured_at=item.captured_at,
                                      path="test.jpeg", digest="test")
                record = batches.RecognitionRecord(
                    id=item.id, shop_code=item.shop_code, camera_name=item.camera_name, region=item.region,
                    filename="test.jpeg", uploaded_at=report.started_at, captured_at=item.captured_at,
                    width=4, height=3, outcome=outcome, analyzer_version="test", checks=[],
                ) if outcome else None
                db.execute("INSERT INTO dbo.snapshot_jobs(id, source, input, status, result, created) VALUES(?,?,?,?,?,?)",
                           (str(item.id), f"batch:{report.id}", entry.model_dump_json(), status,
                            record.model_dump_json() if record else None, item.channel))
        with TestClient(app) as client:
            url = f"/api/snapshot-batches/{report.id}/gallery"
            first = client.get(url).json()
            second = client.get(url, params={"page": 2}).json()
            self.assertEqual((first["total"], first["saved"], first["unsaved"], first["shops"]), (31, 31, 1, 1))
            self.assertEqual((len(first["items"]), len(second["items"])), (24, 7))
            self.assertFalse({row["id"] for row in first["items"]} & {row["id"] for row in second["items"]})
            self.assertEqual([row["channel"] for row in second["items"]], list(range(25, 32)))
            self.assertEqual(len(first["jobs"]), 4)
            self.assertEqual(first["summary"]["flagged"], 1)
            self.assertEqual(client.get(url, params={"status": "not_analyzed"}).json()["total"], 27)
            self.assertEqual(client.get(url, params={"status": "flagged"}).json()["items"][0]["channel"], 1)
            self.assertEqual(client.get(url, params={"status": "failed"}).json()["items"][0]["channel"], 3)
            unsaved = client.get(url, params={"saved": "false"}).json()
            self.assertEqual((unsaved["total"], unsaved["items"][0]["channel"]), (1, 32))
            self.assertEqual(client.get(url, params={"search": "2"}).json()["total"], 1)
            self.assertEqual(client.get(url, params={"search": "001"}).json()["total"], 31)
            self.assertEqual(client.get(url, params={"page": 0}).status_code, 422)
            self.assertEqual(client.get(f"/api/snapshot-batches/{uuid4()}/gallery").status_code, 404)
            with patch("app.snapshot_batches._matching_snapshot_shops", return_value=[]):
                self.assertEqual(client.get(url, params={"search": "recorder 1"}).json()["total"], 31)
                self.assertEqual(client.get(url, params={"search": "rec"}).json()["total"], 31)
                self.assertEqual(client.get(url, params={"search": "recorder 10"}).json()["total"], 0)
                self.assertEqual(client.get(url, params={"search": "Camera 31"}).json()["total"], 1)
            with patch("app.snapshot_batches._matching_snapshot_shops",
                       return_value=[("001", "Hong Kong")]):
                self.assertEqual(client.get(url, params={"search": "Central"}).json()["total"], 31)

    def test_gallery_search_resolves_only_unambiguous_current_shop_names(self) -> None:
        with patch("app.snapshot_batches.connect") as connect, patch("app.snapshot_batches.DatabaseSettings"):
            connect.return_value.cursor.return_value.execute.return_value.fetchall.return_value = [
                ("001", "Hong Kong", "Central"), ("001", "Hong Kong", " Central "),
                ("001", "Macau", "Other"), ("002", "Hong Kong", "Central"),
                ("002", "Hong Kong", None), ("003", "Hong Kong", "Central"),
                ("003", "Hong Kong", "Conflict"), (" ", "Hong Kong", "Central"),
            ]
            self.assertEqual(batches._matching_snapshot_shops(" Central "), [("001", "Hong Kong")])
            connect.reset_mock()
            self.assertEqual(batches._matching_snapshot_shops("001"), [])
            connect.assert_not_called()

    def test_thumbnail_is_small_generated_once_and_evidence_uses_index(self) -> None:
        report = self.catalog_report(1)
        original = BytesIO()
        Image.effect_noise((1920, 1080), 80).convert("RGB").save(original, format="JPEG", quality=95)
        path = batches._evidence_path(self.root, report, report.items[0])
        path.parent.mkdir(parents=True)
        path.write_bytes(original.getvalue())
        batches._write_report(self.root, report)
        SnapshotCatalog(self.root).ensure_imported()
        url = f"/api/snapshot-batches/{report.id}/items/{report.items[0].id}"
        with TestClient(app) as client, patch.object(
            Path, "read_text", side_effect=AssertionError("Evidence must not parse batch reports"),
        ):
            response = client.get(url + "/thumbnail")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["content-type"], "image/webp")
            self.assertLess(len(response.content), len(original.getvalue()) // 4)
            with Image.open(BytesIO(response.content)) as thumbnail:
                self.assertEqual(thumbnail.size, (480, 270))
            with patch("app.snapshot_storage.Image.open", side_effect=AssertionError("Thumbnail must be reused")):
                self.assertEqual(client.get(url + "/thumbnail").content, response.content)
            self.assertEqual(client.get(url + "/evidence").content, original.getvalue())
            self.assertEqual(client.get(f"/api/snapshot-batches/{uuid4()}/items/{report.items[0].id}/thumbnail").status_code, 404)
        app.dependency_overrides.pop(require_user)
        with TestClient(app) as client:
            self.assertEqual(client.get(url + "/thumbnail").status_code, 401)

    def test_catalog_repairs_metadata_after_file_write_succeeds_but_index_commit_fails(self) -> None:
        report = self.catalog_report(1)
        batches._write_report(self.root, report)
        catalog = SnapshotCatalog(self.root)
        catalog.ensure_imported()
        report.items[0].status = "failed"
        with patch.object(SnapshotCatalog, "_store", side_effect=QueueError("Index temporarily unavailable")):
            with self.assertRaises(QueueError):
                batches._write_report(self.root, report)
        recovered = catalog.gallery(report.id, 1, 24)
        self.assertEqual(recovered["items"][0].status, "failed")
        batches._write_report(self.root, report)
        with patch.object(Path, "read_text", side_effect=AssertionError("Journal should be cleared")):
            self.assertEqual(catalog.gallery(report.id, 1, 24)["items"][0].status, "failed")

    def test_batch_saves_jpeg_reports_missing_channel_and_keeps_repeated_runs(self) -> None:
        with TestClient(app) as client, patch(
            "app.snapshot_batches.Recorder.snapshot",
            side_effect=[self.image, RecorderError("Recorder returned HTTP 404."), self.image] * 2,
        ) as snapshot:
            ids = []
            for _ in range(2):
                response = client.post("/api/snapshot-batches")
                self.assertEqual(response.status_code, 202)
                self.assertEqual(response.json()["total"], 3)
                batch_id = response.json()["id"]
                ids.append(batch_id)
                runs = client.get("/api/snapshot-batches").json()
                run = next(run for run in runs if run["id"] == batch_id)
                self.assertEqual((run["status"], run["completed"], run["failed"], run["saved"]),
                                 ("completed", 2, 1, 2))
                items = client.get(f"/api/snapshot-batches/{batch_id}/items").json()
                self.assertEqual([item["status"] for item in items["items"]], ["completed", "failed", "completed"])
                self.assertIn("404", items["items"][1]["message"])
                first = items["items"][0]
                evidence = client.get(f"/api/snapshot-batches/{batch_id}/items/{first['id']}/evidence")
                self.assertEqual(evidence.status_code, 200)
                self.assertEqual(evidence.headers["content-type"], "image/jpeg")
                with Image.open(BytesIO(evidence.content)) as saved:
                    self.assertEqual(saved.format, "JPEG")
                exported = client.get(f"/api/snapshot-batches/{batch_id}/report")
                self.assertEqual(exported.json()["status"], "completed")
                self.assertNotIn("192.0.2", exported.text)
                self.assertNotIn("test-only", exported.text)
                self.assertNotIn("content-disposition", exported.headers)
                missing = items["items"][1]["id"]
                self.assertEqual(client.get(f"/api/snapshot-batches/{batch_id}/items/{missing}/evidence").status_code, 404)
            self.assertNotEqual(*ids)
            self.assertEqual(snapshot.call_args_list, [call(1), call(2), call(3)] * 2)
        self.assertEqual(len(list(self.root.rglob("*.jpeg"))), 4)
        self.assertEqual(len(list(self.root.rglob("report.json"))), 2)

    def test_batch_interrupts_remaining_captures_when_storage_reserve_is_reached(self) -> None:
        def save_once(*args):
            if save_once.count:
                raise SnapshotCapacityError("Snapshot capture stopped: storage is below the free-space reserve.")
            save_once.count += 1
            return save_snapshot(*args)
        save_once.count = 0
        with TestClient(app) as client, patch(
            "app.snapshot_batches.Recorder.snapshot", return_value=self.image,
        ) as capture, patch("app.snapshot_batches.save_snapshot", side_effect=save_once):
            batch_id = client.post("/api/snapshot-batches").json()["id"]
            report = client.get(f"/api/snapshot-batches/{batch_id}/report").json()
            self.assertEqual(report["status"], "interrupted")
            self.assertIn("free-space reserve", report["error"])
            self.assertEqual([item["status"] for item in report["items"]], ["completed", "interrupted", "interrupted"])
            self.assertEqual(capture.call_count, 2)
            evidence = client.get(f"/api/snapshot-batches/{batch_id}/items/{report['items'][0]['id']}/evidence")
            self.assertEqual(evidence.status_code, 200)

    def test_batch_rejects_start_when_storage_reserve_is_reached(self) -> None:
        with TestClient(app) as client, patch(
            "app.snapshot_batches.ensure_snapshot_capacity",
            side_effect=SnapshotCapacityError("Snapshot capture stopped: storage is below the free-space reserve."),
        ):
            response = client.post("/api/snapshot-batches")
            self.assertEqual(response.status_code, 503)
            self.assertIn("free-space reserve", response.json()["detail"])
            self._acquire_lock.assert_not_called()
            self.assertFalse((self.root / "batches").exists())

    def test_delete_all_recognitions_also_removes_capture_only_batches_persistently(self) -> None:
        settings = self.RecorderSettings.return_value
        unrelated = self.root / "keep.jpeg"
        unrelated.write_bytes(self.image)
        with TestClient(app) as client, patch(
            "app.snapshot_batches.Recorder.snapshot", return_value=self.image,
        ), patch("app.recognition.RecorderSettings", return_value=settings), patch(
            "app.recognition.repository.delete_records", return_value=0,
        ):
            batch_id = client.post("/api/snapshot-batches").json()["id"]
            items = client.get(f"/api/snapshot-batches/{batch_id}/items").json()["items"]
            self.assertEqual(len(client.get("/api/snapshot-batches").json()), 1)
            response = client.delete("/api/recognitions")
            self.assertEqual((response.status_code, response.json()), (200, {"deleted": 0}))
            self.assertEqual(client.get("/api/snapshot-batches").json(), [])
            self.assertEqual(client.get(f"/api/snapshot-batches/{batch_id}/report").status_code, 404)
            self.assertEqual(client.get(
                f"/api/snapshot-batches/{batch_id}/items/{items[0]['id']}/evidence",
            ).status_code, 404)
            self.assertFalse((self.root / "batches" / batch_id).exists())
            self.assertTrue(unrelated.is_file())
            with AnalysisQueue(self.root).connection() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM dbo.snapshot_captures").fetchone()[0], 0)
        with TestClient(app) as client:
            self.assertEqual(client.get("/api/snapshot-batches").json(), [])

    def test_delete_all_during_capture_is_rejected_without_deleting_records(self) -> None:
        self._acquire_lock.return_value = None
        with TestClient(app) as client, patch(
            "app.recognition.RecorderSettings", return_value=self.RecorderSettings.return_value,
        ), patch("app.recognition.repository.delete_records") as delete:
            response = client.delete("/api/recognitions")
        self.assertEqual(response.status_code, 409)
        delete.assert_not_called()

    def test_archive_delete_failure_is_explicit_and_retryable(self) -> None:
        with TestClient(app) as client, patch(
            "app.snapshot_batches.Recorder.snapshot", return_value=self.image,
        ), patch("app.recognition.RecorderSettings", return_value=self.RecorderSettings.return_value), patch(
            "app.recognition.repository.delete_records", return_value=0,
        ):
            batch_id = client.post("/api/snapshot-batches").json()["id"]
            with patch("app.snapshot_storage.shutil.rmtree", side_effect=PermissionError("private")):
                response = client.delete("/api/recognitions")
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("private", response.text)
            self.assertTrue((self.root / "batches" / f".retailvision-cleanup-{batch_id}").is_dir())
            self.assertEqual(client.delete("/api/recognitions").status_code, 200)
            self.assertEqual(client.get("/api/snapshot-batches").json(), [])

    def test_batch_cleanup_removes_only_selected_batch_and_linked_data(self) -> None:
        reports = [self.catalog_report(1), self.catalog_report(1)]
        for report in reports:
            batches._write_report(self.root, report)
            item = report.items[0]
            image = batches._evidence_path(self.root, report, item)
            image.parent.mkdir(parents=True, exist_ok=True)
            image.write_bytes(self.image)
            queue = AnalysisQueue(self.root)
            queue.enqueue(f"batch:{report.id}", item.id, image, item.shop_code, item.region,
                          item.channel, item.captured_at)
            queue.register_capture(item.id, image, "a" * 64, item.channel, item.captured_at)
            with queue.connection() as db:
                db.execute("INSERT INTO dbo.recognition_records "
                           "(id,shop_code,camera_name,region,filename,uploaded_at,captured_at,width,height,"
                           "outcome,analyzer_version,evidence) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           (str(item.id), item.shop_code, item.camera_name, item.region, "test.jpeg",
                            report.started_at.replace(tzinfo=None), report.started_at.replace(tzinfo=None),
                            4, 3, "flagged", "test", b"evidence"))
                db.execute("INSERT INTO dbo.snapshot_comparisons(job_id,captured_at,evidence) VALUES(?,?,?)",
                           (str(item.id), None, None))
                db.execute("INSERT INTO dbo.snapshot_stopped_sources(source) VALUES(?)", (f"batch:{report.id}",))
                db.execute("INSERT INTO dbo.snapshot_capture_stops(batch_id,brand) VALUES(?,?)", (str(report.id), "DAHAU"))
                db.execute("INSERT INTO dbo.snapshot_catalog_pending(id) VALUES(?)", (str(report.id),))
        settings = self.RecorderSettings.return_value
        with patch("app.storage_api.RecorderSettings", return_value=settings), TestClient(app) as client:
            listing = client.get("/api/storage/batches")
            self.assertEqual(listing.status_code, 200)
            self.assertEqual(len(listing.json()["items"]), 2)
            self.assertTrue(all(item["size_bytes"] > 0 for item in listing.json()["items"]))
            response = client.delete(f"/api/storage/batches/{reports[0].id}")
            self.assertEqual((response.status_code, response.json()), (200, {"deleted": 1}))
            self.assertEqual(client.delete(f"/api/storage/batches/{reports[0].id}").status_code, 404)
        with AnalysisQueue(self.root).connection() as db:
            for table, field in (("snapshot_items", "id"), ("snapshot_jobs", "id"),
                                 ("snapshot_captures", "id"), ("snapshot_comparisons", "job_id"),
                                 ("recognition_records", "id")):
                for index, report in enumerate(reports):
                    found = db.execute(f"SELECT 1 FROM dbo.{table} WHERE {field}=?",
                                       (str(report.items[0].id),)).fetchone()
                    self.assertEqual(found is not None, index == 1, table)
            for index, report in enumerate(reports):
                for sql, value in (
                    ("SELECT 1 FROM dbo.snapshot_stopped_sources WHERE source=?", f"batch:{report.id}"),
                    ("SELECT 1 FROM dbo.snapshot_capture_stops WHERE batch_id=?", str(report.id)),
                    ("SELECT 1 FROM dbo.snapshot_catalog_pending WHERE id=?", str(report.id)),
                ):
                    self.assertEqual(db.execute(sql, (value,)).fetchone() is not None, index == 1)
        self.assertFalse((self.root / "batches" / str(reports[0].id)).exists())
        self.assertTrue((self.root / "batches" / str(reports[1].id)).exists())

    def test_batch_cleanup_rolls_back_archive_when_sql_fails(self) -> None:
        import pyodbc

        report = self.catalog_report(1)
        batches._write_report(self.root, report)
        settings = self.RecorderSettings.return_value
        with patch("app.storage_api.RecorderSettings", return_value=settings), \
             patch("app.snapshot_cleanup._delete_sql", side_effect=pyodbc.Error("private")), TestClient(app) as client:
            response = client.delete(f"/api/storage/batches/{report.id}")
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("private", response.text)
        self.assertTrue((self.root / "batches" / str(report.id) / "report.json").is_file())
        self.assertFalse((self.root / "batches" / f".retailvision-cleanup-{report.id}").exists())
        self.assertFalse((self.root / "batches" / f".retailvision-cleanup-{report.id}.journal").exists())
        self.assertEqual(SnapshotCatalog(self.root).batch(report.id)["id"], str(report.id))

    def test_batch_cleanup_retry_completes_staged_archive_removal(self) -> None:
        report = self.catalog_report(1)
        batches._write_report(self.root, report)
        settings = self.RecorderSettings.return_value
        with patch("app.storage_api.RecorderSettings", return_value=settings), TestClient(app) as client:
            with patch("app.snapshot_cleanup.shutil.rmtree", side_effect=PermissionError("private")):
                self.assertEqual(client.delete(f"/api/storage/batches/{report.id}").status_code, 503)
            self.assertTrue((self.root / "batches" / f".retailvision-cleanup-{report.id}").is_dir())
            self.assertEqual(client.delete(f"/api/storage/batches/{report.id}").status_code, 200)
        self.assertFalse((self.root / "batches" / f".retailvision-cleanup-{report.id}").exists())
        self.assertFalse((self.root / "batches" / f".retailvision-cleanup-{report.id}.journal").exists())

    def test_cleanup_batch_listing_recovers_crashed_running_batches(self) -> None:
        report = self.catalog_report(1)
        report.status = "running"
        report.items[0].status = "capturing"
        batches._write_report(self.root, report)
        settings = self.RecorderSettings.return_value
        with patch("app.storage_api.RecorderSettings", return_value=settings), TestClient(app) as client:
            response = client.get("/api/storage/batches")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(SnapshotCatalog(self.root).batch(report.id)["status"], "interrupted")

    def test_batch_cleanup_recovers_crashed_running_batch_without_listing(self) -> None:
        report = self.catalog_report(1)
        report.status = "running"
        report.items[0].status = "capturing"
        batches._write_report(self.root, report)
        settings = self.RecorderSettings.return_value
        with patch("app.storage_api.RecorderSettings", return_value=settings), TestClient(app) as client:
            response = client.delete(f"/api/storage/batches/{report.id}")
        self.assertEqual(response.status_code, 200)
        self.assertFalse((self.root / "batches" / str(report.id)).exists())

    def test_cleanup_rejects_running_occurrences_and_recovers_stale_batches(self) -> None:
        report = self.catalog_report(1)
        batches._write_report(self.root, report)
        queue = AnalysisQueue(self.root)
        settings = self.RecorderSettings.return_value
        with queue.connection() as db:
            db.execute("INSERT INTO dbo.review_occurrences "
                       "(id,schedule_id,schedule_name,scheduled_at,finished_at,batch_id,status,message,owner) "
                       "VALUES(?,?,?,?,?,?,?,?,?)",
                       (str(uuid4()), str(uuid4()), "Weekly", 1, None, str(uuid4()), "running", "", "worker"))
        with patch("app.storage_api.RecorderSettings", return_value=settings), TestClient(app) as client:
            listing = client.get("/api/storage/batches")
            self.assertEqual(listing.status_code, 200)
            self.assertEqual(SnapshotCatalog(self.root).batch(report.id)["status"], "completed")
            self.assertEqual(client.delete(f"/api/storage/batches/{report.id}").status_code, 409)
            with patch("app.recognition.RecorderSettings", return_value=settings):
                self.assertEqual(client.delete("/api/recognitions").status_code, 409)
            with queue.connection() as db:
                db.execute("DELETE FROM dbo.review_occurrences")
                db.execute("UPDATE dbo.snapshot_batches SET status='running' WHERE id=?", (str(report.id),))
            self.assertEqual(client.delete(f"/api/storage/batches/{report.id}").status_code, 200)
        self.assertFalse((self.root / "batches" / str(report.id)).exists())

    def test_recognition_history_and_batch_links_use_full_history_by_default(self) -> None:
        from app import recognition_repository
        from tests import isolated_archive_connect

        reports = [self.catalog_report(1), self.catalog_report(1)]
        for index, report in enumerate(reports):
            report.schedule_name = "Weekly"
            batches._write_report(self.root, report)
            item = report.items[0]
            captured = datetime(2026, 12, 1 + index, tzinfo=timezone.utc)
            with AnalysisQueue(self.root).connection() as db:
                db.execute("INSERT INTO dbo.recognition_records "
                           "(id,shop_code,camera_name,region,filename,uploaded_at,captured_at,width,height,"
                           "outcome,analyzer_version,evidence) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           (str(item.id), item.shop_code, item.camera_name, item.region, "test.jpeg",
                            captured.replace(tzinfo=None), captured.replace(tzinfo=None), 4, 3,
                            "flagged" if index == 0 else "needs_review", "test", b"evidence"))
        with patch("app.recognition_repository.connect", side_effect=isolated_archive_connect), \
             patch("app.snapshot_batches._matching_snapshot_shops", return_value=[("001", "Hong Kong")]):
            history = recognition_repository.list_records(1, 20, "Central", None, None)
            latest = recognition_repository.list_records(1, 20, "", None, None, True)
            flagged = recognition_repository.list_records(1, 20, "", "flagged", None)
        self.assertEqual((history.total, history.summary.total), (2, 2))
        self.assertEqual((history.records[0].batch_id, history.records[0].schedule_name),
                         (reports[1].id, "Weekly"))
        self.assertEqual((latest.total, latest.summary.total, latest.records[0].id), (1, 1, reports[1].items[0].id))
        self.assertEqual((flagged.total, flagged.records[0].id), (1, reports[0].items[0].id))

    def test_limited_capture_queues_only_saved_selected_channels(self) -> None:
        key = recorder_key("001", "Hong Kong", Recorder("192.0.2.1:81", "admin", "test-only").base)
        ChannelExclusions(self.root).set_skipped(key, 1, True)
        with TestClient(app) as client, patch("app.snapshot_batches.require_vision") as vision, patch(
            "app.snapshot_batches.Recorder.snapshot", side_effect=[self.image, RecorderError("Failed")]
        ) as snapshot:
            response = client.post("/api/snapshot-batches?capture_limit=2")
            self.assertEqual(response.status_code, 202)
            self.assertEqual(response.json()["total"], 2)
            batch_id = response.json()["id"]
            report = client.get(f"/api/snapshot-batches/{batch_id}/report").json()
            self.assertEqual([(item["channel"], item["status"]) for item in report["items"]],
                             [(2, "completed"), (3, "failed")])
            queued = AnalysisQueue(self.root).page(f"batch:{batch_id}")
            self.assertEqual([str(item.id) for item in queued.items], [report["items"][0]["id"]])
            self.assertEqual(snapshot.call_args_list, [call(2), call(3)])
            vision.assert_called_once()

    def test_planning_does_not_initialize_recorder_http_clients(self) -> None:
        self._eligible_recorders.return_value = [
            ("001", "Hong Kong", "192.0.2.1:81", 3, "DAHAU", "admin", "test-only"),
            ("002", "Hong Kong", "192.0.2.2:81", 2, "HIKVISION", "admin", "test-only"),
        ]
        with patch("app.recorder.build_opener") as build_opener:
            report, recorders = batches._plan_batch("test-only", self.root)
            self.assertEqual(len(report.items), 5)
            self.assertEqual(len(recorders), 2)
            build_opener.assert_not_called()

    def test_limited_capture_validates_limit_and_vision_before_starting(self) -> None:
        with TestClient(app) as client, patch("app.snapshot_batches.require_vision") as vision:
            for value in ("0", "-1", "1.5", "2147483648"):
                self.assertEqual(client.post(f"/api/snapshot-batches?capture_limit={value}").status_code, 422)
            vision.assert_not_called()
        with TestClient(app) as client, patch("app.snapshot_analysis_api.vision_configured", return_value=False):
            response = client.post("/api/snapshot-batches?capture_limit=1")
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["detail"], "Vision analysis is not configured.")
        self._acquire_lock.assert_not_called()

    def test_limit_above_available_rechecks_excluded_channels(self) -> None:
        key = recorder_key("001", "Hong Kong", Recorder("192.0.2.1:81", "admin", "test-only").base)
        ChannelExclusions(self.root).set_skipped(key, 1, True)
        with TestClient(app) as client, patch("app.snapshot_batches.require_vision"), patch(
            "app.snapshot_batches.Recorder.snapshot", return_value=self.image
        ) as snapshot:
            response = client.post("/api/snapshot-batches?capture_limit=99&recheck_skipped=true&brand=DAHAU")
            self.assertEqual(response.status_code, 202)
            self.assertEqual(response.json()["total"], 3)
            report = client.get(f"/api/snapshot-batches/{response.json()['id']}/report").json()
            self.assertEqual([item["channel"] for item in report["items"]], [1, 2, 3])
            self.assertEqual(AnalysisQueue(self.root).page(f"batch:{response.json()['id']}").summary.total, 3)
            self._eligible_recorders.assert_called_with(include_missing_addresses=True, brand="DAHAU")
            self.assertEqual(snapshot.call_args_list, [call(1), call(2), call(3)])

    def test_limited_capture_reports_no_eligible_channels(self) -> None:
        key = recorder_key("001", "Hong Kong", Recorder("192.0.2.1:81", "admin", "test-only").base)
        for channel in (1, 2, 3):
            ChannelExclusions(self.root).set_skipped(key, channel, True)
        with TestClient(app) as client, patch("app.snapshot_batches.require_vision"), patch(
            "app.snapshot_batches.Recorder.snapshot"
        ) as snapshot:
            response = client.post("/api/snapshot-batches?capture_limit=1")
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json()["detail"], "No eligible channels are available for limited capture.")
            snapshot.assert_not_called()

    def test_progress_is_visible_while_capture_runs_and_total_is_stable(self) -> None:
        entered, release = Event(), Event()
        def capture(channel):
            if channel == 2:
                entered.set()
                if not release.wait(5):
                    raise TimeoutError("Test did not release capture.")
            return self.image

        report, recorders = batches._plan_batch("test-only")
        batches._write_report(self.root, report)
        with patch("app.snapshot_batches.Recorder.snapshot", side_effect=capture), ThreadPoolExecutor() as pool:
            future = pool.submit(batches._capture_batch, self.root, report, recorders, MagicMock())
            try:
                self.assertTrue(entered.wait(5))
                with TestClient(app) as client, patch("app.snapshot_batches._acquire_lock", return_value=None):
                    run = client.get("/api/snapshot-batches").json()[0]
                    self.assertEqual((run["total"], run["completed"], run["saved"]), (3, 1, 1))
                    items = client.get(f"/api/snapshot-batches/{report.id}/items").json()["items"]
                    self.assertEqual([item["status"] for item in items], ["completed", "capturing", "pending"])
                    self.assertEqual(client.post("/api/snapshot-batches").status_code, 409)
            finally:
                release.set()
            future.result(timeout=5)
        self.assertEqual(batches._read_report(self.root, report.id).summary().completed, 3)

    def test_batch_progress_splits_brands_and_preserves_unknown_legacy_items(self) -> None:
        self._eligible_recorders.return_value = [
            ("001", "Hong Kong", "192.0.2.1:81", 3, "DAHAU", "admin", "test-only"),
            ("002", "Hong Kong", "192.0.2.2:81", 3, "HIKVISION", "admin", "test-only"),
            ("003", "Hong Kong", None, 1, "HIKVISION", "admin", "test-only"),
        ]
        report, _ = batches._plan_batch("test-only", self.root)
        for item, status in zip(report.items, (
            "completed", "failed", "stopped", "pending", "capturing", "interrupted", "skipped",
        )):
            item.status = status
        report.items[0].has_evidence = True
        report.schedule_name = "Scheduled test"
        batches._write_report(self.root, report)
        legacy = report.model_copy(deep=True, update={"id": uuid4(), "recorder_brands": {}})
        batches._write_report(self.root, legacy)
        partial = report.model_copy(deep=True, update={"id": uuid4(), "recorder_brands": {1: "DAHAU"}})
        batches._write_report(self.root, partial)
        with TestClient(app) as client, patch("app.snapshot_batches._acquire_lock", return_value=None):
            runs = {run["id"]: run for run in client.get("/api/snapshot-batches").json()}
        progress = runs[str(report.id)]["brand_progress"]
        self.assertEqual(progress, [
            {"brand": "DAHAU", "total": 3, "completed": 1, "failed": 1, "skipped": 0,
             "interrupted": 0, "stopped": 1, "saved": 1},
            {"brand": "HIKVISION", "total": 4, "completed": 0, "failed": 0, "skipped": 1,
             "interrupted": 1, "stopped": 0, "saved": 0},
        ])
        self.assertEqual(runs[str(report.id)]["schedule_name"], "Scheduled test")
        unknown = runs[str(legacy.id)]["brand_progress"]
        self.assertEqual([(group["brand"], group["total"]) for group in unknown], [("UNKNOWN", 7)])
        self.assertEqual([(group["brand"], group["total"]) for group in runs[str(partial.id)]["brand_progress"]],
                         [("DAHAU", 3), ("UNKNOWN", 4)])
        self.assertEqual(sum(group["total"] for group in progress), runs[str(report.id)]["total"])

    def test_stop_one_brand_finishes_active_capture_and_continues_other_brand(self) -> None:
        self._eligible_recorders.return_value = [
            ("001", "Hong Kong", "192.0.2.1:81", 2, "DAHAU", "admin", "test-only"),
            ("002", "Hong Kong", "192.0.2.2:81", 2, "HIKVISION", "admin", "test-only"),
        ]
        for stopped_brands, expected in (
            (("DAHAU",), [("DAHAU", 1), ("HIKVISION", 1), ("HIKVISION", 2)]),
            (("HIKVISION",), [("DAHAU", 1), ("DAHAU", 2)]),
            (("DAHAU", "HIKVISION"), [("DAHAU", 1)]),
        ):
            with self.subTest(brands=stopped_brands):
                entered, release = Event(), Event()
                calls = []

                def capture(recorder, channel):
                    calls.append((recorder.brand, channel))
                    if len(calls) == 1:
                        entered.set()
                        if not release.wait(5):
                            raise TimeoutError("Test did not release capture.")
                    return self.image

                report, recorders = batches._plan_batch("test-only", self.root)
                batches._write_report(self.root, report)
                with patch("app.recorder.Recorder.snapshot", new=capture), ThreadPoolExecutor() as pool:
                    future = pool.submit(batches._capture_batch, self.root, report, recorders, MagicMock())
                    try:
                        self.assertTrue(entered.wait(5))
                        with TestClient(app) as client, patch("app.snapshot_batches._acquire_lock", return_value=None):
                            for brand in stopped_brands:
                                response = client.post(f"/api/snapshot-batches/{report.id}/stop/{brand}")
                                self.assertEqual(response.status_code, 202)
                                self.assertIn(brand, response.json()["stop_requested"])
                            self.assertEqual(batches._read_report(self.root, report.id).items[0].status, "capturing")
                            self.assertEqual(client.post(f"/api/snapshot-batches/{report.id}/stop/other").status_code, 422)
                    finally:
                        release.set()
                    future.result(timeout=5)
                result = batches._read_report(self.root, report.id)
                self.assertEqual(calls, expected)
                self.assertEqual(result.status, "stopped")
                self.assertEqual(result.items[0].status, "completed")
                self.assertEqual(result.summary().stopped, 4 - len(expected))

    def test_parallel_recorders_stop_only_unstarted_channels(self) -> None:
        self.RecorderSettings.return_value.capture_concurrency = 2
        self._eligible_recorders.return_value = [
            ("001", "Hong Kong", "192.0.2.1:81", 2, "DAHAU", "admin", "test-only"),
            ("002", "Hong Kong", "192.0.2.2:81", 2, "HIKVISION", "admin", "test-only"),
        ]
        entered = {"DAHAU": Event(), "HIKVISION": Event()}
        release = Event()
        calls = []

        def capture(recorder, channel):
            calls.append((recorder.brand, channel))
            if channel == 1:
                entered[recorder.brand].set()
                if not release.wait(5):
                    raise TimeoutError("Test did not release capture.")
            return self.image

        report, recorders = batches._plan_batch("test-only", self.root)
        batches._write_report(self.root, report)
        with patch("app.recorder.Recorder.snapshot", new=capture), ThreadPoolExecutor() as pool:
            future = pool.submit(batches._capture_batch, self.root, report, recorders, MagicMock())
            try:
                self.assertTrue(entered["DAHAU"].wait(5))
                self.assertTrue(entered["HIKVISION"].wait(5))
                self.assertEqual([item.status for item in batches._read_report(self.root, report.id).items],
                                 ["capturing", "pending", "capturing", "pending"])
                AnalysisQueue(self.root).request_capture_stop(report.id, "DAHAU")
            finally:
                release.set()
            future.result(timeout=5)
        result = batches._read_report(self.root, report.id)
        self.assertEqual([item.status for item in result.items],
                         ["completed", "stopped", "completed", "completed"])
        self.assertCountEqual(calls, [("DAHAU", 1), ("HIKVISION", 1), ("HIKVISION", 2)])

    def test_auth_failure_does_not_retry_rejected_recorder_and_continues_next(self) -> None:
        self._eligible_recorders.return_value.append(("002", "Macau", "192.0.2.2", 1))
        with TestClient(app) as client, patch(
            "app.snapshot_batches.Recorder.snapshot",
            side_effect=[RecorderAuthenticationError("Recorder authentication failed."), self.image],
        ) as snapshot:
            batch_id = client.post("/api/snapshot-batches").json()["id"]
            items = client.get(f"/api/snapshot-batches/{batch_id}/items").json()["items"]
        self.assertEqual(snapshot.call_args_list, [call(1), call(1)])
        self.assertEqual([item["status"] for item in items], ["failed", "failed", "failed", "completed"])
        self.assertIn("Not attempted", items[1]["message"])

    def test_parallel_auth_failure_does_not_retry_its_recorder(self) -> None:
        self.RecorderSettings.return_value.capture_concurrency = 2
        self._eligible_recorders.return_value = [
            ("001", "Hong Kong", "192.0.2.1:81", 2),
            ("002", "Hong Kong", "192.0.2.2:81", 2),
        ]
        calls = []

        def capture(recorder, channel):
            calls.append((recorder.base, channel))
            if recorder.base.endswith("192.0.2.1:81"):
                raise RecorderAuthenticationError("Recorder authentication failed.")
            return self.image

        report, recorders = batches._plan_batch("test-only", self.root)
        batches._write_report(self.root, report)
        with patch("app.recorder.Recorder.snapshot", new=capture):
            batches._capture_batch(self.root, report, recorders, MagicMock())
        result = batches._read_report(self.root, report.id)
        self.assertEqual([item.status for item in result.items],
                         ["failed", "failed", "completed", "completed"])
        self.assertIn("Not attempted", result.items[1].message)
        self.assertCountEqual(calls, [
            (recorders[1].base, 1), (recorders[2].base, 1), (recorders[2].base, 2),
        ])

    def test_batch_captures_dahua_and_hikvision_with_their_own_credentials(self) -> None:
        self._eligible_recorders.return_value = [
            ("001", "Hong Kong", "192.0.2.1:81", 1, "DAHAU", "admin", "dahua-test"),
            ("002", "Hong Kong", "192.0.2.2:81", 2, "HIKVISION", "operator", "hik-test"),
        ]
        requests = []

        def capture(recorder, path, limit):
            requests.append((recorder.brand, recorder.base, path))
            return self.image

        with TestClient(app) as client, patch(
            "app.recorder.Recorder._get", autospec=True, side_effect=capture,
        ), patch("app.recorder.HTTPPasswordMgrWithDefaultRealm") as manager:
            response = client.post("/api/snapshot-batches")
            self.assertEqual(response.status_code, 202)
            items = client.get(f"/api/snapshot-batches/{response.json()['id']}/items").json()["items"]
        self.assertEqual([item["status"] for item in items], ["completed"] * 3)
        self.assertEqual([entry[2] for entry in requests], [
            "/cgi-bin/snapshot.cgi?channel=1",
            "/ISAPI/Streaming/channels/101/picture",
            "/ISAPI/Streaming/channels/201/picture",
        ])
        self.assertEqual([entry[0] for entry in requests], ["DAHAU", "HIKVISION", "HIKVISION"])
        self.assertEqual(manager.return_value.add_password.call_args_list, [
            call(None, "http://192.0.2.1:81", "admin", "dahua-test"),
            call(None, "http://192.0.2.2:81", "operator", "hik-test"),
        ])

    def test_manual_batch_brand_filter_limits_capture_and_rejects_invalid_values(self) -> None:
        rows = [
            ("001", "Hong Kong", "192.0.2.1:81", 1, "DAHAU", "admin", "test-only"),
            ("002", "Hong Kong", "192.0.2.2:81", 1, "HIKVISION", "admin", "test-only"),
        ]
        def select_recorders(*, include_missing_addresses, brand=None):
            return [row for row in rows if brand is None or row[4] == brand]

        self._eligible_recorders.side_effect = select_recorders
        captured = []
        def capture(recorder, channel):
            captured.append((recorder.brand, channel))
            return self.image

        with TestClient(app) as client, patch("app.recorder.Recorder.snapshot", new=capture):
            for query, expected in (
                ("brand=DAHAU", ["DAHAU"]),
                ("brand=HIKVISION", ["HIKVISION"]),
                ("", ["DAHAU", "HIKVISION"]),
            ):
                captured.clear()
                response = client.post(f"/api/snapshot-batches?{query}")
                self.assertEqual(response.status_code, 202)
                self.assertEqual(response.json()["total"], len(expected))
                self.assertEqual([brand for brand, _ in captured], expected)
            self._acquire_lock.reset_mock()
            self.assertEqual(client.post("/api/snapshot-batches?brand=other").status_code, 422)
            self._acquire_lock.assert_not_called()
            rows[:] = [row for row in rows if row[4] == "DAHAU"]
            response = client.post("/api/snapshot-batches?brand=HIKVISION")
            self.assertEqual(response.status_code, 422)
            self.assertIn("selected brand", response.json()["detail"])

    def test_archive_failure_is_reported_without_claiming_saved_image(self) -> None:
        with TestClient(app) as client, patch(
            "app.snapshot_batches.Recorder.snapshot", return_value=self.image,
        ), patch("app.snapshot_batches.save_snapshot", side_effect=SnapshotStorageError("Archive write failed.")):
            batch_id = client.post("/api/snapshot-batches").json()["id"]
            run = client.get("/api/snapshot-batches").json()[0]
            self.assertEqual((run["failed"], run["saved"]), (3, 0))
            report = client.get(f"/api/snapshot-batches/{batch_id}/report").json()
            self.assertTrue(all(item["message"] == "Archive write failed." for item in report["items"]))

    def test_incomplete_report_is_recovered_only_when_no_backend_holds_lock(self) -> None:
        report, _ = batches._plan_batch("test-only")
        batches._write_report(self.root, report)
        with TestClient(app) as client:
            with patch("app.snapshot_batches._acquire_lock", return_value=None):
                self.assertEqual(client.get("/api/snapshot-batches").json()[0]["status"], "running")
            run = client.get("/api/snapshot-batches").json()[0]
            self.assertEqual((run["status"], run["interrupted"]), ("interrupted", 3))
        self.assertEqual(batches._read_report(self.root, report.id).status, "interrupted")

    @unittest.skipUnless(sys.platform == "win32", "Windows report sharing semantics")
    def test_report_reader_does_not_abort_concurrent_progress_update(self) -> None:
        report, _ = batches._plan_batch("test-only")
        batches._write_report(self.root, report)
        destination = self.root / "batches" / str(report.id) / "report.json"
        report.items[0].status = "failed"
        blocked = Event()
        replace = Path.replace

        def observe_replacement(source, target):
            try:
                return replace(source, target)
            except PermissionError:
                blocked.set()
                raise

        with patch.object(Path, "replace", observe_replacement), ThreadPoolExecutor() as pool:
            with destination.open("r"):
                future = pool.submit(batches._write_report, self.root, report)
                self.assertTrue(blocked.wait(2), "The reader should temporarily block replacement on Windows.")
            future.result(timeout=3)
        self.assertEqual(batches._read_report(self.root, report.id).items[0].status, "failed")
        self.assertEqual(list(destination.parent.glob("*.tmp")), [])

    def test_persistent_report_permission_failure_is_bounded_and_preserves_previous_report(self) -> None:
        report, _ = batches._plan_batch("test-only")
        batches._write_report(self.root, report)
        report.items[0].status = "completed"
        error = PermissionError(13, "Access denied")
        error.winerror = 5
        with patch.object(Path, "replace", side_effect=error) as replace, patch(
            "app.snapshot_batches.clock.sleep",
        ) as sleep:
            with self.assertRaises(PermissionError):
                batches._write_report(self.root, report)
        self.assertEqual((replace.call_count, sleep.call_count), (6, 5))
        self.assertEqual(batches._read_report(self.root, report.id).items[0].status, "pending")
        self.assertEqual(list((self.root / "batches" / str(report.id)).glob("*.tmp")), [])

    def test_unexpected_report_failure_persists_safe_diagnostic_for_the_ui(self) -> None:
        report, recorders = batches._plan_batch("test-only")
        batches._write_report(self.root, report)
        error = PermissionError(13, "Private filesystem details")
        error.winerror = 32
        write = batches._write_report
        writes = 0
        def fail_first_write(root, batch):
            nonlocal writes
            writes += 1
            if writes == 1:
                raise error
            write(root, batch)

        with patch("app.snapshot_batches._write_report", side_effect=fail_first_write), self.assertLogs(
            "app.snapshot_batches", level="ERROR",
        ):
            batches._capture_batch(self.root, report, recorders, MagicMock())
        saved = batches._read_report(self.root, report.id)
        self.assertEqual(saved.summary().interrupted, 3)
        self.assertIn("Windows error 32", saved.summary().error)
        self.assertNotIn("Private filesystem details", saved.model_dump_json())
        self.assertTrue(all("Windows error 32" in item.message for item in saved.items))

    def test_planning_rejects_bad_counts_and_duplicates_before_capture(self) -> None:
        self._eligible_recorders.return_value.extend([
            ("001", "Hong Kong", "192.0.2.1:81", 3),
            ("002", "Macau", "192.0.2.2", 0),
        ])
        report, recorders = batches._plan_batch("test-only")
        self.assertEqual((len(report.items), len(recorders)), (5, 1))
        self.assertEqual([item.status for item in report.items], ["pending"] * 3 + ["skipped"] * 2)

    def test_missing_addresses_are_reported_and_do_not_block_other_recorders(self) -> None:
        self._eligible_recorders.return_value.extend([
            ("002", "Macau", None, 2),
            ("003", "Hong Kong", "", 4),
            ("004", "Hong Kong", "   ", 1),
        ])
        with TestClient(app) as client, patch(
            "app.snapshot_batches.Recorder.snapshot", return_value=self.image,
        ) as snapshot:
            batch_id = client.post("/api/snapshot-batches").json()["id"]
            report = client.get(f"/api/snapshot-batches/{batch_id}/report").json()
            run = client.get("/api/snapshot-batches").json()[0]
        self._eligible_recorders.assert_called_once_with(include_missing_addresses=True)
        self.assertEqual((run["total"], run["completed"], run["skipped"]), (6, 3, 3))
        missing = [item for item in report["items"] if item["shop_code"] != "001"]
        self.assertEqual([item["shop_code"] for item in missing], ["002", "003", "004"])
        self.assertTrue(all(item["status"] == "skipped" and "IP address is missing" in item["message"]
                            for item in missing))
        self.assertEqual(snapshot.call_args_list, [call(1), call(2), call(3)])

    def test_empty_configuration_and_missing_password_do_not_start_background_capture(self) -> None:
        self._eligible_recorders.return_value = []
        with TestClient(app) as client:
            self.assertEqual(client.post("/api/snapshot-batches").status_code, 422)
            self.assertFalse((self.root / "batches").exists())
            self.RecorderSettings.return_value = RecorderSettings(_env_file=None, dahau_password="")
            self._acquire_lock.reset_mock()
            self.assertEqual(client.post("/api/snapshot-batches").status_code, 503)
            self._acquire_lock.assert_not_called()

    def test_user_exclusion_persists_skips_network_requests_and_can_be_reenabled(self) -> None:
        with TestClient(app) as client, patch(
            "app.snapshot_batches.Recorder.snapshot", return_value=self.image,
        ) as snapshot:
            batch_id = client.post("/api/snapshot-batches").json()["id"]
            items = client.get(f"/api/snapshot-batches/{batch_id}/items").json()["items"]
            channel = items[1]
            url = f"/api/snapshot-batches/{batch_id}/items/{channel['id']}/exclusion"
            self.assertEqual(client.patch(url, json={"skip": True}).status_code, 200)
            # The next run opens the persisted store again, as a restarted backend would.
            key = recorder_key("001", "Hong Kong", "http://192.0.2.1:81")
            self.assertEqual(ChannelExclusions(self.root).get(key), {2: "user"})
            snapshot.reset_mock()
            next_id = client.post("/api/snapshot-batches").json()["id"]
            next_items = client.get(f"/api/snapshot-batches/{next_id}/items").json()["items"]
            self.assertEqual(snapshot.call_args_list, [call(1), call(3)])
            self.assertEqual(next_items[1]["status"], "skipped")
            self.assertTrue(next_items[1]["excluded"])
            self.assertIn("excluded by a user", next_items[1]["message"])
            self.assertEqual(client.patch(url, json={"skip": False}).status_code, 200)
            snapshot.reset_mock()
            client.post("/api/snapshot-batches")
            self.assertEqual(snapshot.call_args_list, [call(1), call(2), call(3)])

    def test_404_is_learned_only_on_working_recorder_and_recheck_rediscovers_channel(self) -> None:
        with TestClient(app) as client, patch("app.snapshot_batches.Recorder.snapshot") as snapshot:
            snapshot.side_effect = [self.image, RecorderChannelNotFoundError("Recorder returned HTTP 404."),
                                    RecorderError("Recorder request failed or timed out.")]
            client.post("/api/snapshot-batches")
            key = recorder_key("001", "Hong Kong", "http://192.0.2.1:81")
            self.assertEqual(ChannelExclusions(self.root).get(key), {2: "not_found"})
            snapshot.reset_mock()
            snapshot.side_effect = None
            snapshot.return_value = self.image
            client.post("/api/snapshot-batches")
            self.assertEqual(snapshot.call_args_list, [call(1), call(3)])
            snapshot.reset_mock()
            client.post("/api/snapshot-batches?recheck_skipped=true")
            self.assertEqual(snapshot.call_args_list, [call(1), call(2), call(3)])
            self.assertEqual(ChannelExclusions(self.root).get(key), {})
            ChannelExclusions(self.root).set_skipped(key, 2, True)
            snapshot.reset_mock()
            client.post("/api/snapshot-batches?recheck_skipped=true")
            self.assertEqual(snapshot.call_args_list, [call(1), call(2), call(3)])
            self.assertEqual(ChannelExclusions(self.root).get(key), {})

    def test_unsupported_snapshot_endpoint_and_bad_requests_are_not_learned_as_missing(self) -> None:
        key = recorder_key("001", "Hong Kong", "http://192.0.2.1:81")
        with TestClient(app) as client, patch(
            "app.snapshot_batches.Recorder.snapshot",
            side_effect=RecorderChannelNotFoundError("Recorder returned HTTP 404."),
        ):
            client.post("/api/snapshot-batches")
        self.assertEqual(ChannelExclusions(self.root).get(key), {})
        with TestClient(app) as client, patch(
            "app.snapshot_batches.Recorder.snapshot",
            side_effect=[self.image, RecorderError("Recorder returned HTTP 400."), self.image],
        ):
            client.post("/api/snapshot-batches")
        self.assertEqual(ChannelExclusions(self.root).get(key), {})

    def test_legacy_report_exclusion_requires_unique_current_recorder_and_follows_ip_identity(self) -> None:
        report, _ = batches._plan_batch("test-only")
        report.recorder_keys = {}
        report.status = "completed"
        batches._write_report(self.root, report)
        url = f"/api/snapshot-batches/{report.id}/items/{report.items[1].id}/exclusion"
        with TestClient(app) as client:
            self._eligible_recorders.return_value.append(("001", "Hong Kong", "192.0.2.2", 3))
            self.assertEqual(client.patch(url, json={"skip": True}).status_code, 409)
            self._eligible_recorders.return_value.pop()
            self.assertEqual(client.patch(url, json={"skip": True}).status_code, 200)
            self._eligible_recorders.return_value = [("001", "Hong Kong", "192.0.2.99", 3)]
            with patch("app.snapshot_batches.Recorder.snapshot", return_value=self.image) as snapshot:
                client.post("/api/snapshot-batches")
            self.assertEqual(snapshot.call_args_list, [call(1), call(2), call(3)])

    def test_legacy_report_resolves_current_rows_with_brand_and_credentials(self) -> None:
        report, _ = batches._plan_batch("test-only")
        report.recorder_keys = {}
        report.status = "completed"
        batches._write_report(self.root, report)
        self._eligible_recorders.return_value = [
            ("001", "Hong Kong", "192.0.2.1:81", 3, "HIKVISION", "admin", "test-only"),
        ]
        with TestClient(app) as client:
            response = client.get(f"/api/snapshot-batches/{report.id}/items")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["total"], 3)
            self.assertTrue(all(item["can_exclude"] for item in response.json()["items"]))
            item_id = report.items[0].id
            self.assertEqual(client.patch(
                f"/api/snapshot-batches/{report.id}/items/{item_id}/exclusion", json={"skip": True},
            ).status_code, 200)

    def test_scheduled_capture_respects_manual_exclusions_without_contacting_disabled_channel(self) -> None:
        key = recorder_key("001", "Hong Kong", "http://192.0.2.1:81")
        ChannelExclusions(self.root).set_skipped(key, 2, True)
        report_date = batches._utc_now().date()
        with patch("app.scheduled_inspection._recorder_identifier", return_value=str(uuid4())), patch(
            "app.scheduled_inspection._execute",
        ), patch("app.scheduled_inspection._add_item", side_effect=lambda *args: uuid4()) as add, patch(
            "app.scheduled_inspection.Recorder.snapshot", return_value=self.image,
        ) as snapshot:
            worker._process_recorder(
                report_date, 1, ("001", "Hong Kong", "192.0.2.1:81", 3),
                set(), self.root, "test-only", False,
            )
        self.assertEqual(snapshot.call_args_list, [call(1), call(3)])
        self.assertEqual(add.call_args_list[1].args[-3:-1], ("skipped", "excluded"))
        self.assertTrue(all(args.args[0] == report_date for args in add.call_args_list))

    def test_recorder_distinguishes_http_404_from_transient_errors(self) -> None:
        recorder = Recorder("192.0.2.1", "admin", "test-only")
        with patch.object(recorder.opener, "open", side_effect=HTTPError(
            recorder.base, 404, "Not found", {}, None,
        )):
            with self.assertRaises(RecorderChannelNotFoundError):
                recorder.snapshot(2)

    def test_channel_audit_discovers_sparse_numbers_without_ai_and_preserves_manual_exclusions(self) -> None:
        self._eligible_recorders.return_value = [("001", "Hong Kong", "192.0.2.1:81", 2)]
        key = recorder_key("001", "Hong Kong", "http://192.0.2.1:81")
        store = ChannelExclusions(self.root)
        store.set_skipped(key, 2, True)
        AnalysisQueue(self.root).set_auto_analyze(True)
        with TestClient(app) as client, patch(
            "app.snapshot_batches.Recorder.snapshot",
            side_effect=[RecorderChannelNotFoundError("Recorder returned HTTP 404."), self.image,
                         RecorderError("Recorder request failed or timed out."), self.image,
                         RecorderChannelNotFoundError("Recorder returned HTTP 404.")],
        ) as snapshot, patch("app.snapshot_batches._enqueue_item") as enqueue:
            response = client.post("/api/snapshot-batches?channel_audit_max=5")
            self.assertEqual(response.status_code, 202)
            self.assertEqual(response.json()["channel_audit_max"], 5)
            self.assertEqual(snapshot.call_args_list, [call(i, canonical_only=True) for i in range(1, 6)])
            enqueue.assert_not_called()
            report = client.get(f"/api/snapshot-batches/{response.json()['id']}/report").json()
            self.assertFalse(report["auto_analyze"])
            self.assertEqual([item["channel"] for item in report["items"]], [1, 2, 3, 4, 5])
            self.assertEqual(store.get(key), {1: "not_found", 2: "user", 5: "not_found"})
            inventory = client.get("/api/camera-channels").json()["items"]
            self.assertEqual([item["status"] for item in inventory],
                             ["not_found", "available", "unverified", "available", "not_found"])
        planned, _ = batches._plan_batch("test-only", self.root)
        self.assertEqual([(item.channel, item.status) for item in planned.items],
                         [(1, "skipped"), (2, "skipped"), (4, "pending")])
        with patch("app.scheduled_inspection._recorder_identifier", return_value=str(uuid4())), patch(
            "app.scheduled_inspection._add_item", side_effect=lambda *args: uuid4(),
        ) as add:
            plan = worker._prepare_recorder(
                batches._utc_now().date(), 1, self._eligible_recorders.return_value[0],
                set(), "test-only", store,
            )
        self.assertEqual([entry[0] for entry in plan.items], [4])
        self.assertEqual([entry.args[4] for entry in add.call_args_list], [1, 2, 4])

    def test_channel_inventory_imports_old_reports_filters_and_validates_exclusion_identity(self) -> None:
        report, _ = batches._plan_batch("test-only", self.root)
        report.status = "completed"
        report.finished_at = batches._utc_now()
        report.items[0].status = "completed"
        report.items[0].has_evidence = True
        report.items[1].status = "failed"
        report.items[1].message = "Recorder returned HTTP 404."
        report.items[2].status = "failed"
        report.items[2].message = "Recorder request failed or timed out."
        batches._write_report(self.root, report)
        with TestClient(app) as client:
            result = client.get("/api/camera-channels?status=not_found&search=2").json()
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["items"][0]["channel"], 2)
            self.assertFalse(result["items"][0]["excluded"])
            with patch("app.channel_management._read_report", side_effect=AssertionError("Already imported")):
                again = client.get("/api/camera-channels?status=not_found&search=2").json()
            self.assertEqual(again["items"], result["items"])
            key = result["items"][0]["recorder_key"]
            self.assertEqual(client.patch(f"/api/camera-channels/{key}/2", json={"skip": True}).status_code, 200)
            page = client.get("/api/camera-channels?excluded_only=true&search=001&page_size=1").json()
            self.assertEqual(page["total"], 1)
            self.assertEqual(page["items"][0]["exclusion_reason"], "user")
            self.assertEqual(client.patch(f"/api/camera-channels/{key}/2", json={"skip": False}).status_code, 200)
            self.assertEqual(client.get("/api/camera-channels?excluded_only=true").json()["total"], 0)
            self.assertEqual(client.patch(f"/api/camera-channels/{key}/257", json={"skip": True}).status_code, 422)
            self.assertEqual(client.patch(f"/api/camera-channels/{key}/2", json={"skip": "yes"}).status_code, 422)
            self._eligible_recorders.return_value = [("001", "Hong Kong", "192.0.2.99", 3)]
            self.assertEqual(client.patch(f"/api/camera-channels/{key}/2", json={"skip": True}).status_code, 404)
            self.assertEqual(client.get("/api/camera-channels").json()["items"][0]["status"], "unchecked")

    def test_whole_recorder_404_and_timeouts_remain_unexcluded_after_audit(self) -> None:
        key = recorder_key("001", "Hong Kong", "http://192.0.2.1:81")
        for error, status in (
            (RecorderChannelNotFoundError("Recorder returned HTTP 404."), "not_found"),
            (RecorderError("Recorder request failed or timed out."), "unverified"),
        ):
            with self.subTest(status=status), TestClient(app) as client, patch(
                "app.snapshot_batches.Recorder.snapshot", side_effect=error,
            ):
                response = client.post("/api/snapshot-batches?channel_audit_max=4")
                self.assertEqual(response.status_code, 202)
                self.assertEqual(ChannelExclusions(self.root).get(key), {})
                inventory = client.get("/api/camera-channels").json()["items"]
                self.assertTrue(all(item["status"] == status and not item["excluded"] for item in inventory))

    def test_channel_observations_keep_newest_result_and_older_discovered_numbers(self) -> None:
        from datetime import timedelta
        store = ChannelExclusions(self.root)
        now = batches._utc_now()
        store.record_observations({"key": [ChannelObservation(
            channel=8, status="unverified", message="Timed out", checked_at=now,
        )]})
        store.record_observations({"key": [ChannelObservation(
            channel=8, status="available", message="", checked_at=now - timedelta(days=1),
        )]})
        restored = ChannelExclusions(self.root)
        self.assertEqual(restored.observations("key")[8].status, "unverified")
        self.assertEqual(restored.channels("key", 2), [1, 2, 8])

    def test_channel_audit_rejects_invalid_ranges_and_capture_limit_combination(self) -> None:
        with TestClient(app) as client:
            for value in ("0", "257", "-1", "1.5"):
                self.assertEqual(client.post(f"/api/snapshot-batches?channel_audit_max={value}").status_code, 422)
            self.assertEqual(client.post("/api/snapshot-batches?channel_audit_max=4&capture_limit=2").status_code, 422)
        self._acquire_lock.assert_not_called()

    def test_hikvision_audit_does_not_alias_channel_101_to_channel_one(self) -> None:
        recorder = Recorder("192.0.2.1", "admin", "test-only", "HIKVISION")
        with patch.object(
            recorder, "_get", side_effect=RecorderChannelNotFoundError("Recorder returned HTTP 404."),
        ) as get:
            with self.assertRaises(RecorderChannelNotFoundError):
                recorder.snapshot(101, canonical_only=True)
            self.assertEqual([entry.args[0] for entry in get.call_args_list],
                             ["/ISAPI/Streaming/channels/10101/picture"])

    def test_start_releases_session_lock_after_planning_failure(self) -> None:
        self._eligible_recorders.side_effect = RuntimeError("Unexpected planning error")
        connection = self._acquire_lock.return_value
        with self.assertRaises(RuntimeError):
            batches.start_batch(BackgroundTasks())
        self.assertIn("sp_releaseapplock", connection.cursor.return_value.execute.call_args.args[0])
        connection.close.assert_called_once()

    def test_requires_authentication_and_csrf_header(self) -> None:
        app.dependency_overrides.pop(require_user)
        with TestClient(app) as client:
            self.assertEqual(client.get("/api/snapshot-batches").status_code, 401)
            self.assertEqual(client.get("/api/camera-channels").status_code, 401)
            self.assertEqual(client.patch("/api/camera-channels/key/1", json={"skip": True}).status_code, 403)
            self.assertEqual(client.post("/api/snapshot-batches").status_code, 403)
            self.assertEqual(client.post("/api/snapshot-batches", headers={
                "X-Requested-With": "XMLHttpRequest",
            }).status_code, 401)
            path = f"/api/snapshot-batches/{uuid4()}/items/{uuid4()}/exclusion"
            self.assertEqual(client.patch(path, json={"skip": True}).status_code, 403)
            self.assertEqual(client.patch(path, json={"skip": True}, headers={
                "X-Requested-With": "XMLHttpRequest",
            }).status_code, 401)
        self._acquire_lock.assert_not_called()
