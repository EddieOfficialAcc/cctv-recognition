"""On-demand capture batches, independent of the daily SQL inspection runs.

Reports live at <snapshot_dir>/batches/<batch UUID>/report.json; JPEGs are below
that folder, grouped by Hong Kong date and recorder index. A SQL session lock
serializes backend instances and permits interrupted-job recovery after restart.
"""
from collections import deque
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import closing, contextmanager
from datetime import date, datetime
import logging
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event
import time as clock
from typing import Annotated, Literal
from uuid import UUID, uuid4

import pyodbc
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.auth import require_user
from app.channel_exclusions import ChannelExclusionRequest, ChannelExclusions, ChannelObservation, exclusion_message, recorder_key
from app.database import DatabaseSettings, connect
from app.inspection import InvalidScreenshot, prepare_screenshot
from app.storage_history import snapshot_check_finished
from app.inspection_reports import CaptureIssue, Item, ItemPage, Run
from app.operational_branches import BRANCH_SKIPPED, BranchUnavailable, available_shops
from app.recorder import (
    MAX_CHANNELS, Recorder, RecorderAuthenticationError, RecorderChannelNotFoundError,
    RecorderError, RecorderSettings, _address,
)
from app.scheduled_inspection import HONG_KONG, _eligible_recorders, _utc_now
from app.snapshot_storage import (
    SnapshotCapacityError, SnapshotStorageError, ensure_snapshot_capacity, save_snapshot, snapshot_thumbnail,
)
from app.snapshot_analysis import AnalysisPage, AnalysisQueue, AnalysisSummary, AnalysisStatus, CaptureForAnalysis, QueueError
from app.snapshot_analysis_api import require_vision
from app.snapshot_catalog import SnapshotCatalog
from app.recognition_models import RecognitionRecord

logger = logging.getLogger(__name__)


class BrandProgress(BaseModel):
    brand: Literal["DAHAU", "HIKVISION", "UNKNOWN"]
    total: int
    completed: int
    failed: int
    skipped: int
    interrupted: int
    stopped: int
    saved: int


class BatchRun(Run):
    id: UUID
    error: str = ""
    analysis_error: str = ""
    schedule_name: str = ""
    stopped: int = 0
    capture_brands: list[Literal["DAHAU", "HIKVISION"]] = Field(default_factory=list)
    stop_requested: list[Literal["DAHAU", "HIKVISION"]] = Field(default_factory=list)
    brand_progress: list[BrandProgress] = Field(default_factory=list)
    channel_audit_max: int | None = None


class BatchReport(BaseModel):
    id: UUID
    status: Literal["running", "completed", "interrupted", "stopped"] = "running"
    started_at: datetime
    finished_at: datetime | None = None
    error: str = ""
    items: list[Item]
    recorder_keys: dict[int, str] = Field(default_factory=dict)
    recorder_brands: dict[int, Literal["DAHAU", "HIKVISION"]] = Field(default_factory=dict)
    recheck_skipped: bool = False
    auto_analyze: bool = False
    email_alert: bool = False
    analysis_error: str = ""
    schedule_name: str = ""
    channel_audit_max: int | None = None

    def summary(self) -> BatchRun:
        counts = {status: sum(item.status == status for item in self.items)
                  for status in ("completed", "failed", "skipped", "interrupted", "stopped")}
        brands = sorted({self.recorder_brands[item.recorder_index] for item in self.items
                         if item.status in ("pending", "capturing") and item.recorder_index in self.recorder_brands})
        groups: dict[str, list[Item]] = {}
        for item in self.items:
            brand = self.recorder_brands.get(item.recorder_index, "UNKNOWN")
            groups.setdefault(brand, []).append(item)
        progress = [
            BrandProgress(
                brand=brand, total=len(items), saved=sum(item.has_evidence for item in items),
                **{status: sum(item.status == status for item in items)
                   for status in ("completed", "failed", "skipped", "interrupted", "stopped")},
            )
            for brand in ("DAHAU", "HIKVISION", "UNKNOWN")
            if (items := groups.get(brand))
        ]
        return BatchRun(
            id=self.id, run_date=self.started_at.astimezone(HONG_KONG).date(),
            status=self.status, started_at=self.started_at, finished_at=self.finished_at,
            total=len(self.items), saved=sum(item.has_evidence for item in self.items),
            error=self.error, analysis_error=self.analysis_error, schedule_name=self.schedule_name,
            capture_brands=brands, brand_progress=progress, channel_audit_max=self.channel_audit_max, **counts,
        )


