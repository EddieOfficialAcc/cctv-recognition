from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, call, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app import channel_management
from app.auth import require_user
from app.channel_exclusions import ChannelObservation
from app.recorder import RecorderAuthenticationError, RecorderChannelNotFoundError, RecorderError, RecorderSettings
from app.snapshot_storage import SnapshotStorageError


class ChannelManagementPerformanceTest(unittest.TestCase):
    def test_inventory_uses_one_bulk_read_and_keeps_filters_and_pagination(self):
        observation = ChannelObservation(
            channel=2, status="not_found", message="missing",
            checked_at=datetime(2026, 12, 4, tzinfo=timezone.utc),
        )
        rows = [(str(i), "Hong Kong", f"192.0.2.{i + 1}", 2) for i in range(100)]
        store = MagicMock()
        store.inventory.return_value = ({"key-5": {2: observation}}, {"key-5": {2: "user"}})
        with patch("app.channel_management.RecorderSettings") as settings, patch(
            "app.channel_management.ChannelExclusions", return_value=store,
        ), patch("app.snapshot_catalog.SnapshotCatalog", side_effect=AssertionError("Inventory must not load batches")), patch(
            "app.channel_management._eligible_recorders", return_value=rows,
        ), patch("app.channel_management._configuration_key", side_effect=lambda row: f"key-{row[0]}"):
            settings.return_value.snapshot_dir = Path("archive")
            page = channel_management.list_channels(
                page=1, page_size=50, search="", status="not_found", excluded_only=True,
            )
        self.assertEqual(page.total, 1)
        self.assertEqual((page.items[0].shop_code, page.items[0].channel, page.items[0].exclusion_reason),
                         ("5", 2, "user"))
        store.inventory.assert_called_once_with()
        store.observations.assert_not_called()
        store.get.assert_not_called()


class ChannelScanTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.settings = RecorderSettings(
            _env_file=None, snapshot_dir=self.root, capture_concurrency=2,
            dahau_password="dahua-test-only", hikvision_password="hikvision-test-only",
        )
        self.rows = [
            ("001", "Hong Kong", "192.0.2.1:81", 2, "DAHAU", "admin", ""),
            ("002", "Macau", "192.0.2.2:81", 1, "HIKVISION", "operator", "db-test-only"),
        ]
        self.connection = MagicMock()
        self.store = MagicMock()
        self.store.channels.side_effect = lambda key, quantity: (
            [1, 2, 7] if key == channel_management._configuration_key(self.rows[0]) else [1]
        )
        self.saved = []
        for target, value in (
            ("RecorderSettings", self.settings), ("DatabaseSettings", MagicMock()),
            ("connect", self.connection), ("ChannelExclusions", self.store),
            ("_eligible_recorders", self.rows),
        ):
            mocked = patch(f"app.channel_management.{target}", return_value=value)
            mocked.start()
            self.addCleanup(mocked.stop)
        save = patch("app.channel_management._save_scan",
                     side_effect=lambda scan: self.saved.append(scan.model_copy(deep=True)))
        self.save = save.start()
        self.addCleanup(save.stop)
        database = patch("app.channel_management.ArchiveDatabase")
        self.db = database.start().return_value
        self.addCleanup(database.stop)
        self.db.execute.return_value.fetchone.return_value = (0,)
        api = FastAPI()
        api.include_router(channel_management.router)
        api.dependency_overrides[require_user] = lambda: "operator"
        self.client = TestClient(api)
        self.addCleanup(self.client.close)
        image = BytesIO()
        Image.new("RGB", (4, 3)).save(image, format="JPEG")
        self.image = image.getvalue()

    def test_scan_checks_existing_channels_without_batches_archives_ai_or_exclusion_changes(self):
        dahua, hikvision = MagicMock(), MagicMock()
        dahua.snapshot.side_effect = [
            self.image, RecorderChannelNotFoundError("Recorder returned HTTP 404."),
            RecorderError("Recorder request timed out."),
        ]
        hikvision.snapshot.return_value = self.image
        self.rows.append(self.rows[0])
        with patch("app.channel_management.Recorder", side_effect=lambda address, *args:
                   dahua if address == "192.0.2.1:81" else hikvision) as recorder, patch(
            "app.snapshot_batches._write_report", side_effect=AssertionError("No capture batches"),
        ), patch("app.snapshot_analysis.AnalysisQueue.enqueue_many", side_effect=AssertionError("No AI jobs")), patch(
            "app.snapshot_storage.save_snapshot", side_effect=AssertionError("No archived snapshots"),
        ):
            response = self.client.post("/api/camera-channels/scan")
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json()["total"], 4)
        self.assertEqual(dahua.snapshot.call_args_list, [call(i, canonical_only=True) for i in (1, 2, 7)])
        hikvision.snapshot.assert_called_once_with(1, canonical_only=True)
        recorder.assert_has_calls([
            call("192.0.2.1:81", "admin", "dahua-test-only", "DAHAU"),
            call("192.0.2.2:81", "operator", "db-test-only", "HIKVISION"),
        ], any_order=True)
        final = self.saved[-1]
        self.assertEqual((final.status, final.checked, final.available, final.not_found, final.unverified),
                         ("completed", 4, 2, 1, 1))
        self.store.get.assert_not_called()
        self.store.record_results.assert_not_called()
        self.store.set_skipped.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])
        self.connection.close.assert_called_once()

    def test_authentication_rejection_stops_further_attempts_and_invalid_images_are_unverified(self):
        for response in (RecorderAuthenticationError("Recorder authentication failed."), b"not an image"):
            with self.subTest(response=response), patch("app.channel_management.Recorder") as recorder:
                if isinstance(response, Exception):
                    recorder.return_value.snapshot.side_effect = response
                else:
                    recorder.return_value.snapshot.return_value = response
                observations = channel_management._probe_recorder(self.rows[0], [1, 2], self.settings)
            self.assertTrue(all(item.status == "unverified" for item in observations))
            if isinstance(response, RecorderAuthenticationError):
                recorder.return_value.snapshot.assert_called_once_with(1, canonical_only=True)
                self.assertTrue(observations[1].message.startswith("Not attempted:"))

    def test_conflicting_scan_does_not_start_or_overwrite_status(self):
        self.db.execute.return_value.fetchone.return_value = (-1,)
        response = self.client.post("/api/camera-channels/scan")
        self.assertEqual(response.status_code, 409)
        self.save.assert_not_called()
        self.store.channels.assert_not_called()
        self.connection.close.assert_called_once()

    def test_empty_configuration_does_not_start_a_scan(self):
        self.rows.clear()
        response = self.client.post("/api/camera-channels/scan")
        self.assertEqual(response.status_code, 422)
        self.save.assert_not_called()
        self.connection.close.assert_called_once()

    def test_scan_requires_authentication(self):
        self.client.app.dependency_overrides.clear()
        self.assertEqual(self.client.post("/api/camera-channels/scan").status_code, 403)
        self.assertEqual(self.client.post(
            "/api/camera-channels/scan", headers={"X-Requested-With": "XMLHttpRequest"},
        ).status_code, 401)
        self.assertEqual(self.client.get("/api/camera-channels/scan").status_code, 401)
        self.save.assert_not_called()

    def test_storage_failure_is_reported_in_scan_state_and_releases_lock(self):
        self.store.record_observations.side_effect = SnapshotStorageError("Database unavailable.")
        with patch("app.channel_management.Recorder") as recorder:
            recorder.return_value.snapshot.return_value = self.image
            response = self.client.post("/api/camera-channels/scan")
        self.assertEqual(response.status_code, 202)
        self.assertEqual(self.saved[-1].status, "failed")
        self.assertEqual(self.saved[-1].checked, 0)
        self.assertIn("failed", self.saved[-1].message)
        self.connection.close.assert_called_once()

    def test_status_detects_interrupted_scan_without_loading_capture_history(self):
        scan = channel_management.ChannelScan(status="running", total=4, checked=1, available=1)
        db = MagicMock()
        db.execute.side_effect = [
            MagicMock(fetchone=lambda: (scan.model_dump_json(),)), MagicMock(fetchone=lambda: (1,)),
        ]
        with patch("app.channel_management.archive_connection") as connection:
            connection.return_value.__enter__.return_value = db
            response = self.client.get("/api/camera-channels/scan")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "interrupted")
        self.assertEqual(response.json()["checked"], 1)

    def test_old_batch_scan_endpoint_is_rejected_before_capture_planning(self):
        from app import snapshot_batches
        api = FastAPI()
        api.include_router(snapshot_batches.router)
        api.dependency_overrides[require_user] = lambda: "operator"
        with TestClient(api) as client, patch("app.snapshot_batches._acquire_lock") as lock, patch(
            "app.snapshot_batches._plan_batch",
        ) as plan:
            response = client.post("/api/snapshot-batches?channel_audit_max=256")
        self.assertEqual(response.status_code, 422)
        lock.assert_not_called()
        plan.assert_not_called()


if __name__ == "__main__":
    unittest.main()
