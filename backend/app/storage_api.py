import logging
from pathlib import Path
from threading import Lock
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import ValidationError

from app.auth import require_user
from app.recorder import RecorderSettings
from app.snapshot_storage import StorageCapacity, StorageStatus, storage_capacity, storage_status

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/storage", tags=["storage"], dependencies=[Depends(require_user)])
_archive_cache: tuple[Path, float, StorageStatus] | None = None
_archive_cache_lock = Lock()
_ARCHIVE_CACHE_SECONDS = 30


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
    global _archive_cache
    response.headers["Cache-Control"] = "no-store"
    try:
        root = RecorderSettings().snapshot_dir.resolve()
        with _archive_cache_lock:
            if refresh or _archive_cache is None or _archive_cache[0] != root or monotonic() >= _archive_cache[1]:
                _archive_cache = None
                archive = storage_status(root)
                _archive_cache = (root, monotonic() + _ARCHIVE_CACHE_SECONDS, archive)
            else:
                archive = _archive_cache[2]
        return archive.model_copy(update=storage_capacity(root).model_dump())
    except (OSError, ValidationError, ValueError) as error:
        logger.error("Storage status unavailable (%s).", type(error).__name__)
        raise HTTPException(503, "Storage status unavailable. Check backend logs and archive access.") from None
