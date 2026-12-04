from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
import os
from unittest.mock import MagicMock, patch

import pyodbc
from fastapi.testclient import TestClient

from app import auth
from app.main import app


class PasswordTest(unittest.TestCase):
    def test_self_registration_is_disabled_by_default(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(auth.AuthSettings(_env_file=None).signup_enabled)

    def test_password_hash_is_salted_and_verifies(self):
        first = auth.hash_password("correct horse battery staple")
        second = auth.hash_password("correct horse battery staple")
        self.assertNotEqual(first, second)
        self.assertTrue(auth.verify_password("correct horse battery staple", first))
        self.assertFalse(auth.verify_password("wrong password", first))
        self.assertNotIn("correct horse", first)

    def test_user_validation_before_database_access(self):
        with patch("app.auth.connect") as connect:
            for username, password in [("bad user", "a" * 12), ("admin", "short")]:
                with self.subTest(username=username), self.assertRaises(ValueError):
                    auth.create_user(username, password)
            connect.assert_not_called()


class AuthenticationDatabaseTest(unittest.TestCase):
    def setUp(self):
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value
        self.settings = patch("app.auth.DatabaseSettings")
        self.database = patch("app.auth.connect", return_value=self.connection)
        self.settings.start()
        self.database.start()
        self.addCleanup(self.settings.stop)
        self.addCleanup(self.database.stop)

    def test_create_user_normalizes_hashes_and_explicitly_sets_standard_role(self):
        for supplied, expected in [
            (" Operator ", "operator"),
            (" Operator@BestMart360.COM ", "operator@bestmart360.com"),
        ]:
            with self.subTest(username=supplied):
                auth.create_user(supplied, "correct password")
                query, user_id, username, encoded = self.cursor.execute.call_args.args
                self.assertIn("is_active, is_superuser", query)
                self.assertIn("VALUES (?, ?, ?, 1, 0)", query)
                self.assertTrue(user_id)
                self.assertEqual(username, expected)
                self.assertTrue(auth.verify_password("correct password", encoded))

    def test_fifth_failure_locks_account_without_creating_session(self):
        self.cursor.execute.return_value.fetchone.return_value = SimpleNamespace(
            id="user-id", password_hash="hash", is_active=True, failed_attempts=4, locked_until=None,
        )
        with patch("app.auth.verify_password", return_value=False):
            self.assertIsNone(auth.authenticate("Admin", "incorrect"))
        update = self.cursor.execute.call_args_list[-1].args
        self.assertIn("locked_until", update[0])
        self.assertEqual(update[1], 0)
        self.assertGreater(update[2], datetime.now(timezone.utc).replace(tzinfo=None))
        self.connection.commit.assert_called_once()

    def test_login_treats_sql_injection_as_a_parameter(self):
        attack = "' OR 1=1--"
        self.cursor.execute.return_value.fetchone.return_value = None
        with patch("app.auth.verify_password", return_value=False):
            self.assertIsNone(auth.authenticate(attack, "password"))
        query, username = self.cursor.execute.call_args.args
        self.assertIn("WHERE username = ?", query)
        self.assertNotIn(attack, query)
        self.assertEqual(username, attack.lower())

    def test_locked_or_disabled_account_cannot_log_in(self):
        for active, locked_until in [(False, None), (True, datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=5))]:
            with self.subTest(active=active):
                self.cursor.reset_mock()
                self.cursor.execute.return_value.fetchone.return_value = SimpleNamespace(
                    id="user-id", password_hash="hash", is_active=active,
                    failed_attempts=0, locked_until=locked_until,
                )
                with patch("app.auth.verify_password", return_value=True):
                    self.assertIsNone(auth.authenticate("admin", "correct"))
                self.assertEqual(self.cursor.execute.call_count, 1)

    def test_success_stores_hash_not_bearer_token(self):
        self.cursor.execute.return_value.fetchone.return_value = SimpleNamespace(
            id="user-id", password_hash="hash", is_active=True, failed_attempts=2, locked_until=None,
        )
        now = datetime(2026, 11, 25, 8, 0, tzinfo=timezone.utc)
        for remember_me, seconds in [(False, 8 * 60 * 60), (True, 30 * 24 * 60 * 60)]:
            with self.subTest(remember_me=remember_me), \
                 patch("app.auth.verify_password", return_value=True), \
                 patch("app.auth.datetime") as clock:
                clock.now.return_value = now
                token = auth.authenticate("Admin", "correct", remember_me)
                self.assertIsNotNone(token)
                insert = self.cursor.execute.call_args_list[-1].args
                self.assertIn("INSERT INTO dbo.auth_sessions", insert[0])
                self.assertEqual(insert[1], auth.hashlib.sha256(token.encode("ascii")).digest())
                self.assertNotEqual(insert[1], token)
                self.assertEqual(insert[3], now.replace(tzinfo=None) + timedelta(seconds=seconds))
                self.assertEqual(insert[4], remember_me)


