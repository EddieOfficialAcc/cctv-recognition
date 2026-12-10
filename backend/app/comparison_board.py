import logging
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ValidationError
import pyodbc

from app.auth import require_user
from app.recorder import RecorderSettings
from app.recognition_models import RecognitionRecord
from app.snapshot_analysis import AnalysisInput, AnalysisQueue
from app.snapshot_analysis_api import queue_errors
from app.snapshot_batches import _matching_snapshot_shops, _read_report, _reports

logger = logging.getLogger(__name__)


class BoardCounts(BaseModel):
    total: int = 0
    analyzed: int = 0
    flagged: int = 0
    changed: int = 0
    not_assessed: int = 0
    no_baseline: int = 0
    analyzing: int = 0
    queued: int = 0
    analysis_failed: int = 0
    stopped: int = 0


class BoardBatch(BaseModel):
    id: UUID
    started_at: datetime
    finished_at: datetime | None
    status: Literal["running", "completed", "interrupted", "stopped"]
    schedule_name: str = ""
    total: int
    saved: int
    failed: int


class BoardCheck(BaseModel):
    category: Literal["signal", "scene", "timestamp"]
    status: Literal["pass", "flagged", "not_assessed"]
    explanation: str


class BoardItem(BaseModel):
    id: UUID
    shop_code: str
    region: Literal["Hong Kong", "Macau"]
    channel: int
    camera_name: str
    captured_at: datetime | None
    previous_captured_at: datetime | None
    has_previous: bool
    signal: Literal["pass", "flagged", "not_assessed"]
    scene: Literal["pass", "flagged", "not_assessed"]
    timestamp: Literal["pass", "flagged", "not_assessed"]
    outcome: Literal["flagged", "needs_review"]
    ticket_created: bool
    analyzer_version: str
    checks: list[BoardCheck]


class ComparisonBoard(BaseModel):
    batch: BoardBatch | None
    counts: BoardCounts
    items: list[BoardItem]
    total: int
    page: int
    page_size: int
    generated_at: datetime


router = APIRouter(
    prefix="/api/comparison-board",
    tags=["comparison board"],
    dependencies=[Depends(require_user), Depends(queue_errors)],
)


