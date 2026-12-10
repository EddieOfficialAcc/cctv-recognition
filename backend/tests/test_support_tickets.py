import json
import unittest
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.error import URLError
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.auth import require_user
from app.recognition_models import RecognitionCheck, RecognitionRecord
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
        for item in (self.settings, self.records, self.evidence):
            item.start()
            self.addCleanup(item.stop)

    def post(self, ticket=None):
        return self.client.post(f"/api/support-tickets/{self.id}", json=ticket or self.ticket)

    def test_posts_correct_multipart_and_evidence(self):
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value.read.return_value = b'{"success":true}'
        with patch("app.support_tickets.build_opener", return_value=opener):
            response = self.post()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"created": True})
        request = opener.open.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer example-token")
        message = BytesParser(policy=policy.default).parsebytes(
            f"Content-Type: {request.get_header('Content-type')}\r\nMIME-Version: 1.0\r\n\r\n".encode() + request.data
        )
        parts = {part.get_param("name", header="content-disposition"): part for part in message.iter_parts()}
        self.assertEqual(json.loads(parts["data"].get_content()), {
            "type": "apply", "name": "CCTV畫面黑屏", "qty": 1, "shopCode": "002",
            "description": "002 CH04 black screen", "department": "PRJ", "related_departments": ["ITD"],
        })
        self.assertEqual(parts["files.attachments"].get_payload(decode=True), b"jpeg bytes")
        self.assertEqual(parts["files.attachments"].get_content_type(), "image/jpeg")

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