class BatchPage(BaseModel):
    items: list[BatchRun]
    total: int
    page: int
    page_size: int
    schedules: list[str]


class GalleryJob(BaseModel):
    id: UUID
    status: AnalysisStatus
    record: RecognitionRecord | None
    message: str = ""
    retry_at: datetime | None = None


class GalleryPage(ItemPage):
    jobs: list[GalleryJob]
    summary: AnalysisSummary
    saved: int
    shops: int
    unsaved: int


def _directory(root: Path, batch_id: UUID) -> Path:
    return root / "batches" / str(batch_id)


def _write_report(root: Path, report: BatchReport) -> None:
    with SnapshotCatalog(root).writing(report):
        _write_report_file(root, report)


def _write_report_file(root: Path, report: BatchReport) -> None:
    directory = _directory(root, report.id)
    temporary = None
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, suffix=".tmp", delete=False) as output:
            temporary = Path(output.name)
            output.write(report.model_dump_json())
        for attempt in range(6):
            try:
                temporary.replace(directory / "report.json")
                break
            except PermissionError as error:
                # Windows readers may briefly deny replacing an existing report.
                if getattr(error, "winerror", None) not in (5, 32, 33) or attempt == 5:
                    raise
                clock.sleep(0.02 * 2 ** attempt)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _read_report(root: Path, batch_id: UUID) -> BatchReport:
    try:
        return BatchReport.model_validate_json((_directory(root, batch_id) / "report.json").read_text("utf-8"))
    except FileNotFoundError:
        raise HTTPException(404, "Snapshot batch not found.") from None


def _reports(root: Path) -> list[BatchReport]:
    directory = root / "batches"
    if not directory.exists():
        return []
    return [_read_report(root, UUID(path.parent.name)) for path in directory.glob("*/report.json")]


def _acquire_lock():
    connection = connect(DatabaseSettings())
    try:
        with closing(connection.cursor()) as cursor:
            result = cursor.execute(
                "SET NOCOUNT ON; DECLARE @result int; EXEC @result = sp_getapplock "
                "@Resource='cctv_manual_snapshot_batch', @LockMode='Exclusive', "
                "@LockOwner='Session', @LockTimeout=0; SELECT @result"
            ).fetchone()[0]
        if result < 0:
            connection.close()
            return None
        return connection
    except Exception:
        connection.close()
        raise


def _release_lock(connection) -> None:
    try:
        with closing(connection.cursor()) as cursor:
            cursor.execute(
                "EXEC sp_releaseapplock @Resource='cctv_manual_snapshot_batch', @LockOwner='Session'"
            )
    finally:
        connection.close()


def delete_all_records(root: Path) -> int:
    from app.snapshot_cleanup import delete_batches

    return delete_batches(root)


def _recover_interrupted(root: Path) -> None:
    # Call only while holding the batch lock: another backend may own the active job.
    for batch_id in SnapshotCatalog(root).running_ids():
        report = _read_report(root, batch_id)
        for item in report.items:
            if item.status in ("pending", "capturing"):
                item.status = "interrupted"
                item.message = "Backend stopped before completing this channel. Start a new batch to retry."
        report.status = "interrupted"
        report.error = "Backend stopped before the batch finished."
        report.finished_at = _utc_now()
        _write_report(root, report)


def _refresh_reports(root: Path) -> None:
    connection = _acquire_lock()
    if connection is not None:
        try:
            with AnalysisQueue(root).connection() as db:
                db.lock("cctv_review_schedules")
                running_occurrence = db.execute(
                    "SELECT TOP (1) 1 FROM dbo.review_occurrences WHERE status='running'"
                ).fetchone()
            if not running_occurrence:
                _recover_interrupted(root)
        finally:
            _release_lock(connection)


@contextmanager
def _storage_errors():
    try:
        yield
    except BranchUnavailable as error:
        raise HTTPException(503, str(error)) from None
    except QueueError as error:
        logger.error("Snapshot AI queue operation failed: %s", error)
        raise HTTPException(503, "AI review storage or configuration unavailable.") from None
    except (OSError, ValueError, pyodbc.Error, SnapshotStorageError) as error:
        logger.error("Snapshot batch storage operation failed (%s).", type(error).__name__)
        raise HTTPException(503, "Snapshot batch storage unavailable.") from None


def storage_errors(response: Response):
    response.headers["Cache-Control"] = "no-store"
    with _storage_errors():
        yield


