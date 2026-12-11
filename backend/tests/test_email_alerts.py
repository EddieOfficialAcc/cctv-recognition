from contextlib import contextmanager
from datetime import datetime, timezone
import json
from io import BytesIO
from pathlib import Path
import smtplib
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from PIL import Image

from app import email_alerts
from app.auth import require_superuser, require_user, SessionUser
from app.inspection_reports import Item
from app.recognition_models import RecognitionCheck, RecognitionRecord
from app.snapshot_batches import BatchReport


class Result:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def __iter__(self):
        return iter(self.rows)


class MemoryDatabase:
    def __init__(self, summary, rows):
        self.summary = summary
        self.rows = rows
        self.delivered = set()
        self.sent = False
        self.failed = False
        self.ready = True
        self.recipients = {"other@example.com"}

    def try_lock(self, _resource):
        return True

    def lock(self, _resource):
        pass

    def execute(self, sql, parameters=()):
        if "SELECT TOP (1) a.batch_id" in sql:
            if self.sent or not self.ready:
                return Result()
            return Result([{"batch_id": self.summary["id"], "summary": self.summary_json}])
        if "SELECT address FROM dbo.email_alert_recipients" in sql:
            return Result([(address,) for address in sorted(self.recipients)])
        if "INSERT INTO dbo.email_alert_recipients" in sql:
            self.recipients.add(parameters[0])
        if "DELETE FROM dbo.email_alert_recipients" in sql:
            self.recipients.discard(parameters[0])
        if "SELECT COUNT(*) FROM dbo.email_alert_batches" in sql:
            return Result([(0,)])
        if "SELECT address FROM dbo.email_alert_deliveries" in sql:
            return Result([(address,) for address in self.delivered])
        if "SELECT i.item" in sql:
            return Result(self.rows)
        if "INSERT INTO dbo.email_alert_deliveries" in sql:
            self.delivered.add(parameters[1])
        if "UPDATE dbo.email_alert_batches SET sent" in sql:
            self.sent = bool(parameters[0])
            self.failed = bool(parameters[2])
        if "UPDATE dbo.email_alert_batches SET available" in sql:
            self.failed = True
        return Result()

    @property
    def summary_json(self):
        return json.dumps(self.summary)


