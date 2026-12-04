from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from app import channel_management
from app.channel_exclusions import ChannelObservation


class ChannelManagementPerformanceTest(unittest.TestCase):
    def test_import_reads_only_unimported_reports_and_skips_running(self):
        complete_id, running_id = uuid4(), uuid4()
        timestamp = datetime(2026, 12, 4, tzinfo=timezone.utc)
        complete = SimpleNamespace(
            id=complete_id, status="completed", recorder_keys={1: "recorder"},
            items=[SimpleNamespace(
                recorder_index=1, channel=2, status="completed", message="",
                has_evidence=True, captured_at=timestamp,
            )],
            finished_at=timestamp, started_at=timestamp,
        )
        running = SimpleNamespace(status="running")
        store = MagicMock(root=Path("archive"))
        with patch("app.channel_management.SnapshotCatalog") as catalog, patch(
            "app.channel_management._read_report", side_effect=[complete, running],
        ) as read:
            catalog.return_value.unimported_channel_report_ids.return_value = [complete_id, running_id]
            channel_management._import_history(store)
        self.assertEqual(read.call_count, 2)
        entries = store.record_observations.call_args
        self.assertEqual(entries.kwargs["report_id"], str(complete_id))
        self.assertEqual(entries.args[0]["recorder"][0].status, "available")
        store.record_observations.assert_called_once()

    def test_inventory_uses_one_bulk_read_and_keeps_filters_and_pagination(self):
        observation = ChannelObservation(
            channel=2, status="not_found", message="missing",
            checked_at=datetime(2026, 12, 4, tzinfo=timezone.utc),
        )
        rows = [(str(i), "Hong Kong", f"192.0.2.{i + 1}", 2) for i in range(100)]
        store = MagicMock()
        store.inventory.return_value = ({"key-5": {2: observation}}, {"key-5": {2: "user"}})
        with patch("app.channel_management.RecorderSettings") as settings, patch(
            "app.channel_management.ChannelExclusions", return_value=store,
        ), patch("app.channel_management._import_history"), patch(
            "app.channel_management._eligible_recorders", return_value=rows,
        ), patch("app.channel_management._configuration_key", side_effect=lambda row: f"key-{row[0]}"):
            settings.return_value.snapshot_dir = Path("archive")
            page = channel_management.list_channels(
                page=1, page_size=50, search="", status="not_found", excluded_only=True,
            )
        self.assertEqual(page.total, 1)
        self.assertEqual((page.items[0].shop_code, page.items[0].channel, page.items[0].exclusion_reason),
                         ("5", 2, "user"))
        store.inventory.assert_called_once_with()
        store.observations.assert_not_called()
        store.get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