def _plan_batch(password: str, root: Path | None = None,
                recheck_skipped: bool = False, hikvision_password: str = "",
                *, brand_filter: Literal["DAHAU", "HIKVISION"] | None = None,
                channel_audit_max: int | None = None) -> tuple[BatchReport, dict[int, Recorder]]:
    root = root if root is not None else RecorderSettings().snapshot_dir
    exclusions = ChannelExclusions(root)
    report = BatchReport(id=uuid4(), started_at=_utc_now(), items=[], recheck_skipped=recheck_skipped,
                         channel_audit_max=channel_audit_max)
    recorders: dict[int, Recorder] = {}
    seen: set[tuple[str, str, str]] = set()
    operational_shops = available_shops()
    rows = (_eligible_recorders(include_missing_addresses=True, brand=brand_filter)
            if brand_filter else _eligible_recorders(include_missing_addresses=True))
    for index, row in enumerate(rows, 1):
        if len(row) >= 7:
            shop, region, address, quantity, brand, username, db_password = row[:7]
        else:
            shop, region, address, quantity = row[:4]
            brand, username, db_password = "DAHAU", "admin", ""
        if isinstance(brand, str):
            normalized_brand = brand.strip().upper()
            if normalized_brand == "DAHAU":
                report.recorder_brands[index] = "DAHAU"
            elif normalized_brand == "HIKVISION":
                report.recorder_brands[index] = "HIKVISION"
        shop, region = (shop or "").strip(), (region or "").strip()
        if shop and shop not in operational_shops:
            report.items.append(Item(
                id=uuid4(), recorder_index=index, shop_code=shop[:50], region=region[:20],
                channel=0, camera_name="", status="skipped", coverage_method="none",
                message=BRANCH_SKIPPED,
                captured_at=None, has_evidence=False, has_record=False, can_exclude=False,
            ))
            continue
        message = ""
        excluded: dict[int, str] = {}
        try:
            if not shop or len(shop) > 50 or region not in ("Hong Kong", "Macau"):
                raise RecorderError("Shop code or region is invalid.")
            if channel_audit_max is None and (not isinstance(quantity, int) or not 1 <= quantity <= MAX_CHANNELS):
                raise RecorderError(f"Configured camera count must be between 1 and {MAX_CHANNELS}.")
            if not isinstance(address, str) or not address.strip():
                raise RecorderError("Recorder internal IP address is missing.")
            brand = (brand or "DAHAU").strip().upper()
            username = (username or "admin").strip()
            recorder_password = (db_password or "").strip()
            if not recorder_password:
                recorder_password = hikvision_password if brand == "HIKVISION" else password
            recorder = (Recorder(address, username, recorder_password, brand)
                        if brand != "DAHAU" else Recorder(address, username, recorder_password))
            key = (shop, region, recorder.base)
            if key in seen:
                raise RecorderError("Duplicate recorder configuration for this shop and address.")
            seen.add(key)
            recorders[index] = recorder
            report.recorder_brands[index] = "HIKVISION" if recorder.brand == "HIKVISION" else "DAHAU"
            report.recorder_keys[index] = recorder_key(shop, region, recorder.base)
            if not recheck_skipped and channel_audit_max is None:
                excluded = exclusions.get(report.recorder_keys[index])
        except RecorderError as error:
            message = str(error)
        channels = ((range(1, channel_audit_max + 1) if channel_audit_max is not None
                     else exclusions.channels(report.recorder_keys[index], quantity)) if not message else (0,))
        for channel in channels:
            skipped_channel = channel in excluded
            report.items.append(Item(
                id=uuid4(), recorder_index=index, shop_code=shop[:50], region=region[:20],
                channel=channel, camera_name=f"Channel {channel}" if channel else "",
                status="skipped" if message or skipped_channel else "pending",
                coverage_method=("none" if message else "excluded" if skipped_channel else
                                 "channel_audit" if channel_audit_max else
                                 "discovered_channel" if channel > quantity else "configured_count"),
                message=exclusion_message(excluded[channel]) if skipped_channel else message,
                captured_at=None, has_evidence=False, has_record=False,
                excluded=skipped_channel, can_exclude=not bool(message),
            ))
    return report, recorders


def _evidence_path(root: Path, report: BatchReport, item: Item) -> Path:
    return (_directory(root, report.id) / report.started_at.astimezone(HONG_KONG).date().isoformat()
            / str(item.recorder_index) / f"channel-{item.channel:03d}.jpeg")


