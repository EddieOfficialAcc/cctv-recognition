from contextlib import closing
from datetime import date, datetime
import logging
from uuid import UUID

import pyodbc
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ValidationError

from app.auth import require_user
from app.database import DatabaseSettings, connect

logger = logging.getLogger(__name__)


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
    coverage_method: str
    message: str
    captured_at: datetime | None
    has_evidence: bool
    has_record: bool
    excluded: bool = False
    can_exclude: bool = False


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
