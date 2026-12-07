from datetime import date
import logging
import os
import re
from pathlib import Path
import shutil
import stat
from tempfile import NamedTemporaryFile
from typing import Literal
from uuid import UUID

from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)
DEFAULT_SNAPSHOT_DIR = Path(__file__).resolve().parents[2] / "camera-snapshots"
GIB = 1024 ** 3


class SnapshotStorageError(RuntimeError):
    pass


class SnapshotCapacityError(SnapshotStorageError):
    pass


class StorageSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SNAPSHOT_STORAGE_",
        env_file=Path(__file__).resolve().parents[1] / ".env",
        extra="ignore",
    )

    reserve_bytes: int = Field(default=GIB, ge=0)
    reserve_percent: int = Field(default=5, ge=0, le=99)
    warning_percent: int = Field(default=10, ge=1, le=100)


class StorageCapacity(BaseModel):
    total_bytes: int
    free_bytes: int
    reserve_bytes: int
    warning_bytes: int
    status: Literal["healthy", "warning", "critical"]


class StorageStatus(StorageCapacity):
    archive_bytes: int
    batch_bytes: int
    manual_bytes: int
    other_bytes: int
    file_count: int
    snapshot_count: int


def _disk_usage(root: Path):
    path = root.resolve()
    while True:
        try:
            path.stat()
            break
        except FileNotFoundError:
            if path == path.parent:
                raise
            path = path.parent
    return shutil.disk_usage(path)


def _limits(total: int, settings: StorageSettings) -> tuple[int, int]:
    reserve = max(settings.reserve_bytes, (total * settings.reserve_percent + 99) // 100)
    warning = max(reserve, (total * settings.warning_percent + 99) // 100)
    return reserve, warning


def ensure_snapshot_capacity(root: Path, size: int = 0) -> None:
    try:
        usage = _disk_usage(root)
        reserve, _ = _limits(usage.total, StorageSettings())
    except (OSError, ValueError) as error:
        logger.error("Snapshot disk capacity check failed (%s).", type(error).__name__)
        raise SnapshotStorageError("Could not check snapshot storage capacity.") from None
    if usage.free - size <= reserve:
        raise SnapshotCapacityError("Snapshot capture stopped: storage is below the free-space reserve.")


def storage_capacity(root: Path) -> StorageCapacity:
    usage = _disk_usage(root)
    reserve, warning = _limits(usage.total, StorageSettings())
    return StorageCapacity(
        total_bytes=usage.total, free_bytes=usage.free, reserve_bytes=reserve, warning_bytes=warning,
        status="critical" if usage.free <= reserve else "warning" if usage.free <= warning else "healthy",
    )


def storage_status(root: Path) -> StorageStatus:
    capacity = storage_capacity(root)
    sizes = {"batches": 0, "manual": 0, "other": 0}
    count = 0
    snapshots = 0

    def scan_error(error: OSError) -> None:
        raise error

    try:
        root_mode = root.stat().st_mode
    except FileNotFoundError:
        root_mode = None
    if root_mode is not None:
        if not stat.S_ISDIR(root_mode):
            raise NotADirectoryError("Snapshot archive is not a directory.")
        for directory, folders, files in os.walk(root, followlinks=False, onerror=scan_error):
            folders[:] = [name for name in folders if not (Path(directory) / name).is_symlink()]
            for name in files:
                path = Path(directory) / name
                if path.is_symlink():
                    continue
                relative = path.relative_to(root)
                category = relative.parts[0] if relative.parts[0] in ("batches", "manual") else "other"
                sizes[category] += path.stat().st_size
                count += 1
                if re.fullmatch(r"channel-\d+", path.stem) and path.suffix.lower() in (".jpeg", ".jpg", ".png"):
                    snapshots += 1
    return StorageStatus(
        **capacity.model_dump(),
        archive_bytes=sum(sizes.values()), batch_bytes=sizes["batches"], manual_bytes=sizes["manual"],
        other_bytes=sizes["other"], file_count=count, snapshot_count=snapshots,
    )


def delete_batch_archives(root: Path) -> None:
    directory = root / "batches"
    if not directory.exists():
        return
    for batch in directory.iterdir():
        try:
            batch_id = UUID(batch.name)
        except ValueError:
            continue
        if batch.name == str(batch_id) and batch.is_dir():
            shutil.rmtree(batch)


def snapshot_thumbnail(path: Path) -> Path:
    destination = path.with_suffix(".thumb.webp")
    temporary = None
    try:
        if destination.is_file():
            return destination
        with Image.open(path) as image:
            image.thumbnail((480, 360), Image.Resampling.LANCZOS)
            thumbnail = image.convert("RGB")
            with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as output:
                temporary = Path(output.name)
                thumbnail.save(output, format="WEBP", quality=75)
        ensure_snapshot_capacity(path.parent, temporary.stat().st_size)
        temporary.replace(destination)
        return destination
    except (OSError, ValueError, UnidentifiedImageError) as error:
        raise SnapshotStorageError("Could not generate snapshot thumbnail.") from error
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not remove a temporary thumbnail file.")


def save_snapshot(root: Path, run_date: date, capture_id: str, channel: int, evidence: bytes) -> Path:
    directory = root / run_date.isoformat() / capture_id
    destination = directory / f"channel-{channel:03d}.jpeg"
    temporary = None
    try:
        ensure_snapshot_capacity(root, len(evidence))
        directory.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=directory, suffix=".tmp", delete=False) as output:
            temporary = Path(output.name)
            output.write(evidence)
        temporary.replace(destination)
        return destination
    except OSError:
        raise SnapshotStorageError("Could not write snapshot to the local archive.") from None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not remove a temporary snapshot file.")