@router.get("", response_model=ComparisonBoard)
def get_comparison_board(
    response: Response,
    batch_id: UUID | None = None,
    view: Literal["changed", "flagged", "all"] = Query("changed", alias="filter"),
    checks: list[str] = Query(default=[]),
    search: str = Query("", max_length=100),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 30,
) -> ComparisonBoard:
    response.headers["Cache-Control"] = "no-store"
    requested_checks = []
    for check in checks:
        parts = check.split(":")
        if (len(parts) != 2 or parts[0] not in ("signal", "scene", "timestamp")
                or parts[1] not in ("pass", "flagged", "not_assessed")):
            raise HTTPException(status_code=422, detail="Invalid checks filter.")
        requested_checks.append((parts[0], parts[1]))
    root = RecorderSettings().snapshot_dir
    if batch_id is not None:
        report = _read_report(root, batch_id)
    else:
        report = max(_reports(root), key=lambda item: item.started_at, default=None)
    if report is None:
        return ComparisonBoard(
            batch=None, counts=BoardCounts(), items=[], total=0,
            page=page, page_size=page_size, generated_at=datetime.now(timezone.utc),
        )

    summary = report.summary()
    board_batch = BoardBatch(
        id=summary.id,
        started_at=summary.started_at,
        finished_at=summary.finished_at,
        status=summary.status,
        schedule_name=summary.schedule_name or "",
        total=summary.total,
        saved=summary.saved,
        failed=summary.failed,
    )
    counts = BoardCounts()
    items: list[BoardItem] = []
    with AnalysisQueue(root).connection() as db:
        rows = db.execute(
            "SELECT j.[status] AS status, j.[input] AS input, j.[result] AS result,"
            " c.captured_at AS previous_captured_at,"
            " CASE WHEN c.evidence IS NOT NULL THEN 1 ELSE 0 END AS has_previous,"
            " CASE WHEN r.support_ticket_created_at IS NOT NULL THEN 1 ELSE 0 END AS ticket_created"
            " FROM dbo.snapshot_jobs AS j LEFT JOIN dbo.snapshot_comparisons AS c ON c.job_id=j.id"
            " LEFT JOIN dbo.recognition_records AS r ON r.id=TRY_CONVERT(UNIQUEIDENTIFIER, j.id)"
            " WHERE j.[source]=?",
            (f"batch:{report.id}",),
        ).fetchall()

    for row in rows:
        counts.total += 1
        status = row["status"]
        if status in ("queued", "analyzing", "stopped", "failed"):
            setattr(counts, {"queued": "queued", "analyzing": "analyzing",
                             "stopped": "stopped", "failed": "analysis_failed"}[status],
                    getattr(counts, {"queued": "queued", "analyzing": "analyzing",
                                     "stopped": "stopped", "failed": "analysis_failed"}[status]) + 1)
            continue
        if status != "completed":
            continue
        counts.analyzed += 1
        try:
            record = RecognitionRecord.model_validate_json(row["result"])
            analysis = AnalysisInput.model_validate_json(row["input"])
        except ValidationError as error:
            counts.analysis_failed += 1
            logger.warning("Comparison board skipped corrupt completed job (%s).", type(error).__name__)
            continue
        statuses = {check.category: check.status for check in record.checks}
        signal = statuses.get("signal", "not_assessed")
        scene = statuses.get("scene", "not_assessed")
        timestamp = statuses.get("timestamp", "not_assessed")
        flagged = any(check.status == "flagged" for check in record.checks)
        has_previous = bool(row["has_previous"])
        previous_at = None
        if has_previous and row["previous_captured_at"]:
            try:
                previous_at = datetime.fromisoformat(row["previous_captured_at"])
            except ValueError:
                has_previous = False
        if flagged:
            counts.flagged += 1
        if scene == "flagged" and has_previous:
            counts.changed += 1
        if scene == "not_assessed":
            counts.not_assessed += 1
        if not has_previous:
            counts.no_baseline += 1
        items.append(BoardItem(
            id=record.id, shop_code=record.shop_code, region=record.region,
            channel=analysis.channel, camera_name=record.camera_name,
            captured_at=record.captured_at, previous_captured_at=previous_at,
            has_previous=has_previous, signal=signal, scene=scene, timestamp=timestamp,
            outcome="flagged" if flagged else "needs_review",
            ticket_created=bool(row["ticket_created"]),
            analyzer_version=record.analyzer_version,
            checks=[BoardCheck(**check.model_dump()) for check in record.checks],
        ))

    if view == "changed":
        filtered = [item for item in items if item.scene == "flagged" and item.has_previous]
    elif view == "flagged":
        filtered = [item for item in items if item.outcome == "flagged"]
    else:
        filtered = list(items)
    if requested_checks:
        filtered = [item for item in filtered
                    if any(getattr(item, category) == status for category, status in requested_checks)]
    term = search.strip().lower()
    if term:
        try:
            shops = set(_matching_snapshot_shops(search, include_numeric=True))
        except pyodbc.Error as error:
            logger.error("Comparison shop lookup failed (%s).", type(error).__name__)
            raise HTTPException(503, "Comparison shop lookup unavailable.") from None
        filtered = [
            item for item in filtered
            if term in item.shop_code.lower() or term in item.camera_name.lower()
            or str(item.channel) == term
            or (item.shop_code.strip(), item.region.strip()) in shops
        ]

    filtered.sort(key=lambda item: (item.shop_code, item.region, item.channel, str(item.id)))
    total = len(filtered)
    start = (page - 1) * page_size
    return ComparisonBoard(
        batch=board_batch, counts=counts, items=filtered[start:start + page_size],
        total=total, page=page, page_size=page_size, generated_at=datetime.now(timezone.utc),
    )
