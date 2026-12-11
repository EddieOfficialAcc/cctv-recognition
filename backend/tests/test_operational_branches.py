import asyncio
import copy
import json
import unittest
from contextlib import contextmanager
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import pyodbc
from fastapi import FastAPI

from app import operational_branches as branches
from app.auth import require_superuser


def page(number, size, total, rows):
    return {"data": rows, "meta": {"pagination": {
        "page": number, "pageSize": size, "pageCount": (total + size - 1) // size, "total": total,
    }}}


def branch(id, code, active):
    return {"id": id, "attributes": {"code": code, "active": active}}


def request(app, method, path):
    messages = []

    async def run():
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                 "method": method, "scheme": "http", "path": path, "raw_path": path.encode(),
                 "query_string": b"", "headers": [], "client": ("127.0.0.1", 1),
                 "server": ("test", 80), "root_path": ""}

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            messages.append(message)

        await app(scope, receive, send)

    asyncio.run(run())
    return messages[0]["status"], json.loads(b"".join(
        message.get("body", b"") for message in messages if message["type"] == "http.response.body"
    ))


class Result:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class FakeDatabase:
    def __init__(self):
        self.saved = {
            "last_attempt_at": None, "last_success_at": datetime(2026, 12, 4),
            "last_error": None, "last_scheduled_day": None, "shops": {"old"},
        }
        self.state = copy.deepcopy(self.saved)
        self.connection = self
        self.lock_result = 0
        self.fail_insert = False
        self.statements = []

    def commit(self):
        self.saved = copy.deepcopy(self.state)

    def rollback(self):
        self.state = copy.deepcopy(self.saved)

    def execute(self, sql, params=()):
        self.statements.append(sql)
        if "sp_getapplock" in sql:
            return Result([(self.lock_result,)])
        if "sp_releaseapplock" in sql:
            return Result([])
        if "SELECT last_attempt_at" in sql:
            return Result([self.state])
        if "SELECT COUNT" in sql:
            return Result([{"shop_count": len(self.state["shops"])}])
        if "SELECT code" in sql:
            return Result([{"code": code} for code in self.state["shops"]])
        if "SET last_attempt_at" in sql:
            self.state["last_attempt_at"], self.state["last_error"], day = params
            if day is not None:
                self.state["last_scheduled_day"] = day
        elif "SET last_success_at" in sql:
            self.state["last_success_at"], self.state["last_error"] = params[0], None
        elif "SET last_error=?" in sql:
            self.state["last_error"] = params[0]
        elif "DELETE FROM dbo.operational_branches" in sql:
            self.state["shops"].clear()
        return Result([])

    def executemany(self, sql, rows):
        if self.fail_insert:
            raise pyodbc.Error("private database detail")
        self.state["shops"].update(row[0] for row in rows)


class BranchTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDatabase()

        @contextmanager
        def connection():
            try:
                yield self.db
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise

        for item in (patch.object(branches, "archive_connection", connection),
                     patch.object(branches, "_token", return_value="placeholder")):
            item.start()
            self.addCleanup(item.stop)
        self.settings = branches.BranchSettings(_env_file=None)

    def fetch(self, payloads):
        opener = MagicMock()
        responses = []
        for payload in payloads:
            response = MagicMock()
            response.__enter__.return_value.read.return_value = json.dumps(payload).encode()
            responses.append(response)
        opener.open.side_effect = responses
        with patch.object(branches, "build_opener", return_value=opener) as factory:
            result = branches._fetch_branches("http://example.invalid/api/branches", "placeholder")
        return result, opener, factory

    def test_paginated_response_preserves_codes_and_excludes_inactive(self):
        result, opener, factory = self.fetch([
            page(1, 2, 3, [branch(1, "001", True), branch(2, "002", False)]),
            page(2, 2, 3, [branch(3, "003", True)]),
        ])
        self.assertEqual(result, frozenset({"001", "003"}))
        requests = [call.args[0] for call in opener.open.call_args_list]
        self.assertEqual(parse_qs(urlsplit(requests[1].full_url).query),
                         {"pagination[page]": ["2"], "pagination[pageSize]": ["500"]})
        self.assertIsInstance(factory.call_args.args[0], branches.ProxyHandler)
        self.assertEqual(factory.call_args.args[0].proxies, {})
        self.assertIsInstance(factory.call_args.args[1], branches._NoRedirect)

    def test_invalid_or_incomplete_pages_are_rejected(self):
        cases = [
            [page(1, 2, 3, [branch(1, "a", True)])],
            [page(1, 1, 2, [branch(1, "a", True)]), page(2, 1, 2, [branch(2, "a", False)])],
            [page(1, 1, 2, [branch(1, "a", True)]), page(2, 1, 3, [branch(2, "b", True)])],
            [page(1, 1, 1, [branch(1, " ", True)])],
            [page(1, 1, 1, [branch(1, "a", 1)])],
            [page(1, 1, 1, [branch(1, "a", "true")])],
            [{"data": [], "meta": {"pagination": {"page": 1, "pageSize": 500, "pageCount": 0, "total": 0}}}],
            [{"data": [branch(1, "a", True)], "meta": {"pagination": {
                "page": True, "pageSize": 1, "pageCount": 1, "total": 1}}}],
            [page(1, 1, 2, [branch(1, "a", True)]), page(2, 1, 2, [branch(1, "b", True)])],
        ]
        for payloads in cases:
            with self.subTest(payloads=payloads), self.assertRaises(ValueError):
                self.fetch(payloads)

    def test_failure_preserves_snapshot_and_is_not_retried_on_scheduled_day(self):
        day = date(2026, 12, 7)
        with patch.object(branches, "_fetch_branches", side_effect=ValueError("private")) as fetch:
            with self.assertRaises(branches.BranchSyncError):
                branches._refresh(self.settings, day)
            self.assertFalse(branches._refresh(self.settings, day))
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(self.db.saved["shops"], {"old"})
        self.assertEqual(self.db.saved["last_scheduled_day"], day)
        self.assertEqual(self.db.saved["last_error"], "Branch synchronization failed.")
        with self.assertRaises(branches.BranchUnavailable):
            branches.available_shops()

    def test_atomic_replace_and_insert_failure(self):
        with patch.object(branches, "_fetch_branches", return_value=frozenset({"001", "003"})):
            self.db.fail_insert = True
            with self.assertRaises(pyodbc.Error):
                branches._refresh(self.settings)
            self.assertEqual(self.db.saved["shops"], {"old"})
            self.assertEqual(self.db.saved["last_error"], "Synchronization did not complete.")
            self.db.fail_insert = False
            self.assertTrue(branches._refresh(self.settings))
        self.assertEqual(self.db.saved["shops"], {"001", "003"})
        self.assertIsNone(self.db.saved["last_error"])
        self.assertIsNotNone(self.db.saved["last_success_at"])
        state_lock = self.db.statements.index("UPDATE dbo.operational_branch_state SET last_error=last_error WHERE id=1")
        deletion = self.db.statements.index("DELETE FROM dbo.operational_branches")
        self.assertLess(state_lock, deletion)

    def test_reads_hold_state_lock_until_shop_query(self):
        self.db.state["last_success_at"] = datetime(2099, 1, 1)
        self.assertEqual(branches.available_shops(), frozenset({"old"}))
        self.assertIn("WITH (HOLDLOCK)", self.db.statements[0])
        self.assertIn("SELECT code", self.db.statements[1])

    def test_locked_refresh_does_not_attempt(self):
        self.db.lock_result = -1
        with patch.object(branches, "_fetch_branches") as fetch:
            self.assertFalse(branches._refresh(self.settings))
        fetch.assert_not_called()
        self.assertIsNone(self.db.saved["last_attempt_at"])

    def test_deadlines_weekend_holiday_and_before_eight(self):
        # Christmas 2026 is Friday, followed by the weekend.
        self.db.state["last_success_at"] = datetime(2026, 12, 24, 1)
        for instant in ("2026-12-25T02:00:00+00:00", "2026-12-27T02:00:00+00:00",
                        "2026-12-27T23:59:00+00:00"):
            with self.subTest(instant=instant), patch.object(branches, "_utc_now", return_value=datetime.fromisoformat(instant)):
                self.assertEqual(branches.available_shops(), frozenset({"old"}))
        with patch.object(branches, "_utc_now", return_value=datetime(2026, 12, 28, 0, tzinfo=timezone.utc)):
            with self.assertRaisesRegex(branches.BranchUnavailable, "overdue"):
                branches.available_shops()
        self.db.state["last_success_at"] = None
        with self.assertRaisesRegex(branches.BranchUnavailable, "not been synchronized"):
            branches.available_shops()

    def test_scheduler_only_runs_after_eight_on_business_days(self):
        for instant, should_run in (
            ("2026-12-07T00:00:00+00:00", True),
            ("2026-12-07T04:00:00+00:00", True),
            ("2026-12-06T23:59:00+00:00", False),
            ("2026-12-06T02:00:00+00:00", False),
            ("2026-12-25T02:00:00+00:00", False),
        ):
            scheduler = branches.BranchScheduler()
            scheduler._stop = MagicMock()
            scheduler._stop.is_set.side_effect = [False, True]
            with self.subTest(instant=instant), \
                 patch.object(branches, "_utc_now", return_value=datetime.fromisoformat(instant)), \
                 patch.object(branches, "_refresh") as refresh:
                scheduler._run()
                self.assertEqual(refresh.called, should_run)

    def test_scheduler_checks_a_completed_day_only_once(self):
        scheduler = branches.BranchScheduler()
        scheduler._stop = MagicMock()
        scheduler._stop.is_set.side_effect = [False, False, True]
        now = datetime(2026, 12, 7, 1, tzinfo=timezone.utc)
        with patch.object(branches, "_utc_now", return_value=now), \
             patch.object(branches, "_refresh", return_value=True) as refresh:
            scheduler._run()
        refresh.assert_called_once()

    def test_scheduler_does_not_repeat_a_day_claimed_by_another_process(self):
        day = date(2026, 12, 7)
        self.db.state["last_scheduled_day"] = day
        scheduler = branches.BranchScheduler()
        scheduler._stop = MagicMock()
        scheduler._stop.is_set.side_effect = [False, False, True]
        with patch.object(branches, "_utc_now", return_value=datetime(2026, 12, 7, 1, tzinfo=timezone.utc)), \
             patch.object(branches, "_refresh", return_value=False) as refresh:
            scheduler._run()
        refresh.assert_called_once()

    def test_superuser_routes_and_unconfigured_status(self):
        app = FastAPI()
        app.include_router(branches.router)
        app.dependency_overrides[require_superuser] = lambda: "admin"
        with patch.object(branches, "_token", return_value=""):
            status, response = request(app, "GET", "/api/operational-branches")
            self.assertEqual(status, 200)
            self.assertEqual(response, {"configured": False, "last_success_at": "2026-12-04T00:00:00Z",
                                        "shop_count": 1, "last_error": None})
            self.assertEqual(request(app, "POST", "/api/operational-branches/refresh")[0], 503)
        app.dependency_overrides.clear()
        self.assertEqual(request(app, "GET", "/api/operational-branches")[0], 401)
        self.assertIn(request(app, "POST", "/api/operational-branches/refresh")[0], (401, 403))

    def test_manual_failure_returns_safe_status_and_lock_conflict(self):
        app = FastAPI()
        app.include_router(branches.router)
        app.dependency_overrides[require_superuser] = lambda: "admin"
        with patch.object(branches, "_fetch_branches", side_effect=ValueError("private upstream detail")):
            status, body = request(app, "POST", "/api/operational-branches/refresh")
        self.assertEqual(status, 503)
        self.assertEqual(body["detail"], "Operational branch synchronization failed.")
        self.assertEqual(self.db.saved["last_error"], "Branch synchronization failed.")
        self.assertEqual(len(self.db.saved["shops"]), 1)
        self.assertNotIn("private upstream detail", str(body))
        self.db.lock_result = -1
        self.assertEqual(request(app, "POST", "/api/operational-branches/refresh")[0], 409)


if __name__ == "__main__":
    unittest.main()
