"""Coordinated cleanup of recognition data and local batch archives."""
from pathlib import Path
import os
import shutil
import stat
from uuid import UUID

from fastapi import HTTPException

from app.snapshot_analysis import AnalysisQueue
from app.snapshot_catalog import SnapshotCatalog

_STAGED_PREFIX = ".retailvision-cleanup-"
_JOURNAL_PREFIX = "RetailVision batch cleanup:"
_ACTIVE_MESSAGE = "Stop or finish the active capture before deleting all records."


def _is_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _batches_dir(root: Path) -> Path:
    directory = root / "batches"
    if _is_link(directory):
        raise OSError("Batch archive directory must not be a link.")
    return directory


def _batch_path(root: Path, batch_id: UUID, *, staged: bool = False) -> Path:
    directory = _batches_dir(root)
    name = f"{_STAGED_PREFIX}{batch_id}" if staged else str(batch_id)
    path = directory / name
    if _is_link(path) or path.resolve().parent != directory.resolve():
        raise OSError("Batch archive path is not a local directory.")
    if path.exists() and not path.is_dir():
        raise OSError("Batch archive path is not a directory.")
    return path


def _journal_path(root: Path, batch_id: UUID) -> Path:
    directory = _batches_dir(root)
    path = directory / f"{_STAGED_PREFIX}{batch_id}.journal"
    if _is_link(path) or path.resolve().parent != directory.resolve() or (path.exists() and not path.is_file()):
        raise OSError("Batch cleanup journal is not a local file.")
    return path


def _assert_idle(db) -> None:
    if db.execute("SELECT TOP (1) 1 FROM dbo.snapshot_batches WHERE status='running'").fetchone() or \
       db.execute("SELECT TOP (1) 1 FROM dbo.review_occurrences WHERE status='running'").fetchone():
        raise HTTPException(409, _ACTIVE_MESSAGE)


def _recover_staged(root: Path, db) -> set[UUID]:
    directory = _batches_dir(root)
    if not directory.exists():
        return set()
    removed: set[UUID] = set()
    imported = db.execute("SELECT imported FROM dbo.snapshot_catalog_state WHERE id=1").fetchone()[0]
    for path in directory.iterdir():
        if not path.name.startswith(_STAGED_PREFIX) or not path.name.endswith(".journal"):
            continue
        try:
            batch_id = UUID(path.name[len(_STAGED_PREFIX):-len(".journal")])
        except ValueError:
            continue
        if path.name != f"{_STAGED_PREFIX}{batch_id}.journal":
            continue
        journal = _journal_path(root, batch_id)
        if journal.stat().st_size > 100 or journal.read_text("utf-8") != f"{_JOURNAL_PREFIX}{batch_id}":
            raise OSError("Batch cleanup journal is invalid.")
        staged = _batch_path(root, batch_id, staged=True)
        original = _batch_path(root, batch_id)
        exists = db.execute("SELECT 1 FROM dbo.snapshot_batches WHERE id=?", (str(batch_id),)).fetchone()
        pending = db.execute("SELECT 1 FROM dbo.snapshot_catalog_pending WHERE id=?", (str(batch_id),)).fetchone()
        if staged.exists() and (exists or pending or not imported):
            if original.exists():
                raise OSError("Both the batch and its staged archive exist.")
            staged.rename(original)
        elif staged.exists():
            shutil.rmtree(staged)
        elif (exists or pending or not imported) and not original.exists():
            raise OSError("Batch archive and staged archive are both missing.")
        if not exists and not pending and imported:
            removed.add(batch_id)
        journal.unlink()
    return removed


def batch_size(root: Path, batch_id: UUID) -> int:
    directory = _batch_path(root, batch_id)
    if not directory.exists():
        return 0
    total = 0
    def scan_error(error: OSError) -> None:
        raise error
    for current, folders, files in os.walk(directory, followlinks=False, onerror=scan_error):
        for name in folders + files:
            path = Path(current) / name
            if _is_link(path):
                raise OSError("Batch archive contains a link.")
        for name in files:
            total += (Path(current) / name).stat().st_size
    return total


