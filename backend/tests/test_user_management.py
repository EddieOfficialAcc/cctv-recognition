from types import SimpleNamespace
import os
import unittest
from unittest.mock import MagicMock, patch

import pyodbc
from fastapi.testclient import TestClient

from app import auth
from app.main import app

ADMIN_ID = "00000000-0000-0000-0000-000000000001"
USER_ID = "00000000-0000-0000-0000-000000000002"


@patch.dict(os.environ, {"SNAPSHOT_ANALYSIS_WORKER_ENABLED": "false"})
class UserManagementTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.headers = {"X-Requested-With": "XMLHttpRequest"}
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value
        self.admin = SimpleNamespace(id=ADMIN_ID, username="admin", is_active=True, is_superuser=True)
        self.operator = SimpleNamespace(id=USER_ID, username="operator", is_active=True, is_superuser=False)
        self.cursor.execute.return_value.fetchall.return_value = [self.admin, self.operator]
        for target, values in [
            ("app.user_management.DatabaseSettings", {}),
            ("app.user_management.connect", {"return_value": self.connection}),
            ("app.auth.user_profile", {"return_value": auth.SessionUser(username="admin", is_superuser=True)}),
        ]:
            mocked = patch(target, **values)
            mocked.start()
            self.addCleanup(mocked.stop)
        app.dependency_overrides[auth.require_user] = lambda: "admin"
        self.addCleanup(app.dependency_overrides.clear)

    def update(self, user_id=USER_ID, **permissions):
        return self.client.put(f"/api/users/{user_id}", headers=self.headers,
                               json={"is_active": True, "is_superuser": False, **permissions})

    def test_list_exposes_only_account_metadata_and_is_not_cached(self):
        response = self.client.get("/api/users")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json(), [
            {"id": ADMIN_ID, "username": "admin", "is_active": True, "is_superuser": True},
            {"id": USER_ID, "username": "operator", "is_active": True, "is_superuser": False},
        ])

    def test_standard_user_cannot_list_or_modify_even_with_forged_payload(self):
        with patch("app.auth.user_profile", return_value=auth.SessionUser(username="operator", is_superuser=False)):
            self.assertEqual(self.client.get("/api/users").status_code, 403)
        app.dependency_overrides[auth.require_user] = lambda: "operator"
        self.assertEqual(self.update(ADMIN_ID, is_superuser=True).status_code, 403)
        self.assertFalse(any(call.args[0].startswith("UPDATE") for call in self.cursor.execute.call_args_list))
        self.connection.rollback.assert_called_once()

    def test_changed_roles_and_status_revoke_all_target_sessions(self):
        for initial_superuser, permissions in [
            (False, {"is_active": True, "is_superuser": True}),
            (True, {"is_active": True, "is_superuser": False}),
            (False, {"is_active": False, "is_superuser": False}),
        ]:
            with self.subTest(permissions=permissions):
                self.operator.is_superuser = initial_superuser
                self.cursor.reset_mock()
                response = self.update(**permissions)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {"id": USER_ID, "username": "operator", **permissions})
                self.assertEqual(self.cursor.execute.call_args_list[-1].args,
                                 ("DELETE FROM dbo.auth_sessions WHERE user_id = ?", USER_ID))
                self.assertIn("UPDLOCK, HOLDLOCK", self.cursor.execute.call_args_list[0].args[0])

    def test_self_changes_are_rejected_and_unchanged_permissions_keep_sessions(self):
        self.assertEqual(self.update(ADMIN_ID, is_active=False).status_code, 409)
        self.assertEqual(self.update().status_code, 200)
        self.assertFalse(any("DELETE FROM dbo.auth_sessions" in call.args[0]
                             for call in self.cursor.execute.call_args_list))

    def test_stale_or_disabled_superuser_cannot_write(self):
        for active, superuser in [(False, True), (True, False)]:
            with self.subTest(active=active, superuser=superuser):
                self.admin.is_active, self.admin.is_superuser = active, superuser
                self.assertEqual(self.update(is_superuser=True).status_code, 403)

    def test_validation_missing_user_and_database_failure_are_explicit(self):
        self.assertEqual(self.update(is_active="false").status_code, 422)
        self.assertEqual(self.update(username="another-user").status_code, 422)
        self.assertEqual(self.update("00000000-0000-0000-0000-000000000003").status_code, 404)
        self.assertEqual(self.update("invalid-id").status_code, 422)
        self.cursor.execute.side_effect = pyodbc.Error("private details")
        response = self.update()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private details", response.text)

    def test_management_endpoints_require_a_session_and_csrf_header(self):
        app.dependency_overrides.clear()
        self.assertEqual(self.client.get("/api/users").status_code, 401)
        self.assertEqual(self.update().status_code, 401)
        self.assertEqual(self.client.put(f"/api/users/{USER_ID}",
                                        json={"is_active": True, "is_superuser": True}).status_code, 403)


@patch.dict(os.environ, {"SNAPSHOT_ANALYSIS_WORKER_ENABLED": "false"})
class UserProfileTest(unittest.TestCase):
    def test_session_profile_reads_persisted_role_and_rejects_missing_active_user(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value
        with patch("app.auth.DatabaseSettings"), patch("app.auth.connect", return_value=connection):
            cursor.execute.return_value.fetchone.return_value = SimpleNamespace(username="admin", is_superuser=True)
            self.assertEqual(auth.user_profile("admin"), auth.SessionUser(username="admin", is_superuser=True))
            self.assertIn("is_active = 1", cursor.execute.call_args.args[0])
            cursor.execute.return_value.fetchone.return_value = None
            with self.assertRaises(auth.HTTPException) as raised:
                auth.user_profile("disabled")
            self.assertEqual(raised.exception.status_code, 401)