@patch.dict(os.environ, {"SNAPSHOT_ANALYSIS_WORKER_ENABLED": "false"})
class AuthApiTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.headers = {"X-Requested-With": "XMLHttpRequest"}
        settings = patch("app.auth.AuthSettings", return_value=SimpleNamespace(cookie_secure=True, signup_enabled=True))
        settings.start()
        self.addCleanup(settings.stop)

    def test_disabled_signup_does_not_create_users(self):
        with patch("app.auth.AuthSettings", return_value=SimpleNamespace(signup_enabled=False)), \
             patch("app.auth.create_user") as create:
            response = self.client.post("/api/auth/signup", headers=self.headers, json={
                "username": "operator@bestmart360.com", "password": "correct password",
            })
        self.assertEqual(response.status_code, 403)
        create.assert_not_called()

    def test_signup_creates_account_without_issuing_session(self):
        with patch("app.auth.create_user") as create, patch("app.auth.authenticate") as authenticate:
            response = self.client.post("/api/auth/signup", headers=self.headers, json={
                "username": "Operator@BestMart360.COM", "password": "correct password",
            })
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json(), {"username": "operator@bestmart360.com"})
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("set-cookie", response.headers)
        create.assert_called_once_with("Operator@BestMart360.COM", "correct password")
        authenticate.assert_not_called()

    def test_signup_accepts_full_length_company_username(self):
        username = "a" * 48 + "@bestmart360.com"
        with patch("app.auth.create_user") as create:
            response = self.client.post("/api/auth/signup", headers=self.headers, json={
                "username": username, "password": "correct password",
            })
        self.assertEqual(response.status_code, 201)
        create.assert_called_once_with(username, "correct password")

    def test_signup_rejects_cross_site_requests_invalid_credentials_and_role_injection(self):
        valid = {"username": "operator@bestmart360.com", "password": "correct password"}
        with patch("app.auth.connect") as connect:
            self.assertEqual(self.client.post("/api/auth/signup", json=valid).status_code, 403)
            for body in [
                {**valid, "username": " "}, {**valid, "username": "bad user"},
                {**valid, "username": "管理員"}, {**valid, "username": "a" * 65},
                {**valid, "username": "operator"},
                {**valid, "username": "operator@example.com"},
                {**valid, "username": "operator@bestmart360.com.evil.com"},
                {**valid, "username": "operator@sub.bestmart360.com"},
                {**valid, "username": "@bestmart360.com"},
                {**valid, "username": "a@@bestmart360.com"},
                {**valid, "username": "a" * 49 + "@bestmart360.com"},
                {**valid, "password": "a" * 11}, {**valid, "password": "a" * 257},
                {**valid, "is_superuser": True}, {**valid, "is_active": False},
            ]:
                with self.subTest(body=body):
                    response = self.client.post("/api/auth/signup", headers=self.headers, json=body)
                    self.assertEqual(response.status_code, 422)
                    self.assertNotIn("set-cookie", response.headers)
            connect.assert_not_called()

    def test_signup_duplicate_and_storage_errors_are_distinct_and_sanitized(self):
        for error, status in [
            (pyodbc.IntegrityError("23000", "duplicate private details (2627)"), 409),
            (pyodbc.IntegrityError("23000", "duplicate private details (2601)"), 409),
            (pyodbc.IntegrityError("23000", "other private constraint (547)"), 503),
            (pyodbc.Error("private details"), 503),
        ]:
            with self.subTest(error=error), patch("app.auth.create_user", side_effect=error):
                response = self.client.post("/api/auth/signup", headers=self.headers, json={
                    "username": "operator@bestmart360.com", "password": "correct password",
                })
                self.assertEqual(response.status_code, status)
                self.assertNotIn("private", response.text)
                self.assertNotIn("set-cookie", response.headers)

    def test_registered_user_can_sign_in_as_standard_user_and_cannot_manage_accounts(self):
        users = {}
        sessions = {}
        connection = MagicMock()
        cursor = connection.cursor.return_value

        def execute(query, *params):
            row = None
            if query.startswith("INSERT INTO dbo.auth_users"):
                users[params[1]] = SimpleNamespace(
                    id=params[0], username=params[1], password_hash=params[2],
                    is_active=True, is_superuser=False, failed_attempts=0, locked_until=None,
                )
            elif query.startswith("SELECT id, password_hash") or query.startswith("SELECT username, is_superuser"):
                row = users.get(params[0])
            elif query.startswith("INSERT INTO dbo.auth_sessions"):
                sessions[params[0]] = params[1]
            elif query.startswith("SELECT u.username"):
                row = next((user for user in users.values() if user.id == sessions.get(params[0])), None)
            cursor.fetchone.return_value = row
            return cursor

        cursor.execute.side_effect = execute
        with patch("app.auth.DatabaseSettings"), patch("app.auth.connect", return_value=connection), \
             patch("app.auth.AuthSettings", return_value=SimpleNamespace(cookie_secure=False, signup_enabled=True)):
            body = {"username": "New.Operator@bestmart360.com", "password": "correct password"}
            signup = self.client.post("/api/auth/signup", headers=self.headers, json=body)
            self.assertEqual(signup.status_code, 201)
            self.assertEqual(self.client.get("/api/auth/session").status_code, 401)
            login = self.client.post("/api/auth/login", headers=self.headers, json=body)
            self.assertEqual(login.status_code, 200)
            self.assertEqual(self.client.get("/api/auth/session").json(), {
                "username": "new.operator@bestmart360.com", "is_superuser": False,
            })
            self.assertEqual(self.client.get("/api/users").status_code, 403)

    def test_recognition_and_evidence_require_session(self):
        self.assertEqual(self.client.get("/api/recognitions").status_code, 401)
        self.assertEqual(self.client.get("/api/recognitions/00000000-0000-0000-0000-000000000001/evidence").status_code, 401)
        self.assertEqual(self.client.delete("/api/recognitions", headers=self.headers).status_code, 401)
        self.assertEqual(self.client.delete("/api/recognitions/00000000-0000-0000-0000-000000000001", headers=self.headers).status_code, 401)
        self.assertEqual(self.client.delete("/api/recognitions").status_code, 403)

    def test_login_session_and_logout(self):
        with patch("app.auth.authenticate", return_value="secret-token"), \
             patch("app.auth.session_user", return_value="operator"), \
             patch("app.auth.user_profile", return_value=auth.SessionUser(username="operator", is_superuser=False)), \
             patch("app.auth.delete_session") as delete:
            login = self.client.post("/api/auth/login", headers=self.headers, json={"username": "Operator", "password": "password"})
            self.assertEqual(login.status_code, 200)
            self.assertIn("HttpOnly", login.headers["set-cookie"])
            self.assertIn("SameSite=strict", login.headers["set-cookie"])
            self.assertIn("Secure", login.headers["set-cookie"])
            self.client.cookies.set(auth.COOKIE_NAME, "secret-token")
            self.assertEqual(self.client.get("/api/auth/session").json(), {"username": "operator", "is_superuser": False})
            self.assertEqual(self.client.post("/api/auth/logout").status_code, 403)
            self.assertEqual(self.client.post("/api/auth/logout", headers=self.headers).status_code, 200)
            delete.assert_called_once_with("secret-token")

    def test_remember_me_controls_cookie_persistence_and_authentication(self):
        for choice in [None, False, True]:
            with self.subTest(remember_me=choice), \
                 patch("app.auth.authenticate", return_value="secret-token") as authenticate:
                body = {"username": "Operator", "password": "password"}
                if choice is not None:
                    body["remember_me"] = choice
                response = self.client.post("/api/auth/login", headers=self.headers, json=body)
                self.assertEqual(response.status_code, 200)
                authenticate.assert_called_once_with("Operator", "password", choice is True)
                cookie = response.headers["set-cookie"]
                self.assertIn("HttpOnly", cookie)
                self.assertIn("Secure", cookie)
                self.assertIn("SameSite=strict", cookie)
                self.assertEqual(response.headers["cache-control"], "no-store")
                if choice:
                    self.assertIn("Max-Age=2592000", cookie)
                else:
                    self.assertNotIn("Max-Age", cookie)
                    self.assertNotIn("expires=", cookie.lower())
                self.assertNotIn("password", cookie)

    def test_remember_me_requires_a_boolean(self):
        with patch("app.auth.authenticate") as authenticate:
            for value in ["true", "false", 1, None]:
                with self.subTest(value=value):
                    response = self.client.post("/api/auth/login", headers=self.headers, json={
                        "username": "operator", "password": "password", "remember_me": value,
                    })
                    self.assertEqual(response.status_code, 422)
                    self.assertNotIn("set-cookie", response.headers)
            authenticate.assert_not_called()

    def test_login_rejects_extra_fields(self):
        with patch("app.auth.authenticate") as authenticate:
            response = self.client.post("/api/auth/login", headers=self.headers, json={
                "username": "operator", "password": "password", "is_superuser": True,
            })
        self.assertEqual(response.status_code, 422)
        authenticate.assert_not_called()

    def test_invalid_credentials_and_database_failure_are_explicit(self):
        with patch("app.auth.authenticate", return_value=None):
            response = self.client.post("/api/auth/login", headers=self.headers, json={"username": "user", "password": "wrong"})
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("set-cookie", response.headers)
        with patch("app.auth.authenticate", side_effect=pyodbc.Error("private details")):
            response = self.client.post("/api/auth/login", headers=self.headers, json={"username": "user", "password": "wrong"})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private details", response.text)

    def test_cross_site_write_is_rejected_even_with_session(self):
        self.client.cookies.set(auth.COOKIE_NAME, "secret-token")
        with patch("app.auth.session_user", return_value="operator") as session_user:
            response = self.client.put("/api/users/00000000-0000-0000-0000-000000000001",
                                       json={"is_active": True, "is_superuser": False})
        self.assertEqual(response.status_code, 403)
        session_user.assert_not_called()

    def test_login_protects_evidence_and_logout_revokes_session(self):
        sessions = {}
        user = SimpleNamespace(
            id="user-id", password_hash=auth.hash_password("correct password"),
            username="operator", is_superuser=False, is_active=True, failed_attempts=0, locked_until=None,
        )
        connection = MagicMock()
        cursor = connection.cursor.return_value
        result = SimpleNamespace(row=None)

        def execute(query, *params):
            if query.startswith("SELECT id, password_hash"):
                result.row = user if params[0] == user.username else None
            elif query.startswith("INSERT INTO dbo.auth_sessions"):
                sessions[params[0]] = params[1]
            elif query.startswith("SELECT u.username"):
                result.row = user if sessions.get(params[0]) == user.id else None
            elif query.startswith("DELETE FROM dbo.auth_sessions WHERE token_hash"):
                sessions.pop(params[0], None)
            cursor.fetchone.return_value = result.row
            return cursor

        cursor.execute.side_effect = execute
        with patch("app.auth.DatabaseSettings"), patch("app.auth.connect", return_value=connection), \
             patch("app.auth.AuthSettings", return_value=SimpleNamespace(cookie_secure=False)), \
             patch("app.recognition.repository.get_evidence", return_value=b"image"):
            login = self.client.post(
                "/api/auth/login", headers=self.headers,
                json={"username": "Operator", "password": "correct password", "remember_me": True},
            )
            self.assertEqual(login.status_code, 200)
            self.assertIn("Max-Age=2592000", login.headers["set-cookie"])
            self.assertEqual(self.client.get("/api/auth/session").json(), {"username": "operator", "is_superuser": False})
            evidence_path = "/api/recognitions/00000000-0000-0000-0000-000000000001/evidence"
            self.assertEqual(self.client.get(evidence_path).content, b"image")
            self.assertEqual(self.client.post("/api/auth/logout", headers=self.headers).status_code, 200)
            self.assertEqual(self.client.get(evidence_path).status_code, 401)
