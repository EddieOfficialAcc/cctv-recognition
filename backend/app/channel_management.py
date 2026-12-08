"""Channel inventory and exclusions, backed by capture evidence rather than image appearance."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import closing
from datetime import datetime, timezone
import logging
from pathlib import Path
from typing import Annotated, Literal

import pyodbc
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path as PathParameter, Query, Response
from pydantic import BaseModel, ValidationError

from app.archive_database import ArchiveDatabase, archive_connection
from app.auth import require_user
from app.channel_exclusions import ChannelExclusionRequest, ChannelExclusions, ChannelObservation, recorder_key
from app.database import DatabaseSettings, connect
from app.inspection import InvalidScreenshot, prepare_screenshot
from app.recorder import (
    MAX_CHANNELS, Recorder, RecorderAuthenticationError, RecorderChannelNotFoundError,
    RecorderError, RecorderSettings, _address,
)
from app.scheduled_inspection import _eligible_recorders
from app.snapshot_storage import SnapshotStorageError

logger = logging.getLogger(__name__)
SCAN_LOCK = "cctv_channel_reachability_scan"


class ManagedChannel(BaseModel):
    recorder_key: str | None
    shop_code: str
    region: str
    brand: str
    channel: int
    configured_count: int | None
    status: Literal["available", "not_found", "unverified", "unchecked"]
    message: str = ""
    checked_at: str | None = None
    excluded: bool = False
    exclusion_reason: str | None = None


class ChannelPage(BaseModel):
    items: list[ManagedChannel]
    total: int
    page: int
    page_size: int


def channel_errors(response: Response):
    response.headers["Cache-Control"] = "no-store"
    try:
        yield
    except (pyodbc.Error, OSError, SnapshotStorageError, ValidationError) as error:
        logger.error("Channel management operation failed (%s).", type(error).__name__)
        raise HTTPException(503, "Channel management storage or configuration unavailable.") from None


router = APIRouter(prefix="/api/camera-channels", tags=["camera channels"],
                   dependencies=[Depends(require_user), Depends(channel_errors)])


class ChannelScan(BaseModel):
    status: Literal["idle", "running", "completed", "failed", "interrupted"] = "idle"
    total: int = 0
    checked: int = 0
    available: int = 0
    not_found: int = 0
    unverified: int = 0
    started_at: datetime | None = None
    finished_at: datetime | None = None
    message: str = ""


def _save_scan(scan: ChannelScan) -> None:
    payload = scan.model_dump_json()
    with archive_connection() as db:
        db.execute(
            "UPDATE dbo.channel_scan_state SET definition=? WHERE id=1; "
            "IF @@ROWCOUNT=0 INSERT INTO dbo.channel_scan_state(id,definition) VALUES(1,?)",
            (payload, payload),
        )


@router.get("/scan", response_model=ChannelScan)
def scan_status() -> ChannelScan:
    with archive_connection() as db:
        row = db.execute("SELECT definition FROM dbo.channel_scan_state WHERE id=1").fetchone()
        scan = ChannelScan.model_validate_json(row[0]) if row else ChannelScan()
        if scan.status == "running" and db.execute(
            "SELECT APPLOCK_TEST('public', ?, 'Exclusive', 'Session')", (SCAN_LOCK,),
        ).fetchone()[0] == 1:
            scan.status = "interrupted"
            scan.message = "Channel scan interrupted. Start a new scan to retry unchecked channels."
        return scan


def _probe_recorder(row, channels: list[int], settings: RecorderSettings) -> list[ChannelObservation]:
    brand = str(row[4] or "DAHAU").strip().upper() if len(row) >= 7 else "DAHAU"
    username = str(row[5] or "admin").strip() if len(row) >= 7 else "admin"
    password = str(row[6] or "").strip() if len(row) >= 7 else ""
    if not password:
        password = (settings.hikvision_password if brand == "HIKVISION" else settings.dahau_password).get_secret_value()
    observations: list[ChannelObservation] = []
    try:
        recorder = Recorder(row[2], username, password, brand)
    except RecorderError as error:
        return [ChannelObservation(channel=channel, status="unverified", message=str(error),
                                   checked_at=datetime.now(timezone.utc)) for channel in channels]
    rejected = False
    for channel in channels:
        status: Literal["available", "not_found", "unverified"] = "unverified"
        message = "Not attempted: recorder authentication failed on a previous channel."
        if not rejected:
            try:
                prepare_screenshot(recorder.snapshot(channel, canonical_only=True))
                status, message = "available", ""
            except RecorderAuthenticationError as error:
                rejected, message = True, str(error)
            except RecorderChannelNotFoundError as error:
                status, message = "not_found", str(error)
            except (RecorderError, InvalidScreenshot) as error:
                message = str(error)
        observations.append(ChannelObservation(channel=channel, status=status, message=message,
                                               checked_at=datetime.now(timezone.utc)))
    return observations


def _run_scan(root: Path, jobs: list[tuple[str, list, list[int]]], scan: ChannelScan,
              settings: RecorderSettings, connection: pyodbc.Connection) -> None:
    try:
        store = ChannelExclusions(root)
        with ThreadPoolExecutor(max_workers=settings.capture_concurrency, thread_name_prefix="channel-scan") as pool:
            pending = iter(jobs)
            active = {}
            for _ in range(settings.capture_concurrency):
                job = next(pending, None)
                if job is not None:
                    key, row, channels = job
                    active[pool.submit(_probe_recorder, row, channels, settings)] = key
            while active:
                completed, _ = wait(active, return_when=FIRST_COMPLETED)
                for future in completed:
                    with closing(connection.cursor()) as cursor:
                        cursor.execute("SELECT 1").fetchone()
                    key = active.pop(future)
                    observations = future.result()
                    store.record_observations({key: observations})
                    scan.checked += len(observations)
                    scan.available += sum(item.status == "available" for item in observations)
                    scan.not_found += sum(item.status == "not_found" for item in observations)
                    scan.unverified += sum(item.status == "unverified" for item in observations)
                    _save_scan(scan)
                    job = next(pending, None)
                    if job is not None:
                        key, row, channels = job
                        active[pool.submit(_probe_recorder, row, channels, settings)] = key
        scan.status = "completed"
        scan.finished_at = datetime.now(timezone.utc)
        _save_scan(scan)
    except Exception:
        logger.exception("Channel reachability scan failed.")
        scan.status = "failed"
        scan.finished_at = datetime.now(timezone.utc)
        scan.message = "Channel scan failed. Check backend logs and database access."
        try:
            _save_scan(scan)
        except (pyodbc.Error, ValidationError):
            logger.exception("Could not persist channel scan failure.")
    finally:
        connection.close()


@router.post("/scan", response_model=ChannelScan, status_code=202)
def start_scan(background: BackgroundTasks) -> ChannelScan:
    connection = connect(DatabaseSettings())
    try:
        lock = ArchiveDatabase(connection).execute(
            "DECLARE @result int; EXEC @result=sp_getapplock "
            "@Resource=?, @LockMode='Exclusive', @LockOwner='Session', @LockTimeout=0; SELECT @result",
            (SCAN_LOCK,),
        ).fetchone()
        if lock is not None and lock[0] == -1:
            raise HTTPException(409, "A channel scan is already running.")
        if lock is None or lock[0] < 0:
            raise pyodbc.OperationalError("Could not acquire channel scan lock.")
        settings = RecorderSettings()
        store = ChannelExclusions(settings.snapshot_dir)
        jobs = []
        seen: set[str] = set()
        for row in _eligible_recorders(include_missing_addresses=True):
            try:
                key = _configuration_key(row)
            except RecorderError as error:
                logger.warning("Recorder cannot be scanned: %s", error)
                continue
            if key in seen:
                continue
            seen.add(key)
            quantity = row[3]
            configured = quantity if isinstance(quantity, int) and 1 <= quantity <= MAX_CHANNELS else 0
            channels = store.channels(key, configured)
            if channels:
                jobs.append((key, list(row), channels))
            else:
                logger.warning("Recorder has no valid configured or previously available channels.")
        if not jobs:
            raise HTTPException(422, "No existing channels are configured for scanning.")
        scan = ChannelScan(status="running", total=sum(len(job[2]) for job in jobs),
                           started_at=datetime.now(timezone.utc))
        _save_scan(scan)
        background.add_task(_run_scan, settings.snapshot_dir, jobs, scan, settings, connection)
        return scan
    except Exception:
        connection.close()
        raise


def _configuration_key(row) -> str:
    shop, region, address = row[:3]
    if not shop or not region or not isinstance(address, str):
        raise RecorderError("Shop, region or recorder address is missing.")
    return recorder_key(shop.strip(), region.strip(), f"http://{_address(address)}")


@router.get("", response_model=ChannelPage)
def list_channels(
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
    search: Annotated[str, Query(max_length=100)] = "",
    status: Literal["available", "not_found", "unverified", "unchecked"] | None = None,
    excluded_only: bool = False,
) -> ChannelPage:
    store = ChannelExclusions(RecorderSettings().snapshot_dir)
    all_observations, all_exclusions = store.inventory()
    items: list[ManagedChannel] = []
    seen: set[str] = set()
    term = search.strip().casefold()
    for row in _eligible_recorders(include_missing_addresses=True):
        shop, region, _, quantity = row[:4]
        brand = str(row[4] or "") if len(row) >= 7 else "DAHAU"
        try:
            key = _configuration_key(row)
        except RecorderError as error:
            items.append(ManagedChannel(
                recorder_key=None, shop_code=shop or "", region=region or "", brand=brand,
                channel=0, configured_count=quantity, status="unverified", message=str(error),
            ))
            continue
        if key in seen:
            continue
        seen.add(key)
        observations = all_observations.get(key, {})
        excluded = all_exclusions.get(key, {})
        configured = range(1, quantity + 1) if isinstance(quantity, int) and 1 <= quantity <= MAX_CHANNELS else ()
        channels = sorted(set(configured) | observations.keys() | excluded.keys())
        if not channels:
            items.append(ManagedChannel(
                recorder_key=key, shop_code=shop or "", region=region or "", brand=brand,
                channel=0, configured_count=quantity, status="unverified",
                message=f"Configured camera count must be between 1 and {MAX_CHANNELS}. Correct the recorder configuration.",
            ))
        for channel in channels:
            observation = observations.get(channel)
            items.append(ManagedChannel(
                recorder_key=key, shop_code=shop or "", region=region or "", brand=brand,
                channel=channel, configured_count=quantity,
                status=observation.status if observation else "unchecked",
                message=observation.message if observation else "",
                checked_at=observation.checked_at.isoformat() if observation else None,
                excluded=channel in excluded, exclusion_reason=excluded.get(channel),
            ))
    filtered = [item for item in items
                if (not status or item.status == status) and (not excluded_only or item.excluded)
                and (not term or term in f"{item.shop_code} {item.region} {item.brand}".casefold()
                     or (term.isdecimal() and item.channel == int(term)))]
    start = (page - 1) * page_size
    return ChannelPage(items=filtered[start:start + page_size], total=len(filtered),
                       page=page, page_size=page_size)


@router.patch("/{key}/{channel}", response_model=ChannelExclusionRequest)
def set_exclusion(key: str, channel: Annotated[int, PathParameter(ge=1, le=MAX_CHANNELS)],
                  selection: ChannelExclusionRequest) -> ChannelExclusionRequest:
    valid_keys = set()
    for row in _eligible_recorders(include_missing_addresses=True):
        try:
            valid_keys.add(_configuration_key(row))
        except RecorderError:
            continue
    if key not in valid_keys:
        raise HTTPException(404, "Recorder not found in current configuration.")
    ChannelExclusions(RecorderSettings().snapshot_dir).set_skipped(key, channel, selection.skip)
    return selection
