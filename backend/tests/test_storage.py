from collections import namedtuple
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import asyncio
import sqlite3
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import pyodbc
from fastapi.testclient import TestClient

from app.auth import SessionUser, require_superuser, require_user
from app.main import app
from app.recorder import RecorderSettings
from app.snapshot_storage import SnapshotCapacityError, SnapshotStorageError, save_snapshot, storage_status
from app.storage_history import StorageHistory, StorageSample, _root_key, latest_sample, read_history, record_sample, snapshot_check_finished
from app.storage_api import storage_events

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

    def test_snapshot_inventory_excludes_thumbnails_and_other_files(self) -> None:
        for name in ("batches/a/channel-001.jpeg", "manual/a/channel-002.jpeg",
                     "2026-12-07/a/channel-003.jpeg", "manual/a/channel-002.thumb.webp",
                     "manual/a/channel-002.thumb.jpg", "report.json", "other.jpg"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"test")
        self.assertEqual(storage_status(self.root).snapshot_count, 3)
        (self.root / "manual/a/channel-002.jpeg").unlink()
        self.assertEqual(storage_status(self.root).snapshot_count, 2)

    def test_capacity_check_failure_does_not_write(self) -> None:
        with patch("app.snapshot_storage._disk_usage", side_effect=OSError("private path")):
            with self.assertRaises(SnapshotStorageError):
                save_snapshot(self.root, date(2026, 12, 2), "capture", 1, b"image")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_status_api_requires_auth_and_reports_errors(self) -> None:
        with TestClient(app) as client:
            self.assertEqual(client.get("/api/storage").status_code, 401)
            self.assertEqual(client.get("/api/storage/capacity").status_code, 401)
            self.assertEqual(client.get("/api/storage/history").status_code, 401)
            self.assertEqual(client.get("/api/storage/events").status_code, 401)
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

    def test_batch_cleanup_endpoints_require_superuser(self) -> None:
        from uuid import uuid4

        app.dependency_overrides[require_user] = lambda: "operator"
        self.addCleanup(app.dependency_overrides.pop, require_user, None)
        batch_id = uuid4()
        with patch("app.auth.user_profile", return_value=SessionUser(username="operator", is_superuser=False)), \
             patch("app.storage_api.delete_batches") as delete, TestClient(app) as client:
            self.assertEqual(client.get("/api/storage/batches").status_code, 403)
            self.assertEqual(client.delete(f"/api/storage/batches/{batch_id}").status_code, 403)
            delete.assert_not_called()
        app.dependency_overrides[require_superuser] = lambda: SessionUser(username="admin", is_superuser=True)
        self.addCleanup(app.dependency_overrides.pop, require_superuser, None)
        settings = RecorderSettings(_env_file=None, snapshot_dir=self.root)
        with patch("app.storage_api.RecorderSettings", return_value=settings), \
             patch("app.storage_api.delete_batches", return_value=2) as delete, TestClient(app) as client:
            response = client.delete(f"/api/storage/batches/{batch_id}")
            self.assertEqual((response.status_code, response.json()), (200, {"deleted": 2}))
            delete.assert_called_once_with(self.root, batch_id)
            self.assertEqual(client.delete("/api/storage/batches/not-a-uuid").status_code, 422)

    def test_cleanup_invalidation_forces_a_fresh_archive_scan(self) -> None:
        from app.storage_api import current_storage_status, invalidate_storage_cache

        image = self.root / "manual" / "image.jpeg"
        image.parent.mkdir()
        image.write_bytes(b"old")
        with patch("app.storage_api._archive_cache", None), patch(
            "app.snapshot_storage._disk_usage", return_value=Usage(2000, 0, 500),
        ):
            self.assertEqual(current_storage_status(self.root).archive_bytes, 3)
            image.write_bytes(b"longer")
            invalidate_storage_cache()
            self.assertEqual(current_storage_status(self.root).archive_bytes, 6)

    def test_cleanup_recovery_ignores_unjournaled_directories(self) -> None:
        from uuid import uuid4
        from app.snapshot_cleanup import _recover_staged

        staged = self.root / "batches" / f".retailvision-cleanup-{uuid4()}"
        staged.mkdir(parents=True)
        (staged / "unrelated.txt").write_text("keep", encoding="utf-8")
        db = MagicMock()
        db.execute.return_value.fetchone.return_value = (1,)
        _recover_staged(self.root, db)
        self.assertTrue((staged / "unrelated.txt").is_file())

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

    def test_history_api_is_read_only_and_surfaces_database_failure(self) -> None:
        app.dependency_overrides[require_user] = lambda: "operator"
        self.addCleanup(app.dependency_overrides.pop, require_user, None)
        settings = RecorderSettings(_env_file=None, snapshot_dir=self.root)
        sample = StorageSample(**storage_status(self.root).model_dump(), sampled_at=datetime.now(timezone.utc))
        with patch("app.storage_api.RecorderSettings", return_value=settings), patch(
            "app.storage_api.current_storage_status", side_effect=AssertionError("History must not scan"),
        ), patch("app.storage_api.read_history", return_value=StorageHistory(samples=[sample])) as read, TestClient(app) as client:
            response = client.get("/api/storage/history?hours=168")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(response.json()["samples"][0]["snapshot_count"], 0)
            self.assertEqual(read.call_args.args[:2], (self.root, 168))
            self.assertEqual(client.get("/api/storage/history?hours=721").status_code, 422)
            self.assertEqual(client.get("/api/storage/history?hours=0").status_code, 422)
            read.side_effect = pyodbc.OperationalError("private database")
            failed = client.get("/api/storage/history")
            self.assertEqual(failed.status_code, 503)
            self.assertNotIn("private database", failed.text)

    def test_completion_records_fresh_status_and_logs_failure_without_retrying_the_check(self) -> None:
        with patch("app.storage_history.record_sample") as record:
            snapshot_check_finished(self.root)
            self.assertEqual(record.call_args.args[0], self.root)
            self.assertEqual(record.call_args.args[1], storage_status(self.root))
            record.side_effect = pyodbc.OperationalError("private database")
            with self.assertLogs("app.storage_history", level="ERROR") as logs:
                snapshot_check_finished(self.root)
            self.assertNotIn("private database", "".join(logs.output))

    def test_events_notify_only_new_completions_and_stop_when_disconnected(self) -> None:
        sample = StorageSample(**storage_status(self.root).model_dump(), sampled_at=datetime.now(timezone.utc))
        newer = sample.model_copy(update={"sampled_at": sample.sampled_at + timedelta(seconds=10)})
        request = MagicMock()
        request.is_disconnected = AsyncMock(side_effect=[False, False, False, False, True])

        async def collect():
            return [event async for event in storage_events(request, self.root)]

        with patch("app.storage_api.latest_sample", side_effect=[None, sample, sample, newer]), patch(
            "app.storage_api.asyncio.sleep", new_callable=AsyncMock,
        ), patch("app.storage_api.current_storage_status", side_effect=AssertionError("Events must not scan")):
            events = asyncio.run(collect())
        self.assertEqual(sum("snapshot-check-finished" in event for event in events), 2)
        self.assertEqual(sum("keep-alive" in event for event in events), 2)

    def test_events_surface_database_errors_without_leaking_details(self) -> None:
        request = MagicMock()
        request.is_disconnected = AsyncMock(return_value=False)

        async def collect():
            return [event async for event in storage_events(request, self.root)]

        with patch("app.storage_api.latest_sample", side_effect=pyodbc.OperationalError("private database")), self.assertLogs(
            "app.storage_api", level="ERROR",
        ):
            events = asyncio.run(collect())
        self.assertEqual(events, ['event: storage-error\ndata: unavailable\n\n'])

    def test_capture_batch_records_storage_when_finished_or_interrupted(self) -> None:
        from app import snapshot_batches as batches
        from uuid import uuid4
        for interrupted in (False, True):
            with self.subTest(interrupted=interrupted):
                report = batches.BatchReport(id=uuid4(), started_at=datetime.now(timezone.utc), items=[])
                with patch("app.snapshot_batches.ChannelExclusions",
                           side_effect=OSError("unavailable") if interrupted else None), patch(
                    "app.snapshot_batches.AnalysisQueue",
                ), patch("app.snapshot_batches._write_report"), patch(
                    "app.snapshot_batches._release_lock",
                ), patch("app.snapshot_batches.snapshot_check_finished") as completed:
                    batches._capture_batch(self.root, report, {}, MagicMock())
                self.assertEqual(report.status, "interrupted" if interrupted else "completed")
                completed.assert_called_once_with(self.root)