def index_capture_history(queue: AnalysisQueue) -> None:
    try:
        indexed = queue.capture_ids()
        for report in _reports(queue.root):
            for item in report.items:
                key = report.recorder_keys.get(item.recorder_index)
                if (str(item.id) not in indexed and item.status == "completed"
                        and item.has_evidence and item.captured_at and key):
                    queue.register_capture(item.id, _evidence_path(queue.root, report, item), key,
                                           item.channel, item.captured_at, historical=True)
                    indexed.add(str(item.id))
    except (OSError, ValueError, ValidationError, HTTPException) as error:
        logger.error("Snapshot history indexing failed (%s).", type(error).__name__)
        raise QueueError("Snapshot history could not be indexed.") from None


class CaptureStoppedError(RuntimeError):
    pass


def _failure_reason(error: Exception) -> str:
    if isinstance(error, CaptureStoppedError):
        return "Backend stopped before scheduled capture completed. Saved snapshots and AI jobs are retained."
    if isinstance(error, BranchUnavailable):
        return str(error)
    if isinstance(error, SnapshotStorageError):
        return str(error)
    if isinstance(error, OSError):
        windows_code = getattr(error, "winerror", None)
        code = f"Windows error {windows_code}" if windows_code is not None else f"OS error {error.errno}"
        return (f"Local archive/report operation failed ({type(error).__name__}, {code}). "
                "Check archive permissions, free disk space and file locks.")
    if isinstance(error, pyodbc.Error):
        return "The batch database connection failed. Check database connectivity and backend logs."
    return f"Unexpected batch processing error ({type(error).__name__}). Check backend logs."


def _download_snapshot(recorder: Recorder, channel: int, canonical_only: bool = False,
                       *, allow_rtsp_fallback: bool = False) -> tuple[bytes, datetime]:
    if allow_rtsp_fallback:
        image = recorder.snapshot(channel, canonical_only=canonical_only, allow_rtsp_fallback=True)
    else:
        image = recorder.snapshot(channel, canonical_only=True) if canonical_only else recorder.snapshot(channel)
    return image, _utc_now()