def _delete_sql(db, batch_id: UUID | None) -> int:
    if batch_id is None:
        db.execute("IF OBJECT_ID(N'dbo.recognition_baselines', N'U') IS NOT NULL "
                   "DELETE FROM dbo.recognition_baselines")
        row = db.execute("SET NOCOUNT ON; DECLARE @deleted TABLE (id UNIQUEIDENTIFIER); "
                         "DELETE FROM dbo.recognition_records OUTPUT deleted.id INTO @deleted; "
                         "SELECT COUNT(*) FROM @deleted").fetchone()
        for table in ("email_alert_deliveries", "email_alert_batches",
                      "snapshot_comparisons", "snapshot_jobs", "snapshot_items", "snapshot_batches",
                      "snapshot_catalog_pending", "snapshot_capture_stops"):
            db.execute(f"DELETE FROM dbo.{table}")
        db.execute("DELETE FROM dbo.snapshot_captures WHERE path LIKE 'batches/%'")
        db.execute("DELETE FROM dbo.snapshot_stopped_sources WHERE source LIKE 'batch:%'")
        return int(row[0])

    identifier = str(batch_id)
    source = f"batch:{identifier}"
    path = f"batches/{identifier}/%"
    ids = ("SELECT id FROM dbo.snapshot_items WHERE batch_id=? UNION "
           "SELECT id FROM dbo.snapshot_jobs WHERE source=? UNION "
           "SELECT id FROM dbo.snapshot_captures WHERE path LIKE ?")
    parameters = (identifier, source, path)
    db.execute("IF OBJECT_ID(N'dbo.recognition_baselines', N'U') IS NOT NULL "
               f"DELETE FROM dbo.recognition_baselines WHERE record_id IN (SELECT TRY_CONVERT(UNIQUEIDENTIFIER, id) FROM ({ids}) ids)",
               parameters)
    row = db.execute("SET NOCOUNT ON; DECLARE @deleted TABLE (id UNIQUEIDENTIFIER); "
                     f"DELETE FROM dbo.recognition_records OUTPUT deleted.id INTO @deleted WHERE id IN "
                     f"(SELECT TRY_CONVERT(UNIQUEIDENTIFIER, id) FROM ({ids}) ids); "
                     "SELECT COUNT(*) FROM @deleted", parameters).fetchone()
    db.execute(f"DELETE FROM dbo.snapshot_comparisons WHERE job_id IN ({ids})", parameters)
    db.execute("DELETE FROM dbo.snapshot_captures WHERE id IN "
               "(SELECT id FROM dbo.snapshot_items WHERE batch_id=?) OR path LIKE ?", (identifier, path))
    db.execute("DELETE FROM dbo.snapshot_jobs WHERE source=?", (source,))
    db.execute("DELETE FROM dbo.email_alert_deliveries WHERE batch_id=?", (identifier,))
    db.execute("DELETE FROM dbo.email_alert_batches WHERE batch_id=?", (identifier,))
    db.execute("DELETE FROM dbo.snapshot_items WHERE batch_id=?", (identifier,))
    db.execute("DELETE FROM dbo.snapshot_batches WHERE id=?", (identifier,))
    db.execute("DELETE FROM dbo.snapshot_catalog_pending WHERE id=?", (identifier,))
    db.execute("DELETE FROM dbo.snapshot_capture_stops WHERE batch_id=?", (identifier,))
    db.execute("DELETE FROM dbo.snapshot_stopped_sources WHERE source=?", (source,))
    return int(row[0])


def delete_batches(root: Path, batch_id: UUID | None = None) -> int:
    from app.snapshot_batches import _acquire_lock, _release_lock
    from app.storage_api import invalidate_storage_cache
    from app.storage_history import snapshot_check_finished

    lock = _acquire_lock()
    if lock is None:
        raise HTTPException(409, _ACTIVE_MESSAGE)
    staged: list[tuple[Path, Path, Path]] = []
    committed = False
    try:
        queue = AnalysisQueue(root)
        with queue.connection() as db:
            db.lock("cctv_review_schedules")
            if db.execute(
                "SELECT TOP (1) 1 FROM dbo.review_occurrences WHERE status='running'"
            ).fetchone():
                raise HTTPException(409, _ACTIVE_MESSAGE)
        from app.snapshot_batches import _recover_interrupted

        _recover_interrupted(root)
        with queue.connection() as db:
            db.lock("cctv_snapshot_queue")
            db.lock("cctv_snapshot_catalog")
            _assert_idle(db)
            recovered = _recover_staged(root, db)
        if batch_id is not None and batch_id in recovered:
            invalidate_storage_cache()
            snapshot_check_finished(root)
            return 0
        SnapshotCatalog(root).ensure_imported()
        try:
            with queue.connection() as db:
                db.lock("cctv_review_schedules")
                db.lock("cctv_snapshot_queue")
                db.lock("cctv_snapshot_catalog")
                _assert_idle(db)
                if batch_id is not None:
                    if not db.execute("SELECT 1 FROM dbo.snapshot_batches WHERE id=?", (str(batch_id),)).fetchone():
                        raise HTTPException(404, "Snapshot batch not found.")
                    ids = [batch_id]
                else:
                    ids = [UUID(row[0]) for row in db.execute("SELECT id FROM dbo.snapshot_batches")]
                for identifier in ids:
                    original = _batch_path(root, identifier)
                    target = _batch_path(root, identifier, staged=True)
                    journal = _journal_path(root, identifier)
                    if target.exists() or journal.exists():
                        raise OSError("A staged batch archive already exists.")
                    if original.exists():
                        with journal.open("x", encoding="utf-8") as file:
                            file.write(f"{_JOURNAL_PREFIX}{identifier}")
                        try:
                            original.rename(target)
                        except OSError:
                            journal.unlink()
                            raise
                        staged.append((original, target, journal))
                deleted = _delete_sql(db, batch_id)
            committed = True
        finally:
            if not committed:
                for original, target, journal in reversed(staged):
                    target.rename(original)
                    journal.unlink()
        try:
            for _, target, journal in staged:
                shutil.rmtree(target)
                journal.unlink()
        finally:
            invalidate_storage_cache()
            snapshot_check_finished(root)
        return deleted
    finally:
        _release_lock(lock)
