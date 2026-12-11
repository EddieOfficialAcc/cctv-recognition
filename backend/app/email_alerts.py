"""Batch completion emails and their shared recipient list."""
from datetime import datetime
from email.message import EmailMessage
import json
import logging
from pathlib import Path
import re
import smtplib
import ssl
from threading import Event, Thread
import time

import pyodbc
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.archive_database import archive_connection
from app.auth import require_superuser
from app.inspection_reports import Item
from app.recognition_models import RecognitionRecord
from app.scheduled_inspection import HONG_KONG

logger = logging.getLogger(__name__)
MANDATORY_RECIPIENT = "edmondxia@bestmart360.com"
EMAIL_PATTERN = re.compile(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+\Z")


class SMTPSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SMTP_", env_file=Path(__file__).resolve().parents[1] / ".env",
        extra="ignore", hide_input_in_errors=True,
    )
    host: str = "smtp.office365.com"
    port: int = Field(default=587, ge=1, le=65535)
    username: str = ""
    password: SecretStr = SecretStr("")

    @property
    def configured(self) -> bool:
        return bool(self.host.strip() and self.username.strip() and self.password.get_secret_value())


class Recipient(BaseModel):
    model_config = ConfigDict(extra="forbid")
    address: str = Field(max_length=254)

    @field_validator("address")
    @classmethod
    def validate_address(cls, value: str) -> str:
        value = value.strip().lower()
        local = value.split("@")[0]
        if (not EMAIL_PATTERN.fullmatch(value) or ".." in value or len(local) > 64
                or local.startswith(".") or local.endswith(".")):
            raise ValueError("Enter a valid email address.")
        return value


router = APIRouter(prefix="/api/email-alerts", tags=["email alerts"],
                   dependencies=[Depends(require_superuser)])


@router.get("")
def get_alerts(response: Response):
    response.headers["Cache-Control"] = "no-store"
    try:
        with archive_connection() as db:
            addresses = [row[0] for row in db.execute("SELECT address FROM dbo.email_alert_recipients ORDER BY address")]
            pending = db.execute("SELECT COUNT(*) FROM dbo.email_alert_batches WHERE sent=0").fetchone()[0]
            failures = db.execute("SELECT COUNT(*) FROM dbo.email_alert_batches WHERE sent=0 AND last_error<>''").fetchone()[0]
        return {"recipients": sorted(set(addresses) | {MANDATORY_RECIPIENT}),
                "mandatory": MANDATORY_RECIPIENT, "configured": SMTPSettings().configured,
                "pending": pending, "failed": failures}
    except (pyodbc.Error, ValidationError) as error:
        logger.error("Email alert settings unavailable (%s).", type(error).__name__)
        raise HTTPException(503, "Email alert settings unavailable.") from None


@router.post("/recipients")
def add_recipient(recipient: Recipient):
    try:
        with archive_connection() as db:
            db.lock("cctv_email_recipients")
            if recipient.address != MANDATORY_RECIPIENT:
                db.execute("IF NOT EXISTS (SELECT 1 FROM dbo.email_alert_recipients WHERE address=?) "
                           "INSERT INTO dbo.email_alert_recipients(address) VALUES(?)",
                           (recipient.address, recipient.address))
        return {"ok": True}
    except pyodbc.Error as error:
        logger.error("Email recipient update failed (%s).", type(error).__name__)
        raise HTTPException(503, "Email recipient storage unavailable.") from None


@router.delete("/recipients")
def delete_recipient(address: str):
    try:
        normalized = Recipient(address=address).address
    except ValidationError:
        raise HTTPException(422, "Enter a valid email address.") from None
    if normalized == MANDATORY_RECIPIENT:
        raise HTTPException(403, "The mandatory recipient cannot be removed.")
    try:
        with archive_connection() as db:
            db.lock("cctv_email_recipients")
            db.execute("DELETE FROM dbo.email_alert_recipients WHERE address=?", (normalized,))
        return {"ok": True}
    except pyodbc.Error as error:
        logger.error("Email recipient update failed (%s).", type(error).__name__)
        raise HTTPException(503, "Email recipient storage unavailable.") from None