def _capture_batch(root: Path, report: BatchReport, recorders: dict[int, Recorder], connection,
                   *, stopped: Event | None = None, allow_rtsp_fallback: bool = False) -> None:
    last_progress_write = clock.monotonic()

    def write_progress() -> None:
        nonlocal last_progress_write
        # Full-range audits can contain tens of thousands of channels.
        if report.channel_audit_max is None or clock.monotonic() - last_progress_write >= 2:
            _write_report(root, report)
            last_progress_write = clock.monotonic()

    try:
        exclusions = ChannelExclusions(root)
        queue = AnalysisQueue(root)
        operational_shops = available_shops()
        next_branch_check = clock.monotonic() + 60
        present: dict[int, set[int]] = {}
        not_found: dict[int, set[int]] = {}
        rejected: set[int] = set()
        applied_stops: set[str] = set()
        pending_by_recorder: dict[int, deque[Item]] = {}
        for item in report.items:
            if item.status == "pending":
                pending_by_recorder.setdefault(item.recorder_index, deque()).append(item)
        ready = deque(pending_by_recorder)
        active: dict[Future[tuple[bytes, datetime]], Item] = {}
        concurrency = RecorderSettings().capture_concurrency
        with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="snapshot") as pool:
            while ready or active:
                stopping = stopped is not None and stopped.is_set()
                while ready and len(active) < concurrency and not stopping:
                    if clock.monotonic() >= next_branch_check:
                        operational_shops = available_shops()
                        next_branch_check = clock.monotonic() + 60
                    stop_brands = queue.capture_stops_at_boundary(report.id) - applied_stops
                    if stop_brands:
                        for pending in report.items:
                            if pending.status != "pending":
                                continue
                            brand = report.recorder_brands.get(
                                pending.recorder_index, recorders[pending.recorder_index].brand,
                            )
                            if brand in stop_brands:
                                pending.status = "stopped"
                                pending.message = "Capture stopped by user. Start a new batch to capture this channel."
                        applied_stops.update(stop_brands)
                        _write_report(root, report)
                    index = ready.popleft()
                    items = pending_by_recorder[index]
                    while items and items[0].status != "pending":
                        items.popleft()
                    if not items:
                        continue
                    if items[0].shop_code not in operational_shops:
                        while items:
                            pending = items.popleft()
                            if pending.status == "pending":
                                pending.status = "skipped"
                                pending.message = BRANCH_SKIPPED
                                pending.can_exclude = False
                        write_progress()
                        continue
                    item = items.popleft()
                    with closing(connection.cursor()) as cursor:
                        cursor.execute("SELECT 1").fetchone()
                    if index in rejected:
                        item.status = "failed"
                        item.message = "Not attempted: recorder authentication failed on a previous channel."
                        write_progress()
                        if items:
                            ready.append(index)
                        continue
                    item.status = "capturing"
                    item.capture_source = recorders[index].capture_source
                    item.capture_stream = recorders[index].capture_stream
                    write_progress()
                    active[pool.submit(_download_snapshot, recorders[index], item.channel,
                                       report.channel_audit_max is not None,
                                       allow_rtsp_fallback=allow_rtsp_fallback and report.channel_audit_max is None)] = item
                    stopping = stopped is not None and stopped.is_set()
                if not active:
                    if stopping:
                        raise CaptureStoppedError()
                    continue
                completed, _ = wait(active, timeout=0.2, return_when=FIRST_COMPLETED)
                for future in completed:
                    item = active.pop(future)
                    index = item.recorder_index
                    observation_status: Literal["available", "not_found", "unverified"] = "available"
                    try:
                        content, captured_at = future.result()
                        image = prepare_screenshot(content)
                        present.setdefault(index, set()).add(item.channel)
                        item.captured_at = captured_at
                        save_snapshot(_directory(root, report.id), report.started_at.astimezone(HONG_KONG).date(),
                                      str(index), item.channel, image)
                        item.has_evidence = True
                        item.status = "completed"
                        if recorders[index].rtsp_fallback_reason:
                            item.message = (f"{recorders[index].rtsp_fallback_reason} "
                                            "Using RTSP fallback for this capture batch.")
                        try:
                            snapshot_thumbnail(_evidence_path(root, report, item))
                        except SnapshotStorageError as error:
                            logger.warning("Snapshot saved but thumbnail generation failed for %s: %s", item.id, error)
                    except SnapshotCapacityError:
                        raise
                    except (RecorderError, InvalidScreenshot, SnapshotStorageError) as error:
                        if isinstance(error, RecorderAuthenticationError):
                            rejected.add(index)
                        if isinstance(error, RecorderChannelNotFoundError):
                            not_found.setdefault(index, set()).add(item.channel)
                        observation_status = "not_found" if isinstance(error, RecorderChannelNotFoundError) else "unverified"
                        item.status = "failed"
                        item.message = str(error)[:1000]
                    finally:
                        item.capture_source = recorders[index].capture_source
                        item.capture_stream = recorders[index].capture_stream
                    exclusions.record_observations({report.recorder_keys[index]: [ChannelObservation(
                        channel=item.channel, status=observation_status, message=item.message, checked_at=_utc_now(),
                    )]})
                    write_progress()
                    if item.has_evidence and item.captured_at:
                        queue.register_capture(
                            item.id, _evidence_path(root, report, item),
                            report.recorder_keys[index], item.channel, item.captured_at,
                        )
                    if report.auto_analyze and item.has_evidence:
                        try:
                            _enqueue_item(root, report, item)
                        except QueueError as error:
                            report.analysis_error = str(error)
                            logger.error("Snapshot saved but AI enqueue failed for %s: %s", item.id, error)
                            _write_report(root, report)
                    if pending_by_recorder[index]:
                        ready.append(index)
        for index, key in report.recorder_keys.items():
            exclusions.record_results(
                key, present.get(index, set()), not_found.get(index, set()),
                recheck=report.recheck_skipped and report.channel_audit_max is None,
            )
        report.status = "stopped" if any(item.status == "stopped" for item in report.items) else "completed"
        report.finished_at = _utc_now()
        _write_report(root, report)
    except Exception as error:
        report.error = _failure_reason(error)
        logger.error("Snapshot batch %s stopped: %s", report.id, report.error)
        report.status = "interrupted"
        report.finished_at = _utc_now()
        for item in report.items:
            if item.status in ("pending", "capturing"):
                item.status = "interrupted"
                item.message = f"{report.error} Start a new batch to retry."
        try:
            _write_report(root, report)
        except (OSError, QueueError) as storage_error:
            logger.error("Could not persist interrupted batch (%s).", type(storage_error).__name__)
    finally:
        _release_lock(connection)
        snapshot_check_finished(root)


router = APIRouter(prefix="/api/snapshot-batches", tags=["snapshot batches"],
                   dependencies=[Depends(require_user), Depends(storage_errors)])


