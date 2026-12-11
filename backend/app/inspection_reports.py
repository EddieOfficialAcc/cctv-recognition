from contextlib import closing
from datetime import date, datetime
import logging
import re
from typing import Literal
from uuid import UUID

import pyodbc
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ValidationError, computed_field

from app.auth import require_user
from app.database import DatabaseSettings, connect
from app.operational_branches import BRANCH_SKIPPED

logger = logging.getLogger(__name__)

CaptureStatus = Literal[
    "saved", "unavailable", "not_attempted", "pending", "capturing", "stopped", "interrupted", "unknown",
]
CaptureIssue = Literal[
    "none", "network", "authentication", "authentication_blocked", "endpoint", "request",
    "invalid_image", "storage", "configuration", "excluded", "branch_ineligible", "rtsp", "unknown",
]

_AUTHENTICATION_BLOCKED = "Not attempted: recorder authentication failed on a previous channel."
_CAPTURE_MESSAGES: dict[str, CaptureIssue] = {
    "Recorder request failed or timed out.": "network",
    "Recorder request timed out.": "network",
    "Recorder authentication failed or digest is unsupported.": "authentication",
    "Recorder authentication failed.": "authentication",
    "RTSP stream could not be opened.": "rtsp",
    "RTSP stream opened but returned no video frame.": "rtsp",
    "RTSP video frame could not be encoded.": "rtsp",
    "RTSP capture failed. Check stream access and backend FFmpeg support.": "rtsp",
    _AUTHENTICATION_BLOCKED: "authentication_blocked",
    "Recorder response exceeded the size limit.": "invalid_image",
    "Upload a non-empty image up to 10 MB.": "invalid_image",
    "Only JPEG, PNG and WebP screenshots are supported.": "invalid_image",
    "Screenshot resolution must not exceed 20 megapixels.": "invalid_image",
    "Upload a single screenshot, not an animated image.": "invalid_image",
    "The screenshot is corrupt or cannot be decoded safely.": "invalid_image",
    "Could not check snapshot storage capacity.": "storage",
    "Could not write snapshot to the local archive.": "storage",
}


def database_errors():
    try:
        yield
    except (pyodbc.Error, ValidationError) as error:
        logger.error("Inspection report database operation failed (%s).", type(error).__name__)
        raise HTTPException(503, "Inspection report storage unavailable.") from None


class Run(BaseModel):
    run_date: date
    status: str
    started_at: datetime | None
    finished_at: datetime | None
    total: int
    completed: int
    failed: int
    skipped: int
    interrupted: int
    saved: int


class Item(BaseModel):
    id: UUID
    recorder_index: int
    shop_code: str
    channel: int
    camera_name: str
    region: str
    status: str
    capture_source: Literal["snapshot_api", "rtsp"] | None = None
    capture_stream: Literal["main", "sub"] | None = None
    coverage_method: str
    message: str
    captured_at: datetime | None
    has_evidence: bool
    has_record: bool
    excluded: bool = False
    can_exclude: bool = False

    @computed_field
    @property
    def capture_status(self) -> CaptureStatus:
        # Historical item.status can include analysis failures after a successful capture.
        if self.has_evidence:
            return "saved"
        if self.status == "skipped" or (self.status == "failed" and self.message == _AUTHENTICATION_BLOCKED):
            return "not_attempted"
        if self.status == "failed":
            return "unavailable"
        if self.status in ("pending", "capturing", "stopped", "interrupted"):
            return self.status
        return "unknown"

    @computed_field
    @property
    def capture_issue(self) -> CaptureIssue:
        if self.has_evidence or self.status in ("pending", "capturing", "stopped", "interrupted"):
            return "none"
        if self.status == "skipped":
            if self.message == BRANCH_SKIPPED:
                return "branch_ineligible"
            if self.coverage_method == "none":
                return "configuration"
            if self.coverage_method == "excluded":
                return "excluded"
        # Match only known recorder messages; do not guess causes from arbitrary historical text.
        known = _CAPTURE_MESSAGES.get(self.message)
        if known is not None:
            return known
        http_error = re.fullmatch(r"Recorder returned HTTP (\d{3})(?: for the configured channel)?\.", self.message)
        if http_error:
            code = int(http_error[1])
            if code == 401:
                return "authentication"
            return "endpoint" if code in (400, 404, 405, 501) else "request"
        return "unknown"


class ItemPage(BaseModel):
    items: list[Item]
    total: int
    page: int
    page_size: int


router = APIRouter(prefix="/api/inspection-runs", tags=["inspection runs"],
                   dependencies=[Depends(require_user), Depends(database_errors)])


@router.get("/items/{item_id}/evidence")
def item_evidence(item_id: UUID) -> Response:
    with closing(connect(DatabaseSettings())) as connection, closing(connection.cursor()) as cursor:
        row = cursor.execute("SELECT evidence FROM dbo.inspection_run_items WHERE id=?", str(item_id)).fetchone()
    if row is None or row[0] is None:
        raise HTTPException(404, "Inspection evidence not found.")
    return Response(content=bytes(row[0]), media_type="image/jpeg",
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
