from contextlib import contextmanager, closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pyodbc
from fastapi import HTTPException

from app.archive_database import (
    ArchiveDatabase, ArchiveMigrationRequired, ArchiveResult, ArchiveRow,
    archive_connection, require_archive_migration,
)
from app.migrate_archive_sqlserver import TABLES, _ensure_empty, _legacy_rows, migrate
from app.snapshot_analysis import AnalysisQueue, JobCancelled, QueueError
from app.snapshot_catalog import SnapshotCatalog
from app.snapshot_batches import BatchReport
from app.inspection_reports import Item


def result(*rows, **row):
    if row:
        rows = (*rows, row)
    return ArchiveResult([ArchiveRow(tuple(row), tuple(row.values())) for row in rows], len(rows))


class SqlArchiveDatabaseTest(unittest.TestCase):
    def test_execution_drains_result_sets_and_closes_cursor_without_mars(self):
        cursor = MagicMock()
        connection = MagicMock()
        connection.cursor.return_value = cursor
        cursor.description = None
        cursor.rowcount = 0
        states = iter(((None, 1, []), ([("id",)], -1, [("value",)]), None))

        def advance():
            state = next(states)
            if state is None:
                return False
            cursor.description, cursor.rowcount, values = state
            cursor.fetchall.return_value = values
            return True

        cursor.nextset.side_effect = advance
        selected = ArchiveDatabase(connection).execute("test batch", ("parameter",))
        self.assertEqual(selected.rowcount, 1)
        row = selected.fetchone()
        self.assertEqual((row[0], row["id"], dict(row)), ("value", "value", {"id": "value"}))
        self.assertNotIn("missing", row)
        self.assertIsNone(selected.fetchone())
        cursor.close.assert_called_once()

    def test_transaction_commits_or_rolls_back_and_closes_connection(self):
        for fail in (False, True):
            with self.subTest(fail=fail), patch("app.archive_database.connect") as connect, patch(
                "app.archive_database.DatabaseSettings",
            ):
                connect.return_value.cursor.return_value.nextset.return_value = False
                if fail:
                    with self.assertRaises(ValueError), archive_connection():
                        raise ValueError("Rejected")
                    connect.return_value.rollback.assert_called_once()
                    connect.return_value.commit.assert_not_called()
                else:
                    with archive_connection():
                        pass
                    connect.return_value.commit.assert_called_once()
                    connect.return_value.rollback.assert_not_called()
                self.assertFalse(connect.return_value.autocommit)
                connect.return_value.close.assert_called_once()

    def test_failed_transaction_lock_is_not_treated_as_success(self):
        db = ArchiveDatabase(MagicMock())
        with patch.object(db, "execute", return_value=result(code=-1)):
            with self.assertRaises(pyodbc.OperationalError):
                db.lock("queue")

    def test_nonblocking_lock_only_treats_contention_as_unavailable(self):
        db = ArchiveDatabase(MagicMock())
        for code in (0, 1, -1, -2, -3, -999, None):
            with self.subTest(code=code), patch.object(
                db, "execute", return_value=result() if code is None else result(code=code),
            ):
                if code is None or code < -1:
                    with self.assertRaises(pyodbc.OperationalError):
                        db.try_lock("catalog")
                else:
                    self.assertEqual(db.try_lock("catalog"), code >= 0)

    def test_existing_local_files_require_explicit_migration_without_reading_them(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "analysis.sqlite3").write_bytes(b"not opened by runtime")
            db = MagicMock()
            db.execute.return_value = result()

            @contextmanager
            def connection():
                yield db

            with patch("app.archive_database.archive_connection", connection), patch(
                "app.migrate_archive_sqlserver.sqlite3.connect", side_effect=AssertionError("Runtime must not open SQLite"),
            ):
                with self.assertRaises(ArchiveMigrationRequired):
                    require_archive_migration(root)
                db.execute.return_value = result(imported=1)
                require_archive_migration(root)


class SqlQueueCatalogTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = MagicMock()

        @contextmanager
        def connection(_queue):
            yield self.db

        mocked = patch.object(AnalysisQueue, "connection", connection)
        mocked.start()
        self.addCleanup(mocked.stop)
        self.queue = AnalysisQueue(self.root)

    def test_rejected_review_recovery_is_transactional_and_runs_once(self):
        self.db.execute.side_effect = [result(), result(), result()]
        self.queue.recover_rejected_reviews()
        self.db.lock.assert_called_once_with("cctv_snapshot_queue")
        select, update, marker = self.db.execute.call_args_list
        self.assertIn("retry-rejected-reviews-v1", select.args[0])
        self.assertIn("snapshot_stopped_sources", update.args[0])
        self.assertIn("j.status='failed'", update.args[0])
        self.assertIn("Vision analysis service rejected the request.", update.args[1])
        self.assertIn("INSERT INTO dbo.archive_migrations", marker.args[0])
        self.db.reset_mock()
        self.db.execute.side_effect = [result(done=1)]
        self.queue.recover_rejected_reviews()
        self.assertEqual(self.db.execute.call_count, 1)

    def test_enqueue_serializes_digest_and_prevents_duplicate_jobs_under_sql_lock(self):
        image = self.root / "image.jpeg"
        image.write_bytes(b"synthetic-image")
        identifier = uuid4()
        self.db.execute.side_effect = [result(), result(), result()]
        self.queue.enqueue("batch:test", identifier, image, "001", "Hong Kong", 1,
                           datetime.now(timezone.utc))
        self.db.lock.assert_called_once_with("cctv_snapshot_queue")
        sql, parameters = self.db.execute.call_args.args
        self.assertIn("INSERT INTO dbo.snapshot_jobs", sql)
        entry = json.loads(parameters[2])
        self.assertEqual(entry["digest"], hashlib.sha256(b"synthetic-image").hexdigest())
        self.assertEqual(parameters[3], "queued")
        self.assertEqual(len(parameters[-1]), 32)
        self.db.reset_mock()
        self.db.execute.side_effect = [result(), result(source="batch:test", input=parameters[2])]
        self.queue.enqueue("batch:test", identifier, image, "001", "Hong Kong", 1,
                           datetime.now(timezone.utc))
        self.assertEqual(self.db.execute.call_count, 2)

    def test_claim_checks_lease_and_selects_one_job_under_shared_transaction_lock(self):
        row = dict(id=str(uuid4()), generation="generation", status="queued")
        self.db.execute.side_effect = [
            result(owner="worker", expires=200, paused_until=0), result(**row), result(),
        ]
        with patch("app.snapshot_analysis.time.time", return_value=100):
            claimed = self.queue.claim("worker")
        self.assertEqual(claimed["id"], row["id"])
        self.db.lock.assert_called_once_with("cctv_snapshot_queue")
        self.assertIn("SELECT TOP (1)", self.db.execute.call_args_list[1].args[0])
        self.assertIn("status='analyzing'", self.db.execute.call_args.args[0])

    def test_cancelled_generation_never_selects_comparison_or_saves_result(self):
        self.db.execute.return_value = result()
        entry = MagicMock()
        entry.id = uuid4()
        with self.assertRaises(JobCancelled):
            self.queue.select_comparison(entry, "deleted-generation")
        self.db.reset_mock()
        with patch("app.snapshot_analysis.repository.save_record") as save:
            self.queue.finish({"id": "deleted", "generation": "old"}, MagicMock(), b"image")
        save.assert_not_called()
        self.assertEqual(self.db.execute.call_count, 1)

    def test_finishing_committed_ai_check_updates_storage_but_cancelled_jobs_do_not(self):
        with patch("app.snapshot_analysis.snapshot_check_finished") as completed:
            self.db.execute.side_effect = [result(found=1), result()]
            self.queue.finish({"id": "job", "generation": "current"}, MagicMock())
            completed.assert_called_once_with(self.root)
            self.db.execute.side_effect = [result()]
            self.queue.finish({"id": "cancelled", "generation": "old"}, MagicMock())
            self.assertEqual(completed.call_count, 1)

    def test_rate_limit_pause_and_retry_are_explicit_sql_server_expressions(self):
        updated = MagicMock(rowcount=1)
        self.db.execute.return_value = updated
        with patch("app.snapshot_analysis.time.time", return_value=100):
            self.queue.fail({"id": "job", "generation": "generation", "attempts": 0},
                            "Retry", delay=60, rate_limited=True)
        sql, parameters = self.db.execute.call_args_list[0].args
        self.assertIn("UPDATE j", sql)
        self.assertIn("?=1", sql)
        self.assertIn("dbo.snapshot_stopped_sources", sql)
        self.assertEqual(parameters[3], 160)
        self.assertEqual(self.db.execute.call_args.args[1], (160, 160))

    def test_retry_limit_allows_five_retries_then_fails_and_keeps_rate_limit_pause(self):
        self.db.execute.return_value = MagicMock(rowcount=1)
        with patch("app.snapshot_analysis.time.time", return_value=100):
            for attempts in range(7):
                with self.subTest(attempts=attempts):
                    self.db.reset_mock()
                    self.queue.fail({"id": "job", "generation": "generation", "attempts": attempts},
                                    "Provider rejected request.", delay=60, rate_limited=True)
                    parameters = self.db.execute.call_args_list[0].args[1]
                    self.assertEqual(parameters[:2], (attempts < 5, attempts < 5))
                    self.assertEqual(parameters[3], 160 if attempts < 5 else 0)
                    if attempts < 5:
                        self.assertEqual(parameters[2], "Provider rejected request.")
                    else:
                        self.assertIn("retry manually", parameters[2])
                    self.assertEqual(self.db.execute.call_args.args[1], (160, 160))

    def test_gallery_uses_server_offset_and_returns_only_current_page_jobs(self):
        catalog = SnapshotCatalog(self.root)
        identifier = uuid4()
        item = dict(id=str(uuid4()), recorder_index=1, shop_code="001", channel=25,
                    camera_name="Entrance", region="Hong Kong", status="completed",
                    coverage_method="snapshot", message="", captured_at=None,
                    has_evidence=True, has_record=False)
        self.db.execute.side_effect = [result(total=25), result(item=json.dumps(item), id=item["id"]), result()]
        with patch.object(catalog, "batch", return_value={"saved": 25, "total": 26, "shops": 1}):
            page = catalog.gallery(identifier, 2, 24, status="not_analyzed")
        self.assertEqual((page["total"], len(page["items"]), page["unsaved"]), (25, 1, 1))
        sql, parameters = self.db.execute.call_args_list[1].args
        self.assertIn("OFFSET ? ROWS FETCH NEXT ? ROWS ONLY", sql)
        self.assertIn("j.id IS NULL", sql)
        self.assertEqual(parameters[-2:], (24, 24))
        self.assertEqual(self.db.execute.call_args.args[1], (f"batch:{identifier}", item["id"]))

    def test_gallery_returns_failure_and_retry_details(self):
        catalog = SnapshotCatalog(self.root)
        identifier = uuid4()
        item = dict(id=str(uuid4()), recorder_index=1, shop_code="001", channel=1,
                    camera_name="Entrance", region="Hong Kong", status="completed",
                    coverage_method="snapshot", message="", captured_at=None,
                    has_evidence=True, has_record=False)
        self.db.execute.side_effect = [
            result(total=1), result(item=json.dumps(item), id=item["id"]),
            result(id=item["id"], status="failed", result=None, message="Model unavailable", available=100.0),
        ]
        with patch.object(catalog, "batch", return_value={"saved": 1, "total": 1, "shops": 1}):
            page = catalog.gallery(identifier, 1, 24)
        self.assertEqual(page["jobs"][0]["message"], "Model unavailable")
        self.assertEqual(page["jobs"][0]["retry_at"], datetime.fromtimestamp(100, timezone.utc))

    def test_catalog_evidence_supports_windows_paths_without_escaping_archive(self):
        catalog = SnapshotCatalog(self.root)
        path = self.root / "batches" / "sample" / "channel-001.jpeg"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"synthetic-image")
        with patch.object(catalog, "ensure_imported"):
            self.db.execute.return_value = result(path=r"batches\sample\channel-001.jpeg")
            self.assertEqual(catalog.evidence(uuid4(), uuid4()), path.resolve())
            self.db.execute.return_value = result(path=r"..\outside.jpeg")
            with self.assertRaises(HTTPException) as error:
                catalog.evidence(uuid4(), uuid4())
            self.assertEqual(error.exception.status_code, 404)

    def test_unimported_channel_reports_use_index_and_exclude_running_batches(self):
        catalog = SnapshotCatalog(self.root)
        identifier = uuid4()
        self.db.execute.return_value = result(id=str(identifier))
        with patch.object(catalog, "ensure_imported"):
            self.assertEqual(catalog.unimported_channel_report_ids(), [identifier])
        sql = self.db.execute.call_args.args[0]
        self.assertIn("b.status<>'running'", sql)
        self.assertIn("NOT EXISTS", sql)
        self.assertIn("dbo.channel_imports", sql)

    def test_large_catalog_report_uses_bounded_sql_batches_without_losing_items(self):
        items = [Item(
            id=uuid4(), recorder_index=1, shop_code="001", region="Hong Kong",
            channel=index % 256 + 1, camera_name=f"Camera {index}",
            status="failed", coverage_method="channel_audit", message="Recorder request timed out.",
            captured_at=None, has_evidence=False, has_record=False,
        ) for index in range(1201)]
        report = BatchReport(id=uuid4(), started_at=datetime.now(timezone.utc), items=items)
        SnapshotCatalog._store(self.db, report)
        chunks = [json.loads(entry.args[1][0]) for entry in self.db.execute.call_args_list
                  if entry.args[0].startswith("MERGE")]
        self.assertGreater(len(chunks), 1)
        self.assertLessEqual(max(map(len, chunks)), 500)
        stored = [item for chunk in chunks for item in chunk]
        self.assertEqual([item["id"] for item in stored], [str(item.id) for item in items])
        self.assertEqual([json.loads(item["item"])["camera_name"] for item in stored],
                         [item.camera_name for item in items])

    def test_only_opted_in_batches_create_recoverable_email_alerts(self):
        report = BatchReport(id=uuid4(), started_at=datetime.now(timezone.utc), items=[])
        SnapshotCatalog._store(self.db, report)
        self.assertFalse(any("INSERT INTO dbo.email_alert_batches" in call.args[0]
                             for call in self.db.execute.call_args_list))
        self.db.execute.reset_mock()
        report.email_alert = True
        SnapshotCatalog._store(self.db, report)
        insert = next(call for call in self.db.execute.call_args_list
                      if "INSERT INTO dbo.email_alert_batches" in call.args[0])
        self.assertEqual(insert.args[1], (str(report.id), str(report.id)))

    def test_catalog_progress_only_sends_changed_and_new_items(self):
        unchanged = Item(
            id=uuid4(), recorder_index=1, shop_code="001", region="Hong Kong",
            channel=1, camera_name="\u5165\u53e3", status="pending", coverage_method="channel_audit",
            message="", captured_at=None, has_evidence=False, has_record=False,
        )
        changed = unchanged.model_copy(update={"id": uuid4(), "channel": 2})
        added = unchanged.model_copy(update={"id": uuid4(), "channel": 3})
        prior = [unchanged, changed]
        changed = changed.model_copy(update={"status": "failed", "message": "Recorder request timed out."})
        report = BatchReport(
            id=uuid4(), started_at=datetime.now(timezone.utc), items=[unchanged, changed, added],
        )
        self.db.execute.side_effect = [
            result(*[dict(id=str(item.id), digest=hashlib.sha256(
                item.model_dump_json().encode("utf-16le"),
            ).digest()) for item in prior]),
            result(), result(),
        ]
        SnapshotCatalog._store(self.db, report)
        writes = [entry for entry in self.db.execute.call_args_list if entry.args[0].startswith("MERGE")]
        self.assertEqual(len(writes), 1)
        entries = json.loads(writes[0].args[1][0])
        self.assertEqual([entry["id"] for entry in entries], [str(changed.id), str(added.id)])
        self.assertEqual(json.loads(entries[0]["item"])["message"], changed.message)
        self.assertTrue(self.db.execute.call_args.args[0].startswith("UPDATE dbo.snapshot_batches"))

    def test_catalog_reader_uses_committed_index_while_another_writer_repairs(self):
        catalog = SnapshotCatalog(self.root)
        self.db.execute.side_effect = [result(imported=True), result(id=str(uuid4()))]
        self.db.try_lock.return_value = False
        with patch.object(catalog, "_store") as store:
            catalog.ensure_imported()
        self.db.try_lock.assert_called_once_with("cctv_snapshot_catalog")
        self.db.lock.assert_not_called()
        store.assert_not_called()
        self.assertEqual(self.db.execute.call_count, 2)

    def test_initial_catalog_import_still_waits_for_exclusive_lock(self):
        catalog = SnapshotCatalog(self.root)
        self.db.execute.side_effect = [result(imported=False), result(), result(imported=True), result()]
        catalog.ensure_imported()
        self.db.lock.assert_called_once_with("cctv_snapshot_catalog")
        self.db.try_lock.assert_not_called()

    def test_pending_catalog_repair_retains_writer_journal(self):
        catalog = SnapshotCatalog(self.root)
        identifier = uuid4()
        report = BatchReport(id=identifier, started_at=datetime.now(timezone.utc), items=[])
        directory = self.root / "batches" / str(identifier)
        directory.mkdir(parents=True)
        (directory / "report.json").write_text(report.model_dump_json(), encoding="utf-8")
        self.db.execute.side_effect = [
            result(imported=True), result(id=str(identifier)), result(imported=True),
            result(id=str(identifier)),
        ]
        self.db.try_lock.return_value = True
        with patch.object(catalog, "_store") as store:
            catalog.ensure_imported()
        store.assert_called_once_with(self.db, report)
        self.assertFalse(any("DELETE" in entry.args[0] for entry in self.db.execute.call_args_list))

    def test_unavailable_sql_server_raises_storage_error_without_local_fallback(self):
        # Exercise the actual connection context, not the test database stub.
        original = self._original_connection
        with patch("app.snapshot_analysis.archive_connection", side_effect=pyodbc.Error("Unavailable")):
            with self.assertRaises(QueueError), original(self.queue):
                pass
        self.assertEqual(list(self.root.iterdir()), [])

    _original_connection = staticmethod(AnalysisQueue.connection)


