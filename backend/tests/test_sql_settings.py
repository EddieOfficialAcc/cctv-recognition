from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import unittest
from unittest.mock import patch

import pyodbc

from app.archive_database import ArchiveMigrationRequired
from app.channel_exclusions import ChannelExclusions, ChannelObservation
from app.checking_rules import RuleUpdate, RulesConflict, RulesStorageError, RulesStore
from app.snapshot_storage import SnapshotStorageError
from app.vision_config import (
    VisionConfigConflict,
    VisionConfigError,
    VisionConfigStore,
    VisionConfigUpdate,
    VisionConnection,
)


class Row(dict):
    def __init__(self, names, values):
        super().__init__(zip(names, values))
        self._values = values

    def __getitem__(self, key):
        return self._values[key] if isinstance(key, int) else super().__getitem__(key)


class Result:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def __iter__(self):
        return iter(self.rows)


class MemoryArchive:
    def __init__(self):
        self.rules = None
        self.vision = None
        self.exclusions = {}
        self.observations = {}
        self.imports = set()
        self.locks = []
        self.statements = []

    def lock(self, resource):
        self.locks.append(resource)

    def execute(self, sql, parameters=()):
        self.statements.append(sql)
        statement = " ".join(sql.lower().split())
        if "from dbo.checking_rules" in statement:
            row = self.rules
            if row is None:
                return Result()
            fields = ("definition", "revision", "updated_at") if "definition" in statement else ("revision",)
            return Result([Row(fields, [row[name] for name in fields])])
        if statement.startswith("insert into dbo.checking_rules"):
            self.rules = dict(zip(("definition", "revision", "updated_at"), parameters))
        elif statement.startswith("update dbo.checking_rules"):
            self.rules = dict(zip(("definition", "revision", "updated_at"), parameters))
        elif "from dbo.vision_config" in statement:
            if self.vision is None:
                return Result()
            return Result([Row(
                ("endpoint", "deployment", "api_key", "revision", "dual_verification", "secondary"),
                [self.vision[name] for name in
                 ("endpoint", "deployment", "api_key", "revision", "dual_verification", "secondary")],
            )])
        elif statement.startswith("insert into dbo.vision_config"):
            self.vision = dict(zip(
                ("endpoint", "deployment", "api_key", "revision", "dual_verification", "secondary"), parameters,
            ))
        elif statement.startswith("update dbo.vision_config"):
            self.vision = dict(zip(
                ("endpoint", "deployment", "api_key", "revision", "dual_verification", "secondary"), parameters,
            ))
        elif "from dbo.channel_observations" in statement:
            if "where recorder_key=? and channel=?" in statement:
                row = self.observations.get((parameters[0], parameters[1]))
                if row is None:
                    return Result()
                fields = ("status", "message", "checked_at", "available_once")
                return Result([Row(fields, [row[name] for name in fields])])
            if not parameters:
                fields = ("recorder_key", "channel", "status", "message", "checked_at")
                return Result([Row(fields, [row[name] for name in fields])
                               for row in self.observations.values()])
            rows = [
                row for (key, _), row in self.observations.items()
                if key == parameters[0] and (not "available_once=1" in statement or row["available_once"])
            ]
            fields = ("channel",) if "select channel from" in statement else (
                "channel", "status", "message", "checked_at",
            )
            return Result([Row(fields, [row[name] for name in fields]) for row in rows])
        elif statement.startswith("insert into dbo.channel_observations"):
            self.observations[(parameters[0], parameters[1])] = dict(zip(
                ("recorder_key", "channel", "status", "message", "checked_at", "available_once"), parameters,
            ))
        elif statement.startswith("update dbo.channel_observations"):
            row = self.observations[(parameters[4], parameters[5])]
            row.update(dict(zip(("status", "message", "checked_at", "available_once"), parameters[:4])))
        elif "select" in statement and "from dbo.channel_exclusions" in statement:
            if not parameters:
                return Result([Row(("recorder_key", "channel", "reason"), (key, channel, reason))
                               for (key, channel), reason in self.exclusions.items()])
            key = parameters[0]
            if "and channel=?" in statement:
                channel = parameters[1]
                reason = self.exclusions.get((key, channel))
                if reason is None:
                    return Result()
                if "select reason" in statement:
                    return Result([Row(("reason",), (reason,))])
                return Result([Row(("1",), (1,))])
            return Result([
                Row(("channel", "reason"), (channel, reason))
                for (recorder, channel), reason in self.exclusions.items() if recorder == key
            ])
        elif statement.startswith("insert into dbo.channel_exclusions"):
            key, channel = parameters
            self.exclusions[(key, channel)] = "user" if "'user'" in statement else "not_found"
        elif statement.startswith("update dbo.channel_exclusions"):
            self.exclusions[(parameters[0], parameters[1])] = "user"
        elif statement.startswith("delete from dbo.channel_exclusions"):
            key, channel = parameters
            if key is not None:
                current = self.exclusions.get((key, channel))
                if "and reason='not_found'" not in statement or current == "not_found":
                    self.exclusions.pop((key, channel), None)
        elif "from dbo.channel_imports" in statement:
            return Result([Row(("1",), (1,))] if parameters[0] in self.imports else [])
        elif statement.startswith("insert into dbo.channel_imports"):
            self.imports.add(parameters[0])
        return Result()

    def executemany(self, sql, parameter_rows):
        for parameters in parameter_rows:
            self.execute(sql, parameters)


