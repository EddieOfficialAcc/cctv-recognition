import unittest
import os
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.auth import require_user
from app.main import app


@patch.dict(os.environ, {"SNAPSHOT_ANALYSIS_WORKER_ENABLED": "false"})
class InspectionReportsTest(unittest.TestCase):
    def test_legacy_listing_removed_but_evidence_remains_available(self) -> None:
        app.dependency_overrides[require_user] = lambda: "operator"
        self.addCleanup(app.dependency_overrides.pop, require_user, None)
        connection = MagicMock()
        connection.cursor.return_value.execute.return_value.fetchone.return_value = (b"image",)
        with TestClient(app) as client, patch("app.inspection_reports.DatabaseSettings"), patch(
            "app.inspection_reports.connect", return_value=connection,
        ):
            self.assertEqual(client.get("/api/inspection-runs").status_code, 404)
            self.assertEqual(client.get("/api/inspection-runs/2026-11-26/items").status_code, 404)
            response = client.get(f"/api/inspection-runs/items/{uuid4()}/evidence")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"image")

