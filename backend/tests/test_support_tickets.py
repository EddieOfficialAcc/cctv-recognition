import json
import unittest
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError
from uuid import uuid4

import pyodbc
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.auth import require_user
from app.recognition_models import RecognitionCheck, RecognitionRecord
from app.snapshot_analysis import QueueError
from app.support_tickets import router


class SupportTicketTest(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[require_user] = lambda: "operator"
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.id = uuid4()
        now = datetime.now(timezone.utc)
        self.record = RecognitionRecord(
            id=self.id, shop_code="002", camera_name="Channel 4", region="Hong Kong",
            filename="snapshot.jpg", uploaded_at=now, captured_at=now, width=100, height=100,
            outcome="flagged", analyzer_version="test",
            checks=[RecognitionCheck(category="signal", status="flagged", explanation="Black screen")],
        )
        self.ticket = {"name": "CCTV畫面黑屏", "description": "002 CH04 black screen",
                       "department": "PRJ", "related_departments": ["ITD"]}
        self.settings = patch("app.support_tickets.SupportTicketSettings", return_value=SimpleNamespace(
            url="http://support.test/api", token=SecretStr("example-token")))
        self.records = patch("app.support_tickets.recognition_repository.get_record", return_value=self.record)
        self.evidence = patch("app.support_tickets.recognition_repository.get_evidence", return_value=b"jpeg bytes")
        self.storage = patch("app.support_tickets.recognition_repository.check_support_ticket_storage", return_value=True)
        self.mark = patch("app.support_tickets.recognition_repository.mark_support_ticket_created", return_value=True)
        self.queue = MagicMock()
        self.queue.comparison.return_value = (now, b"previous jpeg bytes")
        self.comparison = patch("app.support_tickets.AnalysisQueue", return_value=self.queue)
        for item in (self.settings, self.records, self.evidence, self.comparison, self.storage):
            item.start()
            self.addCleanup(item.stop)
        self.mark_started = self.mark.start()
        self.addCleanup(self.mark.stop)

    def post(self, ticket=None):
        return self.client.post(f"/api/support-tickets/{self.id}", json=ticket or self.ticket)

    def test_posts_correct_multipart_and_evidence(self):
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value.read.return_value = b'{"success":true}'
        with patch("app.support_tickets.build_opener", return_value=opener):
            response = self.post()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"created": True})
        self.mark_started.assert_called_once_with(self.id)
        request = opener.open.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer example-token")
        message = BytesParser(policy=policy.default).parsebytes(
            f"Content-Type: {request.get_header('Content-type')}\r\nMIME-Version: 1.0\r\n\r\n".encode() + request.data
        )
        parts = list(message.iter_parts())
        self.assertEqual(json.loads(parts[0].get_content()), {
            "type": "apply", "name": "CCTV畫面黑屏", "qty": 1, "shopCode": "002",
            "description": "002 CH04 black screen", "department": "PRJ", "related_departments": ["ITD"],
        })
        attachments = parts[1:]
        self.assertEqual(len(attachments), 2)
        self.assertEqual([part.get_param("name", header="content-disposition") for part in attachments],
                         ["files.attachments", "files.attachments"])
        self.assertEqual([part.get_payload(decode=True) for part in attachments],
                         [b"previous jpeg bytes", b"jpeg bytes"])
        self.assertEqual([part.get_filename() for part in attachments],
                         [f"inspection-{self.id}-previous.jpg", f"inspection-{self.id}-latest.jpg"])
        self.assertTrue(all(part.get_content_type() == "image/jpeg" for part in attachments))
        self.queue.comparison.assert_called_once_with(self.id)

    def test_successful_response_does_not_require_a_json_object(self):
        for status, body, content_type in (
            (200, b"", "application/json"),
            (201, b"218037", "application/json"),
            (200, b'"218037"', "application/json"),
            (200, b"Created successfully", "text/plain"),
            (204, b"", None),
        ):
            with self.subTest(status=status, body=body):
                opener = MagicMock()
                upstream = opener.open.return_value.__enter__.return_value
                upstream.status = status
                upstream.headers.get_content_type.return_value = content_type
                upstream.read.return_value = body
                with patch("app.support_tickets.build_opener", return_value=opener):
                    response = self.post()
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json(), {"created": True})
                self.assertEqual(opener.open.call_count, 1)

    def test_missing_previous_snapshot_sends_only_current_evidence(self):
        self.queue.comparison.return_value = None
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value.read.return_value = b'{"success":true}'
        with patch("app.support_tickets.build_opener", return_value=opener):
            response = self.post()
        self.assertEqual(response.status_code, 200, response.text)
        request = opener.open.call_args.args[0]
        message = BytesParser(policy=policy.default).parsebytes(
            f"Content-Type: {request.get_header('Content-type')}\r\n\r\n".encode() + request.data
        )
        attachments = list(message.iter_parts())[1:]
        self.assertEqual(len(attachments), 1)
        self.assertEqual(attachments[0].get_payload(decode=True), b"jpeg bytes")

    def test_comparison_storage_error_does_not_send_an_incomplete_ticket(self):
        self.queue.comparison.side_effect = QueueError("comparison unavailable")
        with patch("app.support_tickets.build_opener") as opener:
            self.assertEqual(self.post().status_code, 503)
            opener.assert_not_called()

    def test_status_storage_failure_prevents_ticket_submission(self):
        with patch("app.support_tickets.recognition_repository.check_support_ticket_storage",
                   side_effect=pyodbc.Error("private database error")), \
             patch("app.support_tickets.build_opener") as opener:
            response = self.post()
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("private database", response.text)
            opener.assert_not_called()
            self.mark_started.assert_not_called()

    def test_explicit_and_invalid_responses_remain_unconfirmed(self):
        for body, content_type in (
            (b'{"success":false}', "application/json"),
            (b'{"error":"rejected"}', "application/json"),
            (b"false", "application/json"),
            (b"invalid JSON", "application/json"),
            (b"<html>Sign in</html>", "text/html"),
        ):
            with self.subTest(body=body):
                opener = MagicMock()
                upstream = opener.open.return_value.__enter__.return_value
                upstream.read.return_value = body
                upstream.headers.get_content_type.return_value = content_type
                with patch("app.support_tickets.build_opener", return_value=opener):
                    self.assertEqual(self.post().status_code, 502)
                self.assertEqual(opener.open.call_count, 1)
        with patch("app.support_tickets.build_opener") as opener:
            opener.return_value.open.side_effect = HTTPError(
                "http://support.test/api", 500, "Internal Server Error", None, None)
            self.assertEqual(self.post().status_code, 502)
        self.mark_started.assert_not_called()

    def test_created_ticket_with_unsaved_status_warns_not_to_retry(self):
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value.read.return_value = b'{"success":true}'
        with patch("app.support_tickets.build_opener", return_value=opener):
            for failure in (False, pyodbc.Error("private database error")):
                with self.subTest(failure=failure):
                    self.mark_started.side_effect = failure if isinstance(failure, Exception) else None
                    self.mark_started.return_value = failure
                    response = self.post()
                    self.assertEqual(response.status_code, 503)
                    self.assertIn("Do not retry", response.json()["detail"])
                    self.assertNotIn("private database", response.text)

    def test_invalid_or_unflagged_results_do_not_send(self):
        with patch("app.support_tickets.build_opener") as opener:
            response = self.post({**self.ticket, "related_departments": ["PRJ"]})
            self.assertEqual(response.status_code, 422)
            self.record.checks[0].status = "pass"
            self.assertEqual(self.post().status_code, 422)
            opener.assert_not_called()

    def test_configuration_and_unconfirmed_remote_result(self):
        with patch("app.support_tickets.SupportTicketSettings", return_value=SimpleNamespace(
                url="http://support.test/api", token=SecretStr(""))):
            self.assertEqual(self.post().status_code, 503)
        opener = MagicMock()
        with patch("app.support_tickets.build_opener", return_value=opener):
            opener.open.side_effect = URLError("private upstream error")
            failure = self.post()
            self.assertEqual(failure.status_code, 502)
            self.assertNotIn("private upstream error", failure.text)
            opener.open.side_effect = None
            opener.open.return_value.__enter__.return_value.read.return_value = b'{"success":false}'
            self.assertEqual(self.post().status_code, 502)
