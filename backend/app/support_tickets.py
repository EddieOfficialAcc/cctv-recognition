import json
import logging
from pathlib import Path
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID, uuid4

import pyodbc
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app import recognition_repository
from app.auth import require_user
from app.recognition import database_errors
from app.recorder import RecorderSettings
from app.snapshot_analysis import AnalysisQueue

logger = logging.getLogger(__name__)

TicketName = Literal["CCTV無訊號", "CCTV畫面閃爍", "CCTV畫面黑屏"]
Department = Literal["PRJ", "ITD", "LPD"]


class SupportTicketSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SUPPORT_TICKET_", env_file=Path(__file__).resolve().parents[1] / ".env",
        extra="ignore",
    )
    url: str = "http://192.168.1.198:8082/api/support-ticket/upsert-ticket"
    token: SecretStr = SecretStr("")


class SupportTicketRequest(BaseModel):
    name: TicketName
    description: str = Field(min_length=1, max_length=4000)
    department: Department
    related_departments: list[Department] = Field(default_factory=list, max_length=2)

    @field_validator("description")
    @classmethod
    def description_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Description is required.")
        return value

    @model_validator(mode="after")
    def distinct_departments(self):
        if self.department in self.related_departments or len(set(self.related_departments)) != len(self.related_departments):
            raise ValueError("Related departments must be distinct from the responsible department.")
        return self


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


router = APIRouter(
    prefix="/api/support-tickets", tags=["support tickets"],
    dependencies=[Depends(require_user), Depends(database_errors)],
)


@router.post("/{record_id}")
def create_support_ticket(record_id: UUID, ticket: SupportTicketRequest) -> dict[str, bool]:
    settings = SupportTicketSettings()
    token = settings.token.get_secret_value().strip()
    if not token:
        raise HTTPException(503, "Support ticket integration is not configured.")
    record = recognition_repository.get_record(record_id)
    if record is None:
        raise HTTPException(404, "Recognition record not found.")
    if not any(check.status == "flagged" for check in record.checks):
        raise HTTPException(422, "Only flagged inspection results can be submitted.")
    if not recognition_repository.check_support_ticket_storage(record_id):
        raise HTTPException(404, "Recognition record not found.")
    evidence = recognition_repository.get_evidence(record_id)
    if not evidence:
        raise HTTPException(404, "Recognition evidence not found.")
    previous = AnalysisQueue(RecorderSettings().snapshot_dir).comparison(record_id)
    attachments = []
    if previous is not None:
        attachments.append(("previous", previous[1]))
    attachments.append(("latest", evidence))

    data = {
        "type": "apply", "name": ticket.name, "qty": 1, "shopCode": record.shop_code,
        "description": ticket.description, "department": ticket.department,
        "related_departments": ticket.related_departments,
    }
    boundary = uuid4().hex
    parts = [(
        f'--{boundary}\r\nContent-Disposition: form-data; name="data"\r\n'
        'Content-Type: application/json; charset=utf-8\r\n\r\n'
    ).encode() + json.dumps(data, ensure_ascii=False).encode("utf-8") + b"\r\n"]
    for role, image in attachments:
        parts.append((
            f'--{boundary}\r\nContent-Disposition: form-data; name="files.attachments"; '
            f'filename="inspection-{record_id}-{role}.jpg"\r\nContent-Type: image/jpeg\r\n\r\n'
        ).encode() + image + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    body = b"".join(parts)
    request = Request(settings.url, data=body, method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": f"multipart/form-data; boundary={boundary}",
    })
    try:
        with build_opener(NoRedirect()).open(request, timeout=30) as response:
            response_body = response.read(1024 * 1024 + 1)
            if len(response_body) > 1024 * 1024:
                raise ValueError("Response too large")
            # The platform confirms creation via HTTP success, not a fixed JSON response shape.
            if response_body.strip():
                if response.headers.get_content_type() == "text/html":
                    raise ValueError("Unexpected HTML response")
                try:
                    result = json.loads(response_body)
                except json.JSONDecodeError:
                    if response.headers.get_content_type() == "application/json":
                        raise
                else:
                    if result is False or (isinstance(result, dict) and (
                        result.get("error") or result.get("success") is False
                    )):
                        raise ValueError("Ticket platform reported failure")
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as error:
        logger.warning("Support ticket request failed or was unconfirmed (%s).", type(error).__name__)
        raise HTTPException(502, "Support ticket submission could not be confirmed.") from None
    try:
        updated = recognition_repository.mark_support_ticket_created(record_id)
    except (pyodbc.Error, ValidationError, OSError) as error:
        logger.error("Support ticket was created but its status could not be saved (%s).", type(error).__name__)
        raise HTTPException(503, "Support ticket was created, but its status could not be saved. Do not retry submission.") from None
    if not updated:
        logger.error("Support ticket was created but recognition record %s no longer exists.", record_id)
        raise HTTPException(503, "Support ticket was created, but its status could not be saved. Do not retry submission.")
    return {"created": True}
