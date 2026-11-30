import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.auth import require_user
from app.main import app
from app.snapshot_analysis_api import vision_configured
from app.vision_analysis import analyze


@patch.dict(os.environ, {
    "SNAPSHOT_ANALYSIS_WORKER_ENABLED": "false",
    "VISION_API_KEY": "environment-key",
    "VISION_ENDPOINT": "https://old.example/v1",
    "VISION_DEPLOYMENT": "old-model",
})
class VisionConfigTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = patch.dict(os.environ, {"SCHEDULED_INSPECTION_SNAPSHOT_DIR": folder.name})
        environment.start()
        self.addCleanup(environment.stop)
        self.root = Path(folder.name)
        app.dependency_overrides[require_user] = lambda: "test-user"
        self.addCleanup(app.dependency_overrides.pop, require_user)

    def test_api_persists_redacts_and_uses_settings_for_analysis(self):
        with TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"}) as client:
            initial = client.get("/api/vision-config")
            self.assertEqual(initial.status_code, 200)
            self.assertEqual(initial.headers["cache-control"], "no-store")
            self.assertEqual(initial.json(), {
                "endpoint": "https://old.example/v1", "deployment": "old-model",
                "configured": True, "revision": 0,
            })
            update = {"endpoint": "https://new.example/v1", "deployment": "new-model",
                      "api_key": "new-secret", "revision": 0}
            response = client.put("/api/vision-config", json=update)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("new-secret", response.text)
            self.assertNotIn("environment-key", client.get("/api/vision-config").text)
            self.assertTrue(vision_configured())
            self.assertEqual(client.put("/api/vision-config", json=update).status_code, 409)
            update.update(api_key=None, revision=1, deployment="updated-model")
            self.assertEqual(client.put("/api/vision-config", json=update).status_code, 200)
            update.update(endpoint="https://other.example/v1", revision=2)
            self.assertEqual(client.put("/api/vision-config", json=update).status_code, 422)
            self.assertEqual(client.get("/api/vision-config").json()["endpoint"], "https://new.example/v1")

        payload = {"signal": {"status": "pass", "explanation": {"en": "ok", "zh_hant": "ok", "zh_hans": "ok"}},
                   "scene": {"status": "pass", "explanation": {"en": "ok", "zh_hant": "ok", "zh_hans": "ok"}},
                   "timestamp": {"state": "missing", "reading": None, "comparison": "not_assessed"}}
        with patch("app.vision_analysis.HTTPSConnection") as factory:
            response = factory.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps({"choices": [{"message": {"content": json.dumps(payload)}}]}).encode()
            analyze(b"image", [], None, None, None)
            factory.assert_called_once_with("new.example", None, timeout=90)
            kwargs = factory.return_value.request.call_args.kwargs
            self.assertEqual(json.loads(kwargs["body"])["model"], "updated-model")
            self.assertEqual(kwargs["headers"]["Authorization"], "Bearer new-secret")

    def test_auth_validation_and_failed_storage(self):
        app.dependency_overrides.pop(require_user)
        with TestClient(app) as client:
            self.assertEqual(client.get("/api/vision-config").status_code, 401)
            self.assertEqual(client.put("/api/vision-config", json={}).status_code, 403)
        app.dependency_overrides[require_user] = lambda: "test-user"
        with TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"}) as client:
            for endpoint in ("http://example.test", "https://user:pass@example.test", "https://example.test/?key=x"):
                response = client.put("/api/vision-config", json={
                    "endpoint": endpoint, "deployment": "model", "api_key": "secret", "revision": 0,
                })
                self.assertEqual(response.status_code, 422)
            self.assertFalse((self.root / "vision-config.sqlite3").exists())
            (self.root / "vision-config.sqlite3").write_text("corrupt", encoding="utf-8")
            self.assertEqual(client.get("/api/vision-config").status_code, 503)
            self.assertEqual(client.get("/api/snapshot-analysis/settings").status_code, 503)

    def test_environment_key_is_retained_when_saving_only_model(self):
        with TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"}) as client:
            response = client.put("/api/vision-config", json={
                "endpoint": "https://old.example/v1", "deployment": "model",
                "api_key": None, "revision": 0,
            })
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["configured"])
        self.assertTrue(vision_configured())

    def test_switching_models_updates_subsequent_analysis_requests(self):
        payload = {"signal": {"status": "pass", "explanation": {"en": "ok", "zh_hant": "ok", "zh_hans": "ok"}},
                   "scene": {"status": "pass", "explanation": {"en": "ok", "zh_hant": "ok", "zh_hans": "ok"}},
                   "timestamp": {"state": "missing", "reading": None, "comparison": "not_assessed"}}
        with TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"}) as client:
            for revision, model in enumerate(("gpt-6.2-sol", "gpt-6-luna", "gpt-6.2-sol")):
                with self.subTest(model=model, revision=revision):
                    saved = client.put("/api/vision-config", json={
                        "endpoint": "https://old.example/v1", "deployment": model,
                        "api_key": None, "revision": revision,
                    })
                    self.assertEqual(saved.status_code, 200)
                    self.assertEqual(client.get("/api/vision-config").json()["deployment"], model)
                    with patch("app.vision_analysis.HTTPSConnection") as factory:
                        response = factory.return_value.getresponse.return_value
                        response.status = 200
                        response.read.return_value = json.dumps({
                            "choices": [{"message": {"content": json.dumps(payload)}}],
                        }).encode()
                        analyze(b"image", [], None, None, None)
                        request = factory.return_value.request.call_args.kwargs
                        self.assertEqual(json.loads(request["body"])["model"], model)
                        self.assertEqual(request["headers"]["Authorization"], "Bearer environment-key")

    def test_invalid_environment_endpoint_is_not_returned_to_the_browser(self):
        with patch.dict(os.environ, {"VISION_ENDPOINT": "https://user:secret@example.test/v1"}):
            with TestClient(app) as client:
                response = client.get("/api/vision-config")
                self.assertEqual(response.status_code, 503)
                self.assertNotIn("secret", response.text)