class StorageHistoryTest(unittest.TestCase):
    """Execute the history SQL contract against an isolated test-only SQLite file."""
    def setUp(self) -> None:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "archive"
        self.database = Path(folder.name) / "history.sqlite3"
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("CREATE TABLE storage_history(root_key TEXT, sample_minute INTEGER, payload TEXT, "
                       "PRIMARY KEY(root_key, sample_minute))")
        self.locks = []

        @contextmanager
        def connection():
            with closing(sqlite3.connect(self.database)) as connection, connection:
                connection.row_factory = sqlite3.Row
                owner = self

                class Database:
                    def lock(self, key):
                        owner.locks.append(key)

                    def execute(self, sql, parameters=()):
                        sql = sql.replace("dbo.", "")
                        if sql.startswith("SELECT TOP (1)"):
                            sql = sql.replace("SELECT TOP (1)", "SELECT") + " LIMIT 1"
                        return connection.execute(sql, parameters)

                yield Database()

        patched = patch("app.storage_history.archive_connection", connection)
        patched.start()
        self.addCleanup(patched.stop)
        self.now = datetime(2026, 12, 7, 4, 10, tzinfo=timezone.utc)
        self.status = storage_status(self.root)

    def test_persistent_history_replaces_current_minute_and_expires_old_samples(self) -> None:
        record_sample(self.root, self.status, self.now - timedelta(days=31))
        record_sample(self.root / "old-archive", self.status, self.now - timedelta(days=31))
        record_sample(self.root, self.status, self.now)
        updated = self.status.model_copy(update={"free_bytes": 123, "snapshot_count": 5})
        record_sample(self.root, updated, self.now + timedelta(seconds=30))
        history = read_history(self.root, 720, self.now + timedelta(seconds=30))
        self.assertEqual(len(history.samples), 1)
        self.assertEqual((history.samples[0].free_bytes, history.samples[0].snapshot_count), (123, 5))
        self.assertEqual(history.samples[0].sampled_at, self.now + timedelta(seconds=30))
        self.assertEqual(latest_sample(self.root), history.samples[0])
        self.assertIsNone(latest_sample(self.root / "missing"))
        self.assertEqual(len(set(self.locks)), 2)
        self.assertEqual(read_history(self.root / "different", 720, self.now).samples, [])
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM storage_history").fetchone()[0], 1)

    def test_bounded_history_returns_real_latest_bucket_samples_in_time_order(self) -> None:
        rows = []
        for minute in range(1441):
            sampled_at = self.now - timedelta(minutes=1440 - minute)
            sample = StorageSample(**self.status.model_copy(update={"snapshot_count": minute}).model_dump(),
                                   sampled_at=sampled_at)
            rows.append((_root_key(self.root), int(sampled_at.timestamp()), sample.model_dump_json()))
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executemany("INSERT INTO storage_history VALUES (?, ?, ?)", rows)
        history = read_history(self.root, 24, self.now)
        self.assertLessEqual(len(history.samples), 241)
        self.assertEqual(history.samples[-1].snapshot_count, 1440)
        self.assertEqual(history.samples[-1].sampled_at, self.now)
        self.assertTrue(all(a.sampled_at < b.sampled_at for a, b in zip(history.samples, history.samples[1:])))
        self.assertEqual(len(read_history(self.root, 1, self.now).samples), 61)


if __name__ == "__main__":
    unittest.main()
