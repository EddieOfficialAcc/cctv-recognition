from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

from app import review_schedules as schedules


class SqlSchedulesTest(unittest.TestCase):
    def setUp(self):
        self.db = MagicMock()

        @contextmanager
        def connection(_queue):
            yield self.db

        self.connection_patch = patch.object(schedules.AnalysisQueue, "connection", connection)
        self.connection_patch.start()
        self.addCleanup(self.connection_patch.stop)

    def test_store_construction_does_not_run_runtime_ddl(self):
        with patch.object(schedules.AnalysisQueue, "connection", side_effect=AssertionError("unexpected connection")):
            store = schedules.ScheduleStore(Path("."))
        self.assertIsNotNone(store)

    def test_save_uses_transaction_lock_and_schema_qualified_sql(self):
        now = datetime(2026, 11, 23, 9, 29, tzinfo=schedules.HONG_KONG)
        selection = schedules.ScheduleInput(name="Weekly review")
        saved = {
            "id": "00000000-0000-0000-0000-000000000001",
            "definition": selection.model_dump_json(),
            "enabled": True,
            "next_run": schedules.next_run(selection.cron, now, selection.skip_holidays).timestamp(),
            "revision": 1,
            "created": now.timestamp(),
            "managed": 0,
        }
        count = MagicMock()
        count.fetchone.return_value = (0,)
        selected = MagicMock()
        selected.fetchone.return_value = saved
        self.db.execute.side_effect = [count, MagicMock(), selected]

        result = schedules.ScheduleStore(Path(".")).save(selection, now)

        self.assertEqual(result.name, selection.name)
        self.db.lock.assert_called_once_with("cctv_review_schedules")
        sql_calls = [call.args[0] for call in self.db.execute.call_args_list]
        self.assertIn("SELECT COUNT(*) FROM dbo.review_schedules", sql_calls[0])
        self.assertIn("INSERT INTO dbo.review_schedules", sql_calls[1])
        self.assertNotIn("BEGIN IMMEDIATE", "\n".join(sql_calls))
        self.assertNotIn("INSERT OR IGNORE", "\n".join(sql_calls))

    def test_default_seed_insert_is_conditional_under_transaction_lock(self):
        now = datetime(2026, 11, 23, 9, 29, tzinfo=timezone.utc)
        seed_check = MagicMock()
        seed_check.fetchone.return_value = None
        schedule_check = MagicMock()
        schedule_check.fetchone.return_value = (1,)
        self.db.execute.side_effect = [seed_check, schedule_check, MagicMock()]

        result = schedules.ScheduleStore(Path(".")).ensure_default_policy(
            now, schedules.AutomationSettings(enabled=True),
        )

        self.assertIsNone(result)
        self.db.lock.assert_called_once_with("cctv_review_schedules")
        statement, parameters = self.db.execute.call_args_list[2].args
        self.assertIn("IF NOT EXISTS", statement)
        self.assertIn("dbo.review_seed", statement)
        self.assertEqual(parameters, (now.timestamp(),))


if __name__ == "__main__":
    unittest.main()