def explain_check(explanation: str) -> str:
    try:
        value = json.loads(explanation)
    except json.JSONDecodeError:
        return explanation
    if not isinstance(value, dict):
        return explanation
    if isinstance(value.get("en"), str):
        return value["en"]
    reasons = {
        "agreed": "Both models agree; review the evidence.",
        "disagreement": "The models disagree; manual review is required.",
        "timestamp_disagreement": "The models read different timestamps; verify manually.",
        "incomplete": "The models could not confirm this check; manual review is required.",
        "unavailable": "A model review is unavailable; manual review is required.",
        "missing": "Timestamp not found; verify manually.",
        "unreadable": "Timestamp unreadable; verify manually.",
        "ambiguous": "Timestamp ambiguous; verify manually.",
        "invalid": "Timestamp reading invalid; verify manually.",
        "capture_missing": "Capture time unavailable for comparison.",
        "boundary": "Timestamp comparison is near the threshold; verify manually.",
        "outside": "Timestamp comparison is outside the threshold; verify manually.",
        "within": "Timestamp comparison is within the threshold.",
        "comparison_disagreement": "Timestamp comparison disagrees; verify manually.",
        "readable": "Timestamp is clear; clock difference is informational.",
    }
    reason = value.get("reason")
    return reasons.get(reason, explanation) if isinstance(reason, str) else explanation


def build_message(summary: dict, rows, recipient: str, sender: str) -> EmailMessage:
    started = datetime.fromisoformat(summary["started_at"]).astimezone(HONG_KONG)
    batch = summary["id"]
    lines = [
        f"Batch: {batch}", f"Date: {started:%Y-%m-%d %H:%M} HKT",
        f"Type: {summary['schedule_name'] or 'Manual'}", f"Capture status: {summary['status']}",
        f"Channels: {summary['total']}; saved: {summary['saved']}; failed: {summary['failed']}; "
        f"skipped: {summary['skipped']}; interrupted: {summary['interrupted']}; stopped: {summary['stopped']}.",
    ]
    if summary.get("error"):
        lines.append(f"Batch error: {summary['error']}")
    if summary.get("analysis_error"):
        lines.append(f"AI enqueue error: {summary['analysis_error']}")
    problems = []
    counts = {"completed": 0, "failed": 0, "stopped": 0}
    unreviewed = 0
    for row in rows:
        item = Item.model_validate_json(row["item"])
        status = row["job_status"]
        details = []
        if not item.has_evidence and item.status in ("failed", "skipped", "interrupted", "stopped"):
            details.append(f"Capture {item.status}: {item.message}")
        if item.has_evidence and status is None:
            unreviewed += 1
        if status in counts:
            counts[status] += 1
        if status in ("failed", "stopped"):
            details.append(f"AI {status}: {row['job_message']}")
        elif status == "completed":
            record = RecognitionRecord.model_validate_json(row["result"])
            details.extend(f"{check.category} ({check.status}): {explain_check(check.explanation)}"
                           for check in record.checks if check.status != "pass")
            if record.verification is not None:
                details.extend(
                    f"{review.provider} model {check.category} ({check.status}): {explain_check(check.explanation)}"
                    for review in record.verification.reviews for check in review.checks if check.status == "flagged"
                )
        if details:
            problems.append(f"- {item.shop_code} ({item.region}), recorder {item.recorder_index}, "
                            f"channel {item.channel}, {item.camera_name}: " + "; ".join(details))
    lines.extend([f"AI reviews: {counts['completed']} completed, {counts['failed']} failed, "
                  f"{counts['stopped']} stopped; {unreviewed} saved channels were not reviewed.",
                  "", "Problematic channels and incomplete reviews:"])
    lines.extend(problems or ["None reported."])
    message = EmailMessage()
    message["Subject"] = f"RetailVision Camera Inspection Summary - {started:%Y-%m-%d} - Batch {batch}"
    message["From"] = sender
    message["To"] = recipient
    message.set_content("\n".join(lines))
    return message


