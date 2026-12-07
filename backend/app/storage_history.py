"""Persistent storage observations recorded when snapshot checks finish."""
from datetime import datetime, timezone
import hashlib
import logging
import math
from pathlib import Path

from pydantic import BaseModel
from pydantic import ValidationError
import pyodbc

from app.archive_database import archive_connection
from app.snapshot_storage import StorageStatus, storage_status

RETENTION_HOURS = 30 * 24
logger = logging.getLogger(__name__)


class StorageSample(StorageStatus):
    sampled_at: datetime


class StorageHistory(BaseModel):
    samples: list[StorageSample]


def snapshot_check_finished(root: Path) -> None:
    try:
        record_sample(root, storage_status(root), datetime.now(timezone.utc))
    except (OSError, ValidationError, ValueError, pyodbc.Error) as error:
        # Monitoring failure must not retry an already completed camera/AI operation.
        logger.error("Completed snapshot check could not record storage history (%s). "
                     "Check archive access and SQL schema.", type(error).__name__)


def latest_sample(root: Path) -> StorageSample | None:
    with archive_connection() as db:
        row = db.execute("SELECT TOP (1) payload FROM dbo.storage_history WHERE root_key=? "
                         "ORDER BY sample_minute DESC", (_root_key(root),)).fetchone()
        return StorageSample.model_validate_json(row["payload"]) if row is not None else None


def _root_key(root: Path) -> str:
    return hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()


def record_sample(root: Path, status: StorageStatus, now: datetime) -> None:
    minute = int(now.timestamp()) // 60 * 60
    key = _root_key(root)
    sample = StorageSample(**status.model_dump(), sampled_at=now)
    with archive_connection() as db:
        db.lock(f"cctv_storage_history:{key}")
        db.execute(
            "DELETE FROM dbo.storage_history WHERE sample_minute < ? OR "
            "(root_key=? AND sample_minute = ?)",
            (minute - RETENTION_HOURS * 3600, key, minute),
        )
        db.execute(
            "INSERT INTO dbo.storage_history(root_key, sample_minute, payload) VALUES (?, ?, ?)",
            (key, minute, sample.model_dump_json()),
        )


def read_history(root: Path, hours: int, now: datetime) -> StorageHistory:
    # Keep the last real sample per bucket, rather than inventing averaged status.
    bucket_seconds = max(60, math.ceil(hours * 60 / 240) * 60)
    with archive_connection() as db:
        rows = db.execute(
            "WITH ranked AS (SELECT payload, sample_minute, "
            "ROW_NUMBER() OVER (PARTITION BY sample_minute / ? ORDER BY sample_minute DESC) AS rn "
            "FROM dbo.storage_history WHERE root_key=? AND sample_minute >= ? AND sample_minute <= ?) "
            "SELECT payload FROM ranked WHERE rn=1 ORDER BY sample_minute",
            (bucket_seconds, _root_key(root), int(now.timestamp()) - hours * 3600, int(now.timestamp())),
        )
        return StorageHistory(samples=[StorageSample.model_validate_json(row["payload"]) for row in rows])
