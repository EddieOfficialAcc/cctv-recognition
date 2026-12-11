"""Batch completion emails and their shared recipient list."""
from datetime import datetime
from email.message import EmailMessage
from html import escape
from io import BytesIO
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
from PIL import Image

from app.archive_database import archive_connection
from app.auth import require_superuser
from app.inspection_reports import Item
from app.inspection import MAX_UPLOAD_BYTES, _decode_screenshot
from app.recorder import RecorderSettings
from app.recognition_models import RecognitionRecord
from app.scheduled_inspection import HONG_KONG

logger = logging.getLogger(__name__)
MANDATORY_RECIPIENT = "edmondxia@bestmart360.com"
EMAIL_PATTERN = re.compile(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+\Z")
MAX_EMAIL_IMAGES = 20
MAX_EMAIL_IMAGE_BYTES = 100_000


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


def email_snapshot(root: Path, batch: str, relative: str) -> bytes:
    directory = (root / "batches" / batch).resolve()
    directory.relative_to(root.resolve())
    path = (root / relative).resolve()
    path.relative_to(directory)
    if path.suffix.lower() not in (".jpeg", ".jpg"):
        raise ValueError("Email evidence must be an archived JPEG snapshot.")
    with path.open("rb") as source:
        content = source.read(MAX_UPLOAD_BYTES + 1)
    with _decode_screenshot(content) as image:
        image.thumbnail((800, 450), Image.Resampling.LANCZOS)
        output = BytesIO()
        image.save(output, format="JPEG", quality=75)
        if output.tell() > MAX_EMAIL_IMAGE_BYTES:
            output = BytesIO()
            image.save(output, format="JPEG", quality=45)
        if output.tell() > MAX_EMAIL_IMAGE_BYTES:
            raise ValueError("Email snapshot exceeds the preview size limit.")
        return output.getvalue()


def build_message(summary: dict, rows, recipient: str, sender: str, *, root: Path | None = None) -> EmailMessage:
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
    finished = (f"{datetime.fromisoformat(summary['finished_at']).astimezone(HONG_KONG):%Y-%m-%d %H:%M} HKT"
                if summary.get("finished_at") else "Not recorded")
    lines.append(f"Finished: {finished}")
    problems = []
    cards = []
    images = []
    image_attempts = 0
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
            shop_name = row.get("shop_name")
            shop = f"{item.shop_code} - {shop_name}" if shop_name else item.shop_code
            problems.append(f"- {shop} ({item.region}), recorder {item.recorder_index}, "
                            f"channel {item.channel}, {item.camera_name}: " + "; ".join(details))
            snapshot_note = "No snapshot was captured for this channel."
            snapshot_html = ""
            if item.has_evidence:
                snapshot_note = "Snapshot unavailable; open the batch in RetailVision."
                if root is not None and row.get("path"):
                    if image_attempts >= MAX_EMAIL_IMAGES:
                        snapshot_note = "Snapshot omitted to keep the email size bounded; open the batch in RetailVision."
                    else:
                        image_attempts += 1
                        try:
                            image = email_snapshot(root, batch, row["path"])
                        except (OSError, ValueError) as error:
                            logger.warning("Email snapshot unavailable for batch %s item %s (%s).",
                                           batch, item.id, type(error).__name__)
                        else:
                            cid = f"snapshot-{item.id}@retailvision"
                            images.append((cid, image, f"channel-{item.channel}.jpg"))
                            snapshot_note = "Snapshot included in the HTML email."
                            snapshot_html = (
                                f'<img src="cid:{cid}" alt="{escape(shop)} - channel {item.channel}" '
                                'width="640" style="display:block;width:100%;max-width:640px;height:auto;'
                                'border:1px solid #dfe6ee;border-radius:6px;margin-top:14px">'
                            )
            problems.append(f"  {snapshot_note}")
            captured = (f"Captured {item.captured_at.astimezone(HONG_KONG):%Y-%m-%d %H:%M:%S} HKT"
                        if item.captured_at else "Capture time unavailable")
            cards.append(
                '<tr><td style="padding:20px 24px;border-top:1px solid #dfe6ee">'
                f'<h3 style="margin:0 0 6px;font-size:16px;color:#233348">{escape(shop)}</h3>'
                f'<p style="margin:0 0 8px;color:#596d84;font-size:12px">{escape(item.region)}'
                f' &middot; Recorder {item.recorder_index} &middot; Channel {item.channel}'
                f' &middot; {escape(item.camera_name)}</p>'
                f'<p style="margin:0 0 12px;font-size:12px;color:#596d84">{escape(captured)}</p>'
                '<ul style="margin:0;padding-left:20px;color:#344b61">'
                + "".join(f'<li style="margin:6px 0">{escape(detail)}</li>' for detail in details)
                + '</ul>' + snapshot_html
                + (f'<p style="margin:12px 0 0;color:#596d84;font-size:12px">{escape(snapshot_note)}</p>'
                   if not snapshot_html else "")
                + '</td></tr>'
            )
    lines.extend([f"AI reviews: {counts['completed']} completed, {counts['failed']} failed, "
                  f"{counts['stopped']} stopped; {unreviewed} saved channels were not reviewed.",
                  f"Problem channels: {len(cards)}.",
                  "", "Problematic channels and incomplete reviews:"])
    lines.extend(problems or ["None reported."])
    message = EmailMessage()
    message["Subject"] = f"RetailVision Camera Inspection Summary - {started:%Y-%m-%d} - Batch {batch}"
    message["From"] = sender
    message["To"] = recipient
    message.set_content("\n".join(lines))
    metadata = [
        ("Batch", batch), ("Date", f"{started:%Y-%m-%d %H:%M} HKT"),
        ("Type", summary["schedule_name"] or "Manual"), ("Capture status", summary["status"]),
        ("Finished", finished),
    ]
    metrics = [
        ("Channels", summary["total"]), ("Saved", summary["saved"]),
        ("Capture failed", summary["failed"]), ("Skipped", summary["skipped"]),
        ("Interrupted", summary["interrupted"]), ("Stopped", summary["stopped"]),
        ("AI completed", counts["completed"]), ("AI failed", counts["failed"]),
        ("AI stopped", counts["stopped"]), ("Not reviewed", unreviewed),
        ("Problem channels", len(cards)),
    ]
    warnings = "".join(
        f'<p style="padding:12px;background:#fff1ed;color:#963c28">{escape(label)}: {escape(summary[key])}</p>'
        for label, key in (("Batch error", "error"), ("AI enqueue error", "analysis_error")) if summary.get(key)
    )
    html = (
        '<!DOCTYPE html><html><body style="margin:0;padding:20px;background:#f4f6f8;'
        'font-family:Arial,sans-serif;font-size:14px;line-height:1.6;color:#233348">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" '
        'style="max-width:720px;margin:0 auto;background:#ffffff;border:1px solid #dfe6ee">'
        '<tr><td style="padding:24px;background:#8c2036;color:#ffffff">'
        '<p style="margin:0;font-size:12px;letter-spacing:2px">RETAILVISION</p>'
        '<h1 style="margin:6px 0 0;font-size:24px;color:#ffffff">Camera inspection summary</h1></td></tr>'
        '<tr><td style="padding:24px"><table role="presentation" width="100%" cellspacing="0" cellpadding="0">'
        + "".join(
            f'<tr><td style="padding:4px 12px 4px 0;color:#596d84;vertical-align:top">{escape(label)}</td>'
            f'<td style="padding:4px 0;word-break:break-all">{escape(str(value))}</td></tr>'
            for label, value in metadata
        )
        + '</table><h2 style="margin:20px 0 10px;font-size:17px">Batch overview</h2>'
        '<table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse">'
        '<tr><th scope="col" align="left" style="padding:8px;background:#f0f3f7">Measure</th>'
        '<th scope="col" align="right" style="padding:8px;background:#f0f3f7">Channels</th></tr>'
        + "".join(
            f'<tr><td style="padding:6px 8px;border-bottom:1px solid #e8edf2">{escape(label)}</td>'
            f'<td align="right" style="padding:6px 8px;border-bottom:1px solid #e8edf2;font-weight:bold">{value}</td></tr>'
            for label, value in metrics
        )
        + '</table>' + warnings
        + '<h2 style="margin:24px 0 0;font-size:17px">Problematic channels and incomplete reviews</h2>'
        '<p style="margin:6px 0 0;font-size:12px;color:#596d84">AI findings require human review. '
        'Shop names reflect current configuration; missing or conflicting names are not guessed.</p></td></tr>'
        + ("".join(cards) if cards else '<tr><td style="padding:0 24px 24px">None reported.</td></tr>')
        + '<tr><td style="padding:16px 24px;background:#f0f3f7;font-size:12px;color:#596d84">'
        'Open the batch in RetailVision for original snapshots and full review history. '
        'Preview images are included only for problematic channels, up to 20 per email.</td></tr>'
        '</table></body></html>'
    )
    message.add_alternative(html, subtype="html")
    html_part = message.get_payload()[-1]
    for cid, image, filename in images:
        html_part.add_related(image, maintype="image", subtype="jpeg", cid=f"<{cid}>",
                              filename=filename, disposition="inline")
    return message


def send_message(settings: SMTPSettings, message: EmailMessage, *, recipients: list[str]) -> set[str]:
    with smtplib.SMTP(settings.host, settings.port, timeout=20) as smtp:
        smtp.ehlo()
        smtp.starttls(context=ssl.create_default_context())
        smtp.ehlo()
        smtp.login(settings.username, settings.password.get_secret_value())
        return set(smtp.send_message(message, to_addrs=recipients))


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
            "SELECT i.item, i.path, shops.shop_name, j.status AS job_status, j.message AS job_message, j.result "
            "FROM dbo.snapshot_items i LEFT JOIN dbo.snapshot_jobs j "
            "ON j.id=i.id AND j.source='batch:'+i.batch_id "
            "LEFT JOIN (SELECT LTRIM(RTRIM(shop_code)) AS shop, LTRIM(RTRIM(region)) AS region, "
            "CASE WHEN COUNT(DISTINCT NULLIF(LTRIM(RTRIM(shop_name)), ''))=1 "
            "THEN MAX(NULLIF(LTRIM(RTRIM(shop_name)), '')) END AS shop_name "
            "FROM dbo.cctv_config GROUP BY LTRIM(RTRIM(shop_code)), LTRIM(RTRIM(region))) shops "
            "ON shops.shop COLLATE Latin1_General_100_BIN2=i.shop "
            "AND shops.region COLLATE Latin1_General_100_BIN2=i.region WHERE i.batch_id=? "
            "ORDER BY i.shop, i.region, i.recorder, i.channel", (identifier,),
        ).fetchall()
        failed = False
        remaining = sorted(recipients - delivered)
        if remaining:
            try:
                message = build_message(json.loads(row["summary"]), rows, ", ".join(sorted(recipients)), settings.username,
                                        root=RecorderSettings().snapshot_dir)
            except (ValueError, ValidationError, KeyError, TypeError) as error:
                logger.error("Email alert content failed for batch %s (%s).", identifier, type(error).__name__)
                db.execute("UPDATE dbo.email_alert_batches SET available=?, last_error=? WHERE batch_id=?",
                           (time.time() + 300, "Email content could not be generated.", identifier))
                return True
        interrupted = stopped is not None and stopped.is_set()
        if remaining and not interrupted:
            try:
                refused = send_message(settings, message, recipients=remaining)
            except (OSError, smtplib.SMTPException, ssl.SSLError, ValueError) as error:
                logger.error("Email alert delivery failed for batch %s (%s).", identifier, type(error).__name__)
                failed = True
            else:
                failed = bool(refused)
                if failed:
                    logger.error("Email alert for batch %s had %s refused recipients; retry pending.",
                                 identifier, len(refused))
                for address in remaining:
                    if address not in refused:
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