def send_message(settings: SMTPSettings, message: EmailMessage) -> None:
    with smtplib.SMTP(settings.host, settings.port, timeout=20) as smtp:
        smtp.ehlo()
        smtp.starttls(context=ssl.create_default_context())
        smtp.ehlo()
        smtp.login(settings.username, settings.password.get_secret_value())
        refused = smtp.send_message(message)
        if refused:
            raise smtplib.SMTPRecipientsRefused(refused)


def deliver_one(settings: SMTPSettings, stopped: Event | None = None) -> bool:
    """Deliver one ready batch; transaction lock serializes backend instances."""
    with archive_connection() as db:
        if not db.try_lock("cctv_email_alert_worker"):
            return False
        row = db.execute(
            "SELECT TOP (1) a.batch_id, b.summary FROM dbo.email_alert_batches a "
            "JOIN dbo.snapshot_batches b ON b.id=a.batch_id "
            "WHERE a.sent=0 AND a.available<=? AND b.status<>'running' "
            "AND NOT EXISTS (SELECT 1 FROM dbo.snapshot_jobs j WHERE j.source='batch:'+a.batch_id "
            "AND j.status IN ('queued','analyzing')) ORDER BY b.started, b.id", (time.time(),),
        ).fetchone()
        if row is None:
            return False
        identifier = row["batch_id"]
        if not settings.configured:
            db.execute("UPDATE dbo.email_alert_batches SET available=?, last_error=? WHERE batch_id=?",
                       (time.time() + 300, "SMTP is not configured.", identifier))
            logger.error("Email alert for batch %s is pending: SMTP is not configured.", identifier)
            return True
        recipients = {MANDATORY_RECIPIENT}
        recipients.update(row[0] for row in db.execute("SELECT address FROM dbo.email_alert_recipients"))
        delivered = {row[0] for row in db.execute(
            "SELECT address FROM dbo.email_alert_deliveries WHERE batch_id=?", (identifier,))}
        rows = db.execute(
            "SELECT i.item, j.status AS job_status, j.message AS job_message, j.result "
            "FROM dbo.snapshot_items i LEFT JOIN dbo.snapshot_jobs j "
            "ON j.id=i.id AND j.source='batch:'+i.batch_id WHERE i.batch_id=? "
            "ORDER BY i.shop, i.region, i.recorder, i.channel", (identifier,),
        ).fetchall()
        failed = False
        remaining = sorted(recipients - delivered)
        if remaining:
            try:
                message = build_message(json.loads(row["summary"]), rows, remaining[0], settings.username)
            except (ValueError, ValidationError, KeyError, TypeError) as error:
                logger.error("Email alert content failed for batch %s (%s).", identifier, type(error).__name__)
                db.execute("UPDATE dbo.email_alert_batches SET available=?, last_error=? WHERE batch_id=?",
                           (time.time() + 300, "Email content could not be generated.", identifier))
                return True
        interrupted = False
        for address in remaining:
            if stopped is not None and stopped.is_set():
                interrupted = True
                break
            message.replace_header("To", address)
            try:
                send_message(settings, message)
            except (OSError, smtplib.SMTPException, ssl.SSLError, ValueError) as error:
                logger.error("Email alert delivery failed for batch %s (%s).", identifier, type(error).__name__)
                failed = True
                continue
            db.execute("INSERT INTO dbo.email_alert_deliveries(batch_id,address) VALUES(?,?)",
                       (identifier, address))
        db.execute("UPDATE dbo.email_alert_batches SET sent=?, available=?, last_error=? WHERE batch_id=?",
                   (not failed and not interrupted, time.time() + 300 if failed else 0,
                    "SMTP delivery failed; retry pending." if failed else "", identifier))
        return True


class EmailAlertWorker:
    def __init__(self):
        self.stopped = Event()
        self.thread = Thread(target=self.run, name="email-alerts", daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stopped.set()
        self.thread.join()

    def run(self):
        while not self.stopped.is_set():
            try:
                if deliver_one(SMTPSettings(), self.stopped):
                    continue
            except (pyodbc.Error, ValidationError, ValueError, KeyError) as error:
                logger.error("Email alert worker failed (%s).", type(error).__name__)
            self.stopped.wait(10)