class EmailAlertTest(unittest.TestCase):
    def setUp(self):
        captured = Item(id=uuid4(), recorder_index=2, shop_code="001", channel=7, camera_name="Entrance",
                        region="Hong Kong", status="completed", coverage_method="configured_count",
                        message="", captured_at=None, has_evidence=True, has_record=False)
        failed = captured.model_copy(update={"id": uuid4(), "channel": 8, "status": "failed",
                                             "has_evidence": False, "message": "Camera unavailable."})
        record = RecognitionRecord(
            id=captured.id, shop_code="001", camera_name="Entrance", region="Hong Kong", filename="x.jpg",
            uploaded_at=datetime.now(timezone.utc), captured_at=None, width=1, height=1,
            outcome="flagged", analyzer_version="test",
            checks=[RecognitionCheck(category="signal", status="flagged", explanation="Black screen")],
        )
        report = BatchReport(id=uuid4(), started_at=datetime(2026, 12, 10, 17, tzinfo=timezone.utc),
                             status="completed", items=[captured, failed])
        self.summary = report.summary().model_dump(mode="json")
        self.rows = [
            {"item": captured.model_dump_json(), "job_status": "completed", "job_message": "",
             "result": record.model_dump_json()},
            {"item": failed.model_dump_json(), "job_status": None, "job_message": None, "result": None},
        ]
        self.db = MemoryDatabase(self.summary, self.rows)
        self.settings = email_alerts.SMTPSettings(_env_file=None, username="sender@example.com", password="secret")

    @contextmanager
    def connection(self):
        yield self.db

    def test_summary_includes_local_date_batch_and_problem_channels(self):
        message = email_alerts.build_message(self.summary, self.rows, "other@example.com", "sender@example.com")
        self.assertIn("2026-12-11", message["Subject"])
        self.assertIn(self.summary["id"], message["Subject"])
        text = message.get_body(preferencelist=("plain",)).get_content()
        for expected in ("channel 7", "Black screen", "channel 8", "Camera unavailable.", "recorder 2"):
            self.assertIn(expected, text)

    def test_recipient_validation_and_mandatory_protection(self):
        self.assertEqual(email_alerts.Recipient(address=" Person@Example.com ").address, "person@example.com")
        with self.assertRaises(ValidationError):
            email_alerts.Recipient(address="person@example.com\nBcc: other@example.com")
        with self.assertRaises(HTTPException) as error:
            email_alerts.delete_recipient(email_alerts.MANDATORY_RECIPIENT.upper())
        self.assertEqual(error.exception.status_code, 403)

    def test_structured_findings_are_readable_and_unreviewed_is_not_a_pass(self):
        record = RecognitionRecord.model_validate_json(self.rows[0]["result"])
        record.checks[0].explanation = json.dumps({"en": "Video loss detected", "zh_hant": "..."})
        self.rows[0]["result"] = record.model_dump_json()
        text = email_alerts.build_message(self.summary, self.rows, "other@example.com", "sender@example.com").get_body(
            preferencelist=("plain",)).get_content()
        self.assertIn("Video loss detected", text)
        self.assertNotIn('"zh_hant"', text)
        self.rows[0]["job_status"] = None
        text = email_alerts.build_message(self.summary, self.rows, "other@example.com", "sender@example.com").get_body(
            preferencelist=("plain",)).get_content()
        self.assertIn("1 saved channels were not reviewed", text)

    def test_html_contains_escaped_shop_names_findings_and_inline_snapshot(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            relative = f"batches/{self.summary['id']}/2026-12-11/2/channel-007.jpeg"
            path = root / relative
            path.parent.mkdir(parents=True)
            Image.new("RGB", (1600, 900), "black").save(path, "JPEG")
            self.rows[0].update(path=relative, shop_name="Shop <A> & B")
            message = email_alerts.build_message(
                self.summary, self.rows, "other@example.com", "sender@example.com", root=root)
        plain = message.get_body(preferencelist=("plain",)).get_content()
        html = message.get_body(preferencelist=("html",)).get_content()
        self.assertIn("001 - Shop <A> & B", plain)
        self.assertIn("001 - Shop &lt;A&gt; &amp; B", html)
        self.assertNotIn("Shop <A>", html)
        self.assertIn("Channel 7", html)
        self.assertIn("Black screen", html)
        self.assertIn('src="cid:snapshot-', html)
        images = [part for part in message.walk() if part.get_content_type() == "image/jpeg"]
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0].get_content_disposition(), "inline")
        self.assertIn(images[0]["Content-ID"].strip("<>"), html)
        content = images[0].get_payload(decode=True)
        self.assertLessEqual(len(content), email_alerts.MAX_EMAIL_IMAGE_BYTES)
        with Image.open(BytesIO(content)) as image:
            self.assertLessEqual(image.width, 800)
            self.assertLessEqual(image.height, 450)

    def test_missing_or_outside_snapshot_does_not_leak_files_or_hide_findings(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            outside = root / "outside.jpeg"
            Image.new("RGB", (10, 10)).save(outside, "JPEG")
            for path in ("outside.jpeg", f"batches/{self.summary['id']}/missing.jpeg"):
                with self.subTest(path=path):
                    self.rows[0]["path"] = path
                    message = email_alerts.build_message(
                        self.summary, self.rows, "other@example.com", "sender@example.com", root=root)
                    html = message.get_body(preferencelist=("html",)).get_content()
                    self.assertIn("Black screen", html)
                    self.assertIn("Snapshot unavailable", html)
                    self.assertFalse(any(part.get_content_type() == "image/jpeg" for part in message.walk()))

    def test_image_limit_keeps_all_problem_channels_in_the_email(self):
        self.rows[0]["path"] = f"batches/{self.summary['id']}/channel.jpeg"
        image = BytesIO()
        Image.new("RGB", (10, 10)).save(image, "JPEG")
        with patch("app.email_alerts.email_snapshot", return_value=image.getvalue()) as preview:
            message = email_alerts.build_message(
                self.summary, [self.rows[0]] * 25, "other@example.com", "sender@example.com", root=Path("archive"))
        html = message.get_body(preferencelist=("html",)).get_content()
        self.assertEqual(preview.call_count, email_alerts.MAX_EMAIL_IMAGES)
        self.assertEqual(html.count("Channel 7"), 25)
        self.assertEqual(html.count("Snapshot omitted"), 5)
        self.assertEqual(sum(part.get_content_type() == "image/jpeg" for part in message.walk()), 20)

    def test_maximum_preview_payload_stays_below_three_megabytes(self):
        self.rows[0]["path"] = f"batches/{self.summary['id']}/channel.jpeg"
        with patch("app.email_alerts.email_snapshot", return_value=b"x" * email_alerts.MAX_EMAIL_IMAGE_BYTES):
            message = email_alerts.build_message(
                self.summary, [self.rows[0]] * 25, "other@example.com", "sender@example.com", root=Path("archive"))
        self.assertLess(len(message.as_bytes()), 3_000_000)

    def test_successful_batch_without_findings_has_html_and_no_images(self):
        record = RecognitionRecord.model_validate_json(self.rows[0]["result"])
        record.checks[0].status = "pass"
        self.rows[0]["result"] = record.model_dump_json()
        message = email_alerts.build_message(self.summary, [self.rows[0]], "other@example.com", "sender@example.com")
        self.assertIn("None reported.", message.get_body(preferencelist=("html",)).get_content())
        self.assertIn("Problem channels: 0", message.get_body(preferencelist=("plain",)).get_content())
        self.assertFalse(any(part.get_content_type() == "image/jpeg" for part in message.walk()))

    def test_pending_batch_waits_and_delivery_retries_only_failed_recipients(self):
        self.db.ready = False
        with patch("app.email_alerts.archive_connection", self.connection), \
             patch("app.email_alerts.send_message") as send:
            self.assertFalse(email_alerts.deliver_one(self.settings))
            send.assert_not_called()
            self.db.ready = True
            send.return_value = {"other@example.com"}
            self.assertTrue(email_alerts.deliver_one(self.settings))
            self.assertEqual(send.call_count, 1)
            self.assertEqual(send.call_args.kwargs["recipients"],
                             [email_alerts.MANDATORY_RECIPIENT, "other@example.com"])
            shared_to = f"{email_alerts.MANDATORY_RECIPIENT}, other@example.com"
            self.assertEqual(send.call_args.args[1]["To"], shared_to)
            self.assertFalse(self.db.sent)
            self.assertTrue(self.db.failed)
            self.assertEqual(self.db.delivered, {email_alerts.MANDATORY_RECIPIENT})
            send.reset_mock()
            send.return_value = set()
            self.assertTrue(email_alerts.deliver_one(self.settings))
            self.assertTrue(self.db.sent)
            self.assertEqual(send.call_count, 1)
            self.assertEqual(send.call_args.kwargs["recipients"], ["other@example.com"])
            self.assertEqual(send.call_args.args[1]["To"], shared_to)

    def test_four_recipients_receive_one_shared_email(self):
        self.db.recipients = {"allen@example.com", "brian@example.com", "joe@example.com"}
        recipients = sorted(self.db.recipients | {email_alerts.MANDATORY_RECIPIENT})
        with patch("app.email_alerts.archive_connection", self.connection), \
             patch("app.email_alerts.send_message", return_value=set()) as send:
            self.assertTrue(email_alerts.deliver_one(self.settings))
            send.assert_called_once()
            self.assertEqual(send.call_args.args[1]["To"], ", ".join(recipients))
            self.assertEqual(send.call_args.kwargs["recipients"], recipients)
            self.assertTrue(self.db.sent)
            self.assertEqual(self.db.delivered, set(recipients))
            self.assertFalse(email_alerts.deliver_one(self.settings))
            self.assertEqual(send.call_count, 1)

    def test_shared_email_transport_failure_keeps_all_recipients_pending(self):
        with patch("app.email_alerts.archive_connection", self.connection), \
             patch("app.email_alerts.send_message", side_effect=smtplib.SMTPException("failure")) as send:
            self.assertTrue(email_alerts.deliver_one(self.settings))
            send.assert_called_once()
        self.assertFalse(self.db.sent)
        self.assertTrue(self.db.failed)
        self.assertEqual(self.db.delivered, set())

    def test_missing_smtp_configuration_is_visible_and_not_sent(self):
        settings = email_alerts.SMTPSettings(_env_file=None)
        with patch("app.email_alerts.archive_connection", self.connection), \
             patch("app.email_alerts.send_message") as send:
            self.assertTrue(email_alerts.deliver_one(settings))
        send.assert_not_called()
        self.assertTrue(self.db.failed)
        self.assertFalse(self.db.sent)

    def test_smtp_requires_starttls_before_login(self):
        message = email_alerts.build_message(self.summary, self.rows, "other@example.com", "sender@example.com")
        with patch("app.email_alerts.smtplib.SMTP") as smtp:
            connection = smtp.return_value.__enter__.return_value
            connection.send_message.return_value = {}
            self.assertEqual(email_alerts.send_message(
                self.settings, message, recipients=["other@example.com"]), set())
            connection.send_message.assert_called_once_with(message, to_addrs=["other@example.com"])
        names = [entry[0] for entry in connection.method_calls]
        self.assertLess(names.index("starttls"), names.index("login"))
        self.assertLess(names.index("login"), names.index("send_message"))

    def test_smtp_reports_partial_refusals_without_losing_accepted_recipients(self):
        message = email_alerts.build_message(self.summary, self.rows, "first@example.com, other@example.com",
                                            "sender@example.com")
        with patch("app.email_alerts.smtplib.SMTP") as smtp:
            connection = smtp.return_value.__enter__.return_value
            connection.send_message.return_value = {"other@example.com": (450, b"Try again later")}
            refused = email_alerts.send_message(
                self.settings, message, recipients=["first@example.com", "other@example.com"])
        self.assertEqual(refused, {"other@example.com"})

    def test_shutdown_preserves_undelivered_batch(self):
        stopped = Event()
        stopped.set()
        with patch("app.email_alerts.archive_connection", self.connection), \
             patch("app.email_alerts.send_message") as send:
            self.assertTrue(email_alerts.deliver_one(self.settings, stopped))
        send.assert_not_called()
        self.assertFalse(self.db.sent)

    def test_api_authorization_and_recipient_management(self):
        app = FastAPI()
        app.include_router(email_alerts.router)
        client = TestClient(app)
        self.addCleanup(client.close)
        self.assertEqual(client.get("/api/email-alerts").status_code, 401)
        app.dependency_overrides[require_user] = lambda: "operator"
        with patch("app.auth.user_profile", return_value=SessionUser(username="operator", is_superuser=False)):
            self.assertEqual(client.get("/api/email-alerts").status_code, 403)
        app.dependency_overrides[require_superuser] = lambda: SessionUser(username="admin", is_superuser=True)
        with patch("app.email_alerts.archive_connection", self.connection):
            self.assertEqual(client.post("/api/email-alerts/recipients", json={"address": "New/Person@example.com"}).status_code, 200)
            self.assertIn("new/person@example.com", client.get("/api/email-alerts").json()["recipients"])
            self.assertEqual(client.delete("/api/email-alerts/recipients", params={"address": "new/person@example.com"}).status_code, 200)
            self.assertNotIn("new/person@example.com", self.db.recipients)
            self.assertEqual(client.delete("/api/email-alerts/recipients", params={"address": email_alerts.MANDATORY_RECIPIENT}).status_code, 403)
            self.assertEqual(client.post("/api/email-alerts/recipients", json={"address": "invalid"}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