class SqlSettingsTest(unittest.TestCase):
    def setUp(self):
        self.db = MemoryArchive()
        self.patches = [
            patch("app.checking_rules.archive_connection", self.connection),
            patch("app.vision_config.archive_connection", self.connection),
            patch("app.channel_exclusions.archive_connection", self.connection),
        ]
        for mocked in self.patches:
            mocked.start()
            self.addCleanup(mocked.stop)

    @contextmanager
    def connection(self):
        yield self.db

    def test_checking_rules_use_sql_server_and_check_revision_under_lock(self):
        store = RulesStore(Path("unused-local-root"), 240)
        self.assertEqual(store.get().timestamp_drift_seconds, 240)
        saved = store.save(RuleUpdate(**store.defaults.model_dump(), revision=0))
        self.assertEqual(saved.revision, 1)
        self.assertIn("checking_rules", self.db.locks)
        self.assertTrue(any("INSERT INTO dbo.checking_rules" in sql for sql in self.db.statements))
        update = RuleUpdate(
            **{**store.defaults.model_dump(), "timestamp_position": "lower-left"}, revision=1,
        )
        self.assertEqual(store.save(update).revision, 2)
        self.assertTrue(any("UPDATE dbo.checking_rules" in sql for sql in self.db.statements))
        with self.assertRaises(RulesConflict):
            store.save(RuleUpdate(**store.defaults.model_dump(), revision=1))
        self.assertEqual(store.get().revision, 2)

    def test_vision_config_retains_keys_and_secondary_when_omitted(self):
        store = VisionConfigStore(Path("unused-local-root"))
        first = VisionConfigUpdate(
            endpoint="https://primary.example/v1", deployment="main", api_key="primary-secret",
            revision=0, dual_verification=True,
            secondary=VisionConnection(
                endpoint="https://secondary.example/v1", deployment="backup", api_key="secondary-secret",
            ),
        )
        store.save(first, "https://default.example/v1")
        update = VisionConfigUpdate(
            endpoint=first.endpoint, deployment="updated", revision=1,
        )
        saved = store.save(update, "https://default.example/v1")
        self.assertEqual(saved.api_key.get_secret_value(), "primary-secret")
        self.assertEqual(saved.secondary.api_key.get_secret_value(), "secondary-secret")
        self.assertTrue(saved.dual_verification)
        self.assertEqual(store.get().revision, 2)
        self.assertIn("vision_config", self.db.locks)
        with self.assertRaises(VisionConfigConflict):
            store.save(update, "https://default.example/v1")

    def test_channel_observations_keep_latest_and_user_exclusions(self):
        store = ChannelExclusions(Path("unused-local-root"))
        newer = ChannelObservation(
            channel=5, status="available", message="seen", checked_at=datetime(2026, 12, 4, tzinfo=timezone.utc),
        )
        older = ChannelObservation(
            channel=5, status="not_found", message="stale", checked_at=datetime(2026, 12, 3, tzinfo=timezone.utc),
        )
        store.record_observations({"recorder": [newer]}, report_id="report")
        store.record_observations({"recorder": [older]}, report_id="report")
        observation = store.observations("recorder")[5]
        self.assertEqual((observation.status, observation.message), ("available", "seen"))
        self.assertEqual(store.channels("recorder", 2), [1, 2, 5])
        self.assertTrue(store.imported("report"))

        store.set_skipped("recorder", 5, True)
        store.record_results("recorder", set(), {5})
        self.assertEqual(store.get("recorder"), {5: "user"})
        store.record_results("recorder", {5}, set())
        self.assertEqual(store.get("recorder"), {5: "user"})
        self.assertIn("channel_exclusions", self.db.locks)

    def test_inventory_reads_all_recorders_in_two_queries(self):
        store = ChannelExclusions(Path("unused-local-root"))
        store.record_observations({
            "first": [ChannelObservation(channel=2, status="available", message="seen",
                                          checked_at=datetime(2026, 12, 4, tzinfo=timezone.utc))],
            "second": [ChannelObservation(channel=3, status="not_found", message="missing",
                                           checked_at=datetime(2026, 12, 4, tzinfo=timezone.utc))],
        })
        store.set_skipped("second", 3, True)
        self.db.statements.clear()
        observations, exclusions = store.inventory()
        self.assertEqual(observations["first"][2].status, "available")
        self.assertEqual(observations["second"][3].status, "not_found")
        self.assertEqual(exclusions, {"second": {3: "user"}})
        self.assertEqual(len(self.db.statements), 2)

    def test_database_errors_are_translated_without_exposing_details(self):
        cases = (
            (RulesStore(Path("unused-local-root")), RulesStorageError),
            (VisionConfigStore(Path("unused-local-root")), VisionConfigError),
            (ChannelExclusions(Path("unused-local-root")), SnapshotStorageError),
        )
        for store, expected_error in cases:
            with self.subTest(error=expected_error.__name__):
                with patch.object(self.db, "execute", side_effect=pyodbc.Error("private database detail")):
                    with self.assertRaises(expected_error) as caught:
                        store.get("recorder") if isinstance(store, ChannelExclusions) else store.get()
                self.assertNotIn("private database detail", str(caught.exception))

    def test_legacy_archive_migration_blocks_reads_with_safe_domain_error(self):
        message = (
            "Legacy archive data requires migration. Stop all backends and run "
            "python -m app.migrate_archive_sqlserver."
        )
        cases = (
            ("app.checking_rules", RulesStore(Path("legacy-root")), RulesStorageError),
            ("app.vision_config", VisionConfigStore(Path("legacy-root")), VisionConfigError),
            ("app.channel_exclusions", ChannelExclusions(Path("legacy-root")), SnapshotStorageError),
        )
        for module, store, expected_error in cases:
            with self.subTest(module=module):
                with patch(
                    f"{module}.require_archive_migration",
                    side_effect=ArchiveMigrationRequired(message),
                ) as migration_check, patch(f"{module}.archive_connection") as database_connection:
                    with self.assertLogs(module, level="ERROR") as logged:
                        with self.assertRaises(expected_error) as caught:
                            store.get("recorder") if isinstance(store, ChannelExclusions) else store.get()
                migration_check.assert_called_once_with(store.root)
                database_connection.assert_not_called()
                self.assertEqual(str(caught.exception), message)
                self.assertEqual(logged.output, [f"ERROR:{module}:{message}"])


if __name__ == "__main__":
    unittest.main()