class LegacyArchiveImportTest(unittest.TestCase):
    def test_wrong_source_directory_is_rejected_before_connecting(self):
        with TemporaryDirectory() as folder, patch(
            "app.migrate_archive_sqlserver.archive_connection",
        ) as connection:
            with self.assertRaisesRegex(ValueError, "No legacy database"):
                migrate(Path(folder))
            connection.assert_not_called()

    def test_legacy_reader_is_read_only_and_supplies_new_columns(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "vision-config.sqlite3"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE vision_config(id INTEGER,endpoint TEXT,deployment TEXT,api_key TEXT,revision INTEGER)")
                db.execute("INSERT INTO vision_config VALUES(1,'https://example.test','model','test-only',4)")
            before = path.read_bytes()
            columns = TABLES[path.name]["vision_config"][1]
            rows = list(_legacy_rows(path, "vision_config", columns))
            self.assertEqual((rows[0][-2], rows[0][-1]), (0, None))
            self.assertEqual(path.read_bytes(), before)

    def test_import_commits_metadata_and_marker_together_and_refuses_rerun(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            with closing(sqlite3.connect(root / "vision-config.sqlite3")):
                pass
            db = MagicMock()
            db.execute.return_value = result()

            @contextmanager
            def connection():
                yield db

            with patch("app.migrate_archive_sqlserver.archive_connection", connection), patch(
                "app.migrate_archive_sqlserver._ensure_empty",
            ):
                self.assertEqual(migrate(root), 0)
                self.assertIn("INSERT INTO dbo.archive_migrations", db.execute.call_args.args[0])
                self.assertIn("cctv_snapshot_queue", [call.args[0] for call in db.lock.call_args_list])
                db.execute.return_value = result(imported=1)
                with self.assertRaises(ValueError):
                    migrate(root)

    def test_nonempty_destination_is_never_overwritten(self):
        db = MagicMock()
        db.execute.return_value = result(existing=1)
        with self.assertRaises(ValueError):
            _ensure_empty(db)
        self.assertTrue(all(call.args[0].startswith("SELECT") for call in db.execute.call_args_list))


if __name__ == "__main__":
    unittest.main()
