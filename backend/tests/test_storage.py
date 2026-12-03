from collections import namedtuple
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.auth import require_user
from app.main import app
from app.recorder import RecorderSettings
from app.snapshot_storage import SnapshotCapacityError, SnapshotStorageError, save_snapshot, storage_status

Usage = namedtuple("Usage", "total used free")


@patch.dict(os.environ, {
    "SNAPSHOT_ANALYSIS_WORKER_ENABLED": "false",
    "SNAPSHOT_STORAGE_RESERVE_BYTES": "100",
    "SNAPSHOT_STORAGE_RESERVE_PERCENT": "5",
    "SNAPSHOT_STORAGE_WARNING_PERCENT": "10",
})
class StorageTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_usage_breakdown_and_thresholds(self) -> None:
        for name, content in (("batches/a/image.jpeg", b"123"), ("manual/image.jpeg", b"12"),
                              ("analysis.sqlite3", b"1234")):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        for free, status in ((201, "healthy"), (200, "warning"), (100, "critical")):
            with self.subTest(free=free), patch("app.snapshot_storage._disk_usage", return_value=Usage(2000, 0, free)):
                result = storage_status(self.root)
                self.assertEqual((result.reserve_bytes, result.warning_bytes, result.status), (100, 200, status))
                self.assertEqual((result.archive_bytes, result.batch_bytes, result.manual_bytes, result.other_bytes,
                                  result.file_count), (9, 3, 2, 4, 3))

    def test_write_refuses_to_cross_reserve_and_preserves_existing_file(self) -> None:
        with patch("app.snapshot_storage._disk_usage", return_value=Usage(2000, 0, 104)):
            path = save_snapshot(self.root, date(2026, 12, 2), "capture", 1, b"old")
            with self.assertRaises(SnapshotCapacityError):
                save_snapshot(self.root, date(2026, 12, 2), "capture", 1, b"new!")
        self.assertEqual(path.read_bytes(), b"old")
        self.assertEqual(list(path.parent.glob("*.tmp")), [])

    def test_capacity_check_failure_does_not_write(self) -> None:
        with patch("app.snapshot_storage._disk_usage", side_effect=OSError("private path")):
            with self.assertRaises(SnapshotStorageError):
                save_snapshot(self.root, date(2026, 12, 2), "capture", 1, b"image")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_status_api_requires_auth_and_reports_errors(self) -> None:
        with TestClient(app) as client:
            self.assertEqual(client.get("/api/storage").status_code, 401)
            self.assertEqual(client.get("/api/storage/capacity").status_code, 401)
            app.dependency_overrides[require_user] = lambda: "operator"
            self.addCleanup(app.dependency_overrides.pop, require_user, None)
            settings = RecorderSettings(_env_file=None, snapshot_dir=self.root)
            with patch("app.storage_api.RecorderSettings", return_value=settings), patch(
                "app.snapshot_storage._disk_usage", return_value=Usage(2000, 0, 200),
            ):
                response = client.get("/api/storage")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(response.json()["status"], "warning")
                capacity = client.get("/api/storage/capacity")
                self.assertEqual(capacity.status_code, 200)
                self.assertEqual(capacity.json()["status"], "warning")
                self.assertNotIn("archive_bytes", capacity.json())
            with patch("app.storage_api.RecorderSettings", return_value=settings), patch(
                "app.snapshot_storage._disk_usage", side_effect=OSError("private path"),
            ):
                response = client.get("/api/storage")
                self.assertEqual(response.status_code, 503)
                self.assertNotIn("private path", response.text)

    def test_archive_cache_refresh_expiry_and_live_capacity(self) -> None:
        image = self.root / "manual" / "image.jpeg"
        image.parent.mkdir()
        image.write_bytes(b"one")
        settings = RecorderSettings(_env_file=None, snapshot_dir=self.root)
        app.dependency_overrides[require_user] = lambda: "operator"
        self.addCleanup(app.dependency_overrides.pop, require_user, None)
        with patch("app.storage_api._archive_cache", None), patch(
            "app.storage_api.RecorderSettings", return_value=settings,
        ), patch("app.storage_api.monotonic", return_value=100) as clock, patch(
            "app.snapshot_storage._disk_usage", return_value=Usage(2000, 0, 500),
        ) as usage, patch("app.storage_api.storage_status", wraps=storage_status) as scan, TestClient(app) as client:
            first = client.get("/api/storage").json()
            self.assertEqual((first["archive_bytes"], first["free_bytes"]), (3, 500))
            image.write_bytes(b"longer")
            usage.return_value = Usage(2000, 0, 100)
            cached = client.get("/api/storage").json()
            self.assertEqual((cached["archive_bytes"], cached["free_bytes"], cached["status"]), (3, 100, "critical"))
            self.assertEqual(scan.call_count, 1)
            refreshed = client.get("/api/storage?refresh=true").json()
            self.assertEqual(refreshed["archive_bytes"], 6)
            self.assertEqual(scan.call_count, 2)
            image.write_bytes(b"latest!")
            clock.return_value = 130
            self.assertEqual(client.get("/api/storage").json()["archive_bytes"], 7)
            self.assertEqual(scan.call_count, 3)

            scan.side_effect = OSError("private path")
            failed = client.get("/api/storage?refresh=true")
            self.assertEqual(failed.status_code, 503)
            self.assertNotIn("private path", failed.text)
            self.assertEqual(client.get("/api/storage").status_code, 503)


if __name__ == "__main__":
    unittest.main()