@router.post("", response_model=BatchRun, status_code=202)
def start_batch(background: BackgroundTasks, recheck_skipped: bool = False,
                brand: Literal["DAHAU", "HIKVISION"] | None = None,
                capture_limit: Annotated[int | None, Query(ge=1, le=2147483647)] = None,
                channel_audit_max: Annotated[int | None, Query(ge=1, le=MAX_CHANNELS)] = None) -> BatchRun:
    if channel_audit_max is not None:
        raise HTTPException(422, "Channel scans use /api/camera-channels/scan and do not create snapshot batches.")
    settings = RecorderSettings()
    password = settings.dahau_password.get_secret_value()
    hikvision_password = settings.hikvision_password.get_secret_value()
    if not password.strip() and not hikvision_password.strip():
        raise HTTPException(503, "Manual snapshot capture is not configured.")
    if capture_limit is not None and channel_audit_max is not None:
        raise HTTPException(422, "A channel audit cannot be combined with a capture limit.")
    if capture_limit is not None:
        require_vision()
    try:
        ensure_snapshot_capacity(settings.snapshot_dir)
    except SnapshotStorageError as error:
        raise HTTPException(503, str(error)) from None
    auto_analyze = channel_audit_max is None and (
        capture_limit is not None or AnalysisQueue(settings.snapshot_dir).auto_analyze()
    )
    connection = _acquire_lock()
    if connection is None:
        raise HTTPException(409, "A manual snapshot batch is already running.")
    try:
        _recover_interrupted(settings.snapshot_dir)
        report, recorders = _plan_batch(
            password, settings.snapshot_dir, recheck_skipped, hikvision_password,
            brand_filter=brand, channel_audit_max=channel_audit_max,
        )
        if not report.items:
            raise HTTPException(422, "No recorders match the selected brand for batch capture.")
        if capture_limit is not None:
            report.items = [item for item in report.items if item.status == "pending"][:capture_limit]
            if not report.items:
                raise HTTPException(422, "No eligible channels are available for limited capture.")
        report.auto_analyze = auto_analyze
        report.email_alert = True
        _write_report(settings.snapshot_dir, report)
        background.add_task(_capture_batch, settings.snapshot_dir, report, recorders, connection,
                            allow_rtsp_fallback=settings.rtsp_fallback_enabled)
        return report.summary()
    except Exception:
        _release_lock(connection)
        raise


@router.post("/{batch_id}/stop/{brand}", response_model=BatchRun, status_code=202)
def stop_batch_brand(batch_id: UUID, brand: Literal["DAHAU", "HIKVISION"]) -> BatchRun:
    root = RecorderSettings().snapshot_dir
    report = _read_report(root, batch_id)
    summary = report.summary()
    if report.status != "running" or brand not in summary.capture_brands:
        raise HTTPException(409, "This brand has no capture in progress.")
    queue = AnalysisQueue(root)
    queue.request_capture_stop(batch_id, brand)
    stops = queue.capture_stops(batch_id)
    summary.stop_requested = [value for value in ("DAHAU", "HIKVISION") if value in stops]
    return summary


def _enqueue_item(root: Path, report: BatchReport, item: Item) -> None:
    AnalysisQueue(root).enqueue(
        f"batch:{report.id}", item.id, _evidence_path(root, report, item), item.shop_code, item.region,
        item.channel, item.captured_at, recorder_key=report.recorder_keys.get(item.recorder_index),
    )


class AnalysisSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: Literal[20] | None = 20
    item_ids: list[UUID] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def validate_selection(self):
        if "item_ids" in self.model_fields_set:
            if self.item_ids is None or "limit" in self.model_fields_set:
                raise ValueError("Choose either snapshot IDs or a batch limit.")
            if len(set(self.item_ids)) != len(self.item_ids):
                raise ValueError("Snapshot IDs must be unique.")
        return self


@router.post("/{batch_id}/analysis", response_model=AnalysisPage, status_code=202)
def analyze_batch(batch_id: UUID, selection: AnalysisSelection) -> AnalysisPage:
    require_vision()
    root = RecorderSettings().snapshot_dir
    report = _read_report(root, batch_id)
    if report.status == "running":
        raise HTTPException(409, "Wait for capture to finish before starting a batch review.")
    items = [item for item in report.items if item.has_evidence]
    if selection.item_ids is not None:
        selected = set(selection.item_ids)
        items = [item for item in items if item.id in selected]
        if len(items) != len(selected):
            raise HTTPException(422, "Each selected snapshot must belong to this batch and have saved evidence.")
    elif selection.limit:
        items = items[:selection.limit]
    if not items:
        raise HTTPException(422, "This batch has no saved snapshots to analyze.")
    queue = AnalysisQueue(root)
    queue.enqueue_many(f"batch:{batch_id}", [
        CaptureForAnalysis(item.id, _evidence_path(root, report, item), item.shop_code, item.region,
                           item.channel, item.captured_at, report.recorder_keys.get(item.recorder_index))
        for item in items
    ])
    return queue.page(f"batch:{batch_id}")


