import logging

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import ValidationError

from app.auth import require_user
from app.recorder import RecorderSettings
from app.snapshot_storage import StorageCapacity, StorageStatus, storage_capacity, storage_status

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/storage", tags=["storage"], dependencies=[Depends(require_user)])


@router.get("/capacity", response_model=StorageCapacity)
def get_storage_capacity(response: Response) -> StorageCapacity:
    response.headers["Cache-Control"] = "no-store"
    try:
        return storage_capacity(RecorderSettings().snapshot_dir)
    except (OSError, ValidationError, ValueError) as error:
        logger.error("Storage capacity unavailable (%s).", type(error).__name__)
        raise HTTPException(503, "Storage status unavailable. Check backend logs and archive access.") from None


@router.get("", response_model=StorageStatus)
def get_storage_status(response: Response) -> StorageStatus:
    response.headers["Cache-Control"] = "no-store"
    try:
        return storage_status(RecorderSettings().snapshot_dir)
    except (OSError, ValidationError, ValueError) as error:
        logger.error("Storage status unavailable (%s).", type(error).__name__)
        raise HTTPException(503, "Storage status unavailable. Check backend logs and archive access.") from None
