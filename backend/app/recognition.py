from datetime import datetime
import logging
from typing import Annotated, Literal
from uuid import UUID

import pyodbc
from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.responses import Response
from pydantic import ValidationError

from app.auth import require_superuser, require_user
from app import recognition_repository as repository
from app.recognition_models import (
    RecognitionPage, RecognitionRecord, Region, ReviewHistoryPage, ReviewStatus, ReviewUpdate, VerificationEvidence,
)
from app.recorder import RecorderSettings
from app.snapshot_analysis import AnalysisQueue, QueueError
from app.snapshot_batches import delete_all_records

logger = logging.getLogger(__name__)


def database_errors():
    try:
        yield
    except (pyodbc.Error, ValidationError, QueueError) as error:
        logger.error("Recognition database operation failed (%s).", type(error).__name__)
        raise HTTPException(
            status_code=503,
            detail="Recognition storage unavailable. Check database configuration and schema setup.",
        ) from None


router = APIRouter(
    prefix="/api/recognitions", tags=["recognitions"], dependencies=[Depends(require_user), Depends(database_errors)],
)


@router.get("", response_model=RecognitionPage)
def recognition_list(
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    search: Annotated[str, Query(max_length=100)] = "",
    outcome: Literal["flagged", "needs_review"] | None = None,
    review_status: ReviewStatus | None = None,
    region: Region | None = None,
) -> RecognitionPage:
    return repository.list_records(page, page_size, search.strip(), outcome, review_status, region)


@router.delete("", dependencies=[Depends(require_superuser)])
def delete_all_recognitions() -> dict[str, int]:
    return {"deleted": delete_all_records(RecorderSettings().snapshot_dir)}


@router.delete("/{record_id}", dependencies=[Depends(require_superuser)])
def delete_recognition(record_id: UUID) -> dict[str, int]:
    deleted = AnalysisQueue(RecorderSettings().snapshot_dir).delete_records(record_id)
    if not deleted:
        raise HTTPException(404, "Recognition record not found.")
    return {"deleted": deleted}


@router.get("/{record_id}", response_model=RecognitionRecord)
def recognition_detail(record_id: UUID) -> RecognitionRecord:
    record = repository.get_record(record_id)
    if record is None:
        raise HTTPException(404, "Recognition record not found.")
    return record


@router.get("/{record_id}/evidence")
def recognition_evidence(record_id: UUID) -> Response:
    evidence = repository.get_evidence(record_id)
    if evidence is None:
        raise HTTPException(404, "Recognition evidence not found.")
    return Response(
        content=evidence, media_type="image/jpeg",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/{record_id}/comparison")
def recognition_comparison(record_id: UUID) -> dict[str, datetime]:
    if repository.get_record(record_id) is None:
        raise HTTPException(404, "Recognition record not found.")
    comparison = AnalysisQueue(RecorderSettings().snapshot_dir).comparison(record_id)
    if comparison is None:
        raise HTTPException(404, "Previous comparison not found.")
    return {"captured_at": comparison[0]}


@router.get("/{record_id}/verification", response_model=VerificationEvidence)
def recognition_verification(record_id: UUID, response: Response) -> VerificationEvidence:
    response.headers["Cache-Control"] = "no-store"
    if repository.get_record(record_id) is None:
        raise HTTPException(404, "Recognition record not found.")
    evidence = AnalysisQueue(RecorderSettings().snapshot_dir).verification(record_id)
    if evidence is None:
        raise HTTPException(404, "Dual verification evidence not found.")
    return evidence


@router.get("/{record_id}/comparison/evidence")
def recognition_comparison_evidence(record_id: UUID) -> Response:
    if repository.get_record(record_id) is None:
        raise HTTPException(404, "Recognition record not found.")
    comparison = AnalysisQueue(RecorderSettings().snapshot_dir).comparison(record_id)
    if comparison is None:
        raise HTTPException(404, "Previous comparison not found.")
    return Response(
        content=comparison[1], media_type="image/jpeg",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/{record_id}/burst")
def recognition_burst_info(record_id: UUID) -> dict[str, int | float]:
    result = repository.get_burst_info(record_id)
    if result is None:
        raise HTTPException(404, "Burst evidence not found.")
    count, duration = result
    return {"frame_count": count, "duration_seconds": duration}


@router.get("/{record_id}/burst/{frame_index}")
def recognition_burst_frame(record_id: UUID, frame_index: Annotated[int, Path(ge=1, le=9)]) -> Response:
    evidence = repository.get_burst_frame(record_id, frame_index)
    if evidence is None:
        raise HTTPException(404, "Burst frame not found.")
    return Response(
        content=evidence, media_type="image/jpeg",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/{record_id}/review-history", response_model=ReviewHistoryPage)
def recognition_review_history(
    record_id: UUID, response: Response,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ReviewHistoryPage:
    response.headers["Cache-Control"] = "no-store"
    history = repository.list_review_history(record_id, page, page_size)
    if history is None:
        raise HTTPException(404, "Recognition record not found.")
    return history


@router.patch("/{record_id}/review", response_model=RecognitionRecord)
def recognition_review(
    record_id: UUID, update: ReviewUpdate, username: str = Depends(require_user),
) -> RecognitionRecord:
    record = repository.update_review(record_id, update, username)
    if record is None:
        raise HTTPException(404, "Recognition record not found.")
    return record