@router.get("", response_model=list[BatchRun])
def list_batches() -> list[BatchRun]:
    root = RecorderSettings().snapshot_dir
    _refresh_reports(root)
    return [_batch_summary(root, item) for item in SnapshotCatalog(root).batches(1, 100)["items"]]


def _batch_summary(root: Path, value: dict) -> BatchRun:
    summary = BatchRun.model_validate(value)
    if summary.status == "running":
        stops = AnalysisQueue(root).capture_stops(summary.id)
        summary.stop_requested = [value for value in ("DAHAU", "HIKVISION") if value in stops]
    return summary


@router.get("/library", response_model=BatchPage)
def batch_library(page: Annotated[int, Query(ge=1)] = 1,
                  page_size: Annotated[int, Query(ge=1, le=100)] = 6,
                  source: Literal["manual", "scheduled"] | None = None,
                  schedule: Annotated[str, Query(max_length=200)] = "",
                  status: Literal["running", "completed", "interrupted", "stopped"] | None = None,
                  from_date: date | None = None, to_date: date | None = None) -> BatchPage:
    if from_date and to_date and from_date > to_date:
        raise HTTPException(422, "Start date must not be after end date.")
    root = RecorderSettings().snapshot_dir
    _refresh_reports(root)
    result = SnapshotCatalog(root).batches(page, page_size, source or "", schedule, status or "", from_date, to_date)
    result["items"] = [_batch_summary(root, item) for item in result["items"]]
    return BatchPage(**result)


@router.get("/{batch_id}", response_model=BatchRun)
def batch_summary(batch_id: UUID) -> BatchRun:
    root = RecorderSettings().snapshot_dir
    _refresh_reports(root)
    return _batch_summary(root, SnapshotCatalog(root).batch(batch_id))


def _matching_snapshot_shops(search: str, *, include_numeric: bool = False) -> list[tuple[str, str]]:
    query = search.strip().casefold()
    if not query or (not include_numeric and query.isascii() and query.isdigit()):
        return []
    with closing(connect(DatabaseSettings())) as connection, closing(connection.cursor()) as cursor:
        rows = cursor.execute("SELECT shop_code, region, shop_name FROM dbo.cctv_config").fetchall()
    names: dict[tuple[str, str], set[str | None]] = {}
    for shop, region, name in rows:
        if shop and shop.strip() and region and region.strip():
            names.setdefault((shop.strip(), region.strip()), set()).add(name.strip() if name and name.strip() else None)
    return [key for key, values in names.items()
            if len(values) == 1 and (name := next(iter(values))) and query in name.casefold()]


@router.get("/{batch_id}/gallery", response_model=GalleryPage)
def batch_gallery(batch_id: UUID, page: Annotated[int, Query(ge=1)] = 1,
                  page_size: Annotated[int, Query(ge=1, le=100)] = 24,
                  search: Annotated[str, Query(max_length=100)] = "",
                  status: Literal["queued", "analyzing", "completed", "failed", "stopped", "not_analyzed", "flagged"] | None = None,
                  saved: bool = True) -> GalleryPage:
    root = RecorderSettings().snapshot_dir
    _refresh_reports(root)
    result = SnapshotCatalog(root).gallery(
        batch_id, page, page_size, search, status or "", saved, _matching_snapshot_shops(search),
    )
    return GalleryPage(**result, summary=AnalysisQueue(root).page(f"batch:{batch_id}", page_size=1).summary)


