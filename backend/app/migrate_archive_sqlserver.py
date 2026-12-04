"""Explicit, read-only import of retired local stores into SQL Server.

Stop every backend using this archive before running this command.
SQLite is used only here to read legacy files, never by the running application.
"""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
from uuid import uuid4

import pyodbc
from pydantic import ValidationError

from app.archive_database import ArchiveDatabase, archive_connection
from app.snapshot_catalog import SnapshotCatalog


TABLES = {
    "analysis.sqlite3": {
        "control": ("snapshot_control", ("id", "owner", "expires", "paused_until", "auto_analyze")),
        "jobs": ("snapshot_jobs", ("id", "source", "input", "status", "attempts", "available",
                                   "message", "result", "created", "generation")),
        "stopped_sources": ("snapshot_stopped_sources", ("source",)),
        "capture_stops": ("snapshot_capture_stops", ("batch_id", "brand")),
        "captures": ("snapshot_captures", ("id", "recorder_key", "channel", "captured", "path", "digest")),
        "comparisons": ("snapshot_comparisons", ("job_id", "captured_at", "evidence")),
        "review_scheduler": ("review_scheduler", ("id", "owner", "expires")),
        "review_schedules": ("review_schedules", ("id", "definition", "enabled", "next_run",
                                               "revision", "created", "managed")),
        "review_seed": ("review_seed", ("id", "seeded_at")),
        "review_occurrences": ("review_occurrences", ("id", "schedule_id", "schedule_name",
                                                    "scheduled_at", "finished_at", "batch_id",
                                                    "status", "message", "owner")),
    },
    "checking-rules.sqlite3": {
        "checking_rules": ("checking_rules", ("id", "definition", "revision", "updated_at")),
    },
    "vision-config.sqlite3": {
        "vision_config": ("vision_config", ("id", "endpoint", "deployment", "api_key",
                                          "revision", "dual_verification", "secondary")),
    },
    "channel-exclusions.sqlite3": {
        "channel_exclusions": ("channel_exclusions", ("recorder_key", "channel", "reason")),
        "channel_observations": ("channel_observations", ("recorder_key", "channel", "status",
                                                        "message", "checked_at", "available_once")),
        "channel_imports": ("channel_imports", ("report_id",)),
    },
}


def _legacy_rows(path: Path, table: str, columns: tuple[str, ...]):
    if not path.is_file():
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as source:
        source.row_factory = sqlite3.Row
        if source.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is None:
            return
        for row in source.execute(f'SELECT * FROM "{table}"'):
            values = dict(row)
            if table == "jobs":
                values.setdefault("generation", uuid4().hex)
                if not values["generation"]:
                    values["generation"] = uuid4().hex
            if table == "review_schedules":
                values.setdefault("managed", 0)
            if table == "vision_config":
                values.setdefault("dual_verification", 0)
                values.setdefault("secondary", None)
            if table in ("control", "review_scheduler"):
                values.update(owner="", expires=0)
            yield tuple(values[column] for column in columns)


def _ensure_empty(db: ArchiveDatabase) -> None:
    seeded = {"snapshot_control", "review_scheduler"}
    for tables in TABLES.values():
        for target, _ in tables.values():
            if target not in seeded and db.execute(f"SELECT TOP (1) 1 FROM dbo.{target}").fetchone():
                raise ValueError(f"Destination dbo.{target} is not empty. Refusing to overwrite existing SQL Server state.")
    for table in ("snapshot_batches", "snapshot_items", "snapshot_catalog_pending"):
        if db.execute(f"SELECT TOP (1) 1 FROM dbo.{table}").fetchone():
            raise ValueError("Destination snapshot catalog is not empty. Run migration before starting the new backend.")
    state = db.execute("SELECT owner, expires, paused_until, auto_analyze FROM dbo.snapshot_control WHERE id=1").fetchone()
    scheduler = db.execute("SELECT owner, expires FROM dbo.review_scheduler WHERE id=1").fetchone()
    if state is None or scheduler is None:
        raise ValueError("Apply archive_schema.sql before migrating.")
    if any((state["owner"], state["expires"], state["paused_until"], state["auto_analyze"],
            scheduler["owner"], scheduler["expires"])):
        raise ValueError("SQL Server automation state is already in use. Refusing to overwrite it.")


def migrate(root: Path) -> int:
    from app.snapshot_batches import BatchReport

    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Source must be the snapshot archive directory.")
    if not any((root / filename).is_file() for filename in TABLES):
        raise ValueError("No legacy database files found. Check the source archive path.")
    imported = 0
    with archive_connection() as db:
        db.lock("cctv_archive_migration")
        for resource in ("cctv_snapshot_queue", "cctv_snapshot_catalog", "cctv_review_schedules",
                         "checking_rules", "vision_config", "channel_exclusions",
                         "channel_observations", "channel_imports"):
            db.lock(resource)
        if db.execute("SELECT 1 FROM dbo.archive_migrations WHERE name='legacy-archive-v1'").fetchone():
            raise ValueError("This SQL Server database has already imported a legacy archive.")
        _ensure_empty(db)
        for filename, tables in TABLES.items():
            for table, (target, columns) in tables.items():
                # Import in bounded groups; all writes still commit as one transaction.
                pending = []
                for values in _legacy_rows(root / filename, table, columns):
                    if target in ("snapshot_control", "review_scheduler"):
                        db.execute(f"UPDATE dbo.{target} SET " + ",".join(f"[{column}]=?" for column in columns[1:])
                                   + " WHERE id=?", (*values[1:], values[0]))
                    else:
                        pending.append(values)
                        if len(pending) == 100:
                            db.executemany(f"INSERT INTO dbo.{target} ({','.join('[' + column + ']' for column in columns)}) "
                                           f"VALUES({','.join('?' for _ in columns)})", pending)
                            pending = []
                    imported += 1
                db.executemany(f"INSERT INTO dbo.{target} ({','.join('[' + column + ']' for column in columns)}) "
                               f"VALUES({','.join('?' for _ in columns)})", pending)
        for path in (root / "batches").glob("*/report.json"):
            report = BatchReport.model_validate_json(path.read_text(encoding="utf-8"))
            if path.parent.name != str(report.id):
                raise ValueError("Snapshot report directory does not match its ID.")
            SnapshotCatalog._store(db, report)
        db.execute("UPDATE dbo.snapshot_catalog_state SET imported=1 WHERE id=1")
        db.execute("INSERT INTO dbo.archive_migrations(name) VALUES('legacy-archive-v1')")
    return imported


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Existing snapshot archive root")
    parser.add_argument("--confirm-stopped", action="store_true", required=True,
                        help="Confirm ALL backends, AI workers and schedulers using this database/archive are stopped")
    arguments = parser.parse_args()
    try:
        count = migrate(arguments.source)
    except (OSError, sqlite3.Error, pyodbc.Error, ValidationError, ValueError) as error:
        # Do not print SQL parameter values, configuration JSON or legacy secrets.
        parser.exit(1, f"Archive migration failed ({type(error).__name__}). No SQL changes committed. "
                    "Check schema, empty destination tables, source files and database access.\n")
    print(f"Imported {count} legacy rows and rebuilt snapshot metadata. Source files are unchanged; retain backups.")


if __name__ == "__main__":
    main()
