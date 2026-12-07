import logging
import asyncio
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from time import monotonic
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool
import pyodbc
from pydantic import ValidationError

from app.auth import require_superuser, require_user
from app.recorder import RecorderSettings
from app.snapshot_analysis import QueueError
from app.snapshot_catalog import SnapshotCatalog
from app.snapshot_cleanup import batch_size, delete_batches
from app.snapshot_storage import StorageCapacity, StorageStatus, storage_capacity, storage_status
from app.storage_history import StorageHistory, latest_sample, read_history

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/storage", tags=["storage"], dependencies=[Depends(require_user)])
_archive_cache: tuple[Path, float, StorageStatus] | None = None
_archive_cache_lock = Lock()
_ARCHIVE_CACHE_SECONDS = 30


def invalidate_storage_cache() -> None:
    global _archive_cache
    with _archive_cache_lock:
        _archive_cache = None


def current_storage_status(root: Path, refresh: bool = False) -> StorageStatus:
    global _archive_cache
    root = root.resolve()
    with _archive_cache_lock:
        if refresh or _archive_cache is None or _archive_cache[0] != root or monotonic() >= _archive_cache[1]:
            _archive_cache = None
            archive = storage_status(root)
            _archive_cache = (root, monotonic() + _ARCHIVE_CACHE_SECONDS, archive)
        else:
            archive = _archive_cache[2]
    return archive.model_copy(update=storage_capacity(root).model_dump())


@router.get("/capacity", response_model=StorageCapacity)
def get_storage_capacity(response: Response) -> StorageCapacity:
    response.headers["Cache-Control"] = "no-store"
    try:
        return storage_capacity(RecorderSettings().snapshot_dir)
    except (OSError, ValidationError, ValueError) as error:
        logger.error("Storage capacity unavailable (%s).", type(error).__name__)
        raise HTTPException(503, "Storage status unavailable. Check backend logs and archive access.") from None


@router.get("", response_model=StorageStatus)
def get_storage_status(response: Response, refresh: bool = False) -> StorageStatus:
    response.headers["Cache-Control"] = "no-store"
    try:
        return current_storage_status(RecorderSettings().snapshot_dir, refresh)
    except (OSError, ValidationError, ValueError) as error:
        logger.error("Storage status unavailable (%s).", type(error).__name__)
        raise HTTPException(503, "Storage status unavailable. Check backend logs and archive access.") from None


@router.get("/history", response_model=StorageHistory)
def get_storage_history(response: Response, hours: int = Query(default=24, ge=1, le=720)) -> StorageHistory:
    response.headers["Cache-Control"] = "no-store"
    try:
        root = RecorderSettings().snapshot_dir
        now = datetime.now(timezone.utc)
        return read_history(root, hours, now)
    except (OSError, ValidationError, ValueError, pyodbc.Error) as error:
        logger.error("Storage history unavailable (%s). Check archive access and SQL schema.", type(error).__name__)
        raise HTTPException(503, "Storage history unavailable. Check backend logs and database migration.") from None


@router.get("/batches", dependencies=[Depends(require_superuser)])
def list_cleanup_batches(response: Response, page: int = Query(default=1, ge=1),
                         page_size: int = Query(default=20, ge=1, le=100)) -> dict:
    response.headers["Cache-Control"] = "no-store"
    try:
        root = RecorderSettings().snapshot_dir
        from app.snapshot_batches import _refresh_reports

        _refresh_reports(root)
        result = SnapshotCatalog(root).batches(page, page_size)
        items = [{**item, "size_bytes": batch_size(root, UUID(item["id"]))} for item in result["items"]]
        return {"items": items, "total": result["total"], "page": page, "page_size": page_size}
    except (QueueError, OSError, ValueError, ValidationError, pyodbc.Error) as error:
        logger.error("Cleanup batch listing unavailable (%s).", type(error).__name__)
        raise HTTPException(503, "Storage status unavailable. Check backend logs and archive access.") from None


@router.delete("/batches/{batch_id}", dependencies=[Depends(require_superuser)])
def delete_cleanup_batch(batch_id: UUID) -> dict[str, int]:
    try:
        return {"deleted": delete_batches(RecorderSettings().snapshot_dir, batch_id)}
    except (QueueError, OSError, ValueError, ValidationError, pyodbc.Error) as error:
        logger.error("Batch cleanup failed (%s).", type(error).__name__)
        raise HTTPException(503, "Storage status unavailable. Check backend logs and archive access.") from None


async def storage_events(request: Request, root: Path):
    previous = None
    while not await request.is_disconnected():
        try:
            sample = await run_in_threadpool(latest_sample, root)
        except (OSError, ValidationError, ValueError, pyodbc.Error) as error:
            logger.error("Storage event stream unavailable (%s).", type(error).__name__)
            yield 'event: storage-error\ndata: unavailable\n\n'
            return
        revision = sample.sampled_at.isoformat() if sample is not None else None
        if revision is not None and revision != previous:
            previous = revision
            yield f"event: snapshot-check-finished\ndata: {revision}\n\n"
        else:
            yield ": keep-alive\n\n"
        # Only watch the persisted completion revision; never rescan storage on a timer.
        await asyncio.sleep(2)


@router.get("/events")
def get_storage_events(request: Request) -> StreamingResponse:
    return StreamingResponse(storage_events(request, RecorderSettings().snapshot_dir),
                             media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