@router.get("/{batch_id}/items", response_model=ItemPage)
def batch_items(batch_id: UUID, page: Annotated[int, Query(ge=1)] = 1,
                page_size: Annotated[int, Query(ge=1, le=100)] = 20,
                status: Literal["", "issues", "pending", "capturing", "captured", "completed",
                                "failed", "skipped", "stopped", "interrupted"] = "",
                brand: Literal["", "DAHAU", "HIKVISION", "UNKNOWN"] = "",
                search: Annotated[str, Query(max_length=100)] = "",
                issue: CaptureIssue | None = None) -> ItemPage:
    root = RecorderSettings().snapshot_dir
    _refresh_reports(root)
    report = _read_report(root, batch_id)
    matches = report.items
    if status:
        matches = [item for item in matches if
                   (item.status in ("failed", "skipped") if status == "issues" else item.status == status)]
    if brand:
        matches = [item for item in matches if report.recorder_brands.get(item.recorder_index, "UNKNOWN") == brand]
    if issue is not None:
        matches = [item for item in matches if item.capture_issue == issue]
    term = search.strip().lower()
    if term:
        shops = set(_matching_snapshot_shops(search, include_numeric=True))
        matches = [item for item in matches if term in item.shop_code.lower()
                   or term in item.camera_name.lower() or str(item.channel) == term
                   or (item.shop_code.strip(), item.region.strip()) in shops]
    start = (page - 1) * page_size
    page_items = matches[start:start + page_size]
    indices = {item.recorder_index for item in page_items if item.channel > 0}
    keys = report.recorder_keys
    if indices - keys.keys():
        keys = _report_recorder_keys(report)
    page_keys = {index: keys[index] for index in indices if index in keys}
    excluded = ChannelExclusions(root).get_many(set(page_keys.values())) if page_keys else {}
    items = [item.model_copy(update={
        "can_exclude": (item.channel > 0 and item.recorder_index in page_keys
                        and item.capture_issue != "branch_ineligible"),
        "excluded": item.channel in excluded.get(page_keys.get(item.recorder_index, ""), {}),
    }) for item in page_items]
    return ItemPage(items=items, total=len(matches),
                    page=page, page_size=page_size)


def _report_recorder_keys(report: BatchReport) -> dict[int, str]:
    keys = dict(report.recorder_keys)
    unresolved = {item.recorder_index: item for item in report.items
                  if item.channel > 0 and item.recorder_index not in keys}
    if not unresolved:
        return keys
    rows = _eligible_recorders(include_missing_addresses=True)
    for index, item in unresolved.items():
        candidates = [row for row in rows
                      if (row[0] or "").strip() == item.shop_code and (row[1] or "").strip() == item.region]
        if len(candidates) != 1:
            continue
        shop, region, address, quantity = candidates[0][:4]
        if not isinstance(address, str) or not address.strip() or not isinstance(quantity, int):
            continue
        if not 1 <= item.channel <= quantity <= MAX_CHANNELS:
            continue
        try:
            keys[index] = recorder_key(shop.strip(), region.strip(), f"http://{_address(address)}")
        except RecorderError:
            continue
    return keys


@router.patch("/{batch_id}/items/{item_id}/exclusion", response_model=ChannelExclusionRequest)
def set_channel_exclusion(batch_id: UUID, item_id: UUID,
                          selection: ChannelExclusionRequest) -> ChannelExclusionRequest:
    root = RecorderSettings().snapshot_dir
    report = _read_report(root, batch_id)
    item = next((entry for entry in report.items if entry.id == item_id), None)
    if item is None:
        raise HTTPException(404, "Snapshot batch item not found.")
    key = _report_recorder_keys(report).get(item.recorder_index)
    if item.channel < 1 or key is None or item.capture_issue == "branch_ineligible":
        raise HTTPException(409, "A unique current recorder configuration is required to exclude this channel.")
    ChannelExclusions(root).set_skipped(key, item.channel, selection.skip)
    return selection


@router.get("/{batch_id}/report")
def batch_report(batch_id: UUID) -> Response:
    root = RecorderSettings().snapshot_dir
    _refresh_reports(root)
    report = _read_report(root, batch_id)
    return Response(content=report.model_dump_json(indent=2), media_type="application/json",
                    headers={"Cache-Control": "no-store"})


@router.get("/{batch_id}/items/{item_id}/evidence")
def batch_evidence(batch_id: UUID, item_id: UUID) -> FileResponse:
    root = RecorderSettings().snapshot_dir
    path = SnapshotCatalog(root).evidence(batch_id, item_id)
    return FileResponse(path, media_type="image/jpeg", filename=f"snapshot-{item_id}.jpeg",
                        content_disposition_type="inline",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/{batch_id}/items/{item_id}/thumbnail")
def batch_thumbnail(batch_id: UUID, item_id: UUID) -> FileResponse:
    root = RecorderSettings().snapshot_dir
    path = snapshot_thumbnail(SnapshotCatalog(root).evidence(batch_id, item_id))
    return FileResponse(path, media_type="image/webp",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
