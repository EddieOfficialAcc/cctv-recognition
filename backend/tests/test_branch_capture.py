from datetime import datetime, timezone
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi import HTTPException

from app import camera_configuration, snapshot_batches
from app.inspection_reports import Item
from app.operational_branches import BranchUnavailable


class BranchCaptureTest(unittest.TestCase):
    def test_batch_planning_skips_closed_shop_before_creating_recorder(self):
        rows = [("001", "Hong Kong", "192.0.2.1", 2),
                ("002", "Hong Kong", "192.0.2.2", 1)]
        with patch("app.snapshot_batches.available_shops", return_value=frozenset({"001"})), \
             patch("app.snapshot_batches._eligible_recorders", return_value=rows), \
             patch("app.snapshot_batches.ChannelExclusions") as exclusions:
            exclusions.return_value.get.return_value = {}
            exclusions.return_value.channels.side_effect = lambda key, quantity: range(1, quantity + 1)
            report, recorders = snapshot_batches._plan_batch("test-only", Path("unused"))
        self.assertEqual(len(recorders), 1)
        self.assertEqual([(item.shop_code, item.status) for item in report.items],
                         [("001", "pending"), ("001", "pending"), ("002", "skipped")])
        self.assertIn("operational branch", report.items[-1].message)
        self.assertEqual(report.items[-1].capture_issue, "branch_ineligible")
        self.assertFalse(report.items[-1].can_exclude)

    def test_capture_skips_shop_closed_after_planning(self):
        item = Item(
            id=uuid4(), recorder_index=1, shop_code="001", channel=1, camera_name="Channel 1",
            region="Hong Kong", status="pending", coverage_method="configured_count", message="",
            captured_at=None, has_evidence=False, has_record=False,
        )
        report = snapshot_batches.BatchReport(
            id=uuid4(), started_at=datetime.now(timezone.utc), items=[item],
            recorder_keys={1: "key"}, recorder_brands={1: "DAHAU"},
        )
        recorder = MagicMock()
        with patch("app.snapshot_batches.available_shops", return_value=frozenset()), \
             patch("app.snapshot_batches.ChannelExclusions"), \
             patch("app.snapshot_batches.AnalysisQueue") as queue, \
             patch("app.snapshot_batches._write_report"), \
             patch("app.snapshot_batches._release_lock"), \
             patch("app.snapshot_batches.snapshot_check_finished"):
            queue.return_value.capture_stops_at_boundary.return_value = set()
            snapshot_batches._capture_batch(Path("unused"), report, {1: recorder}, MagicMock())
        self.assertEqual(item.status, "skipped")
        self.assertEqual(item.capture_issue, "branch_ineligible")
        self.assertFalse(item.has_evidence)
        recorder.snapshot.assert_not_called()
        queue.return_value.register_capture.assert_not_called()

    def test_running_batch_rechecks_the_stored_list(self):
        item = Item(
            id=uuid4(), recorder_index=1, shop_code="001", channel=1, camera_name="Channel 1",
            region="Hong Kong", status="pending", coverage_method="configured_count", message="",
            captured_at=None, has_evidence=False, has_record=False,
        )
        report = snapshot_batches.BatchReport(
            id=uuid4(), started_at=datetime.now(timezone.utc), items=[item],
            recorder_keys={1: "key"}, recorder_brands={1: "DAHAU"},
        )
        recorder = MagicMock()
        clock = MagicMock()
        clock.monotonic.side_effect = [0, 0, 61, 61, 61]
        with patch("app.snapshot_batches.available_shops",
                   side_effect=[frozenset({"001"}), frozenset()]) as available, \
             patch("app.snapshot_batches.clock", clock), \
             patch("app.snapshot_batches.ChannelExclusions"), \
             patch("app.snapshot_batches.AnalysisQueue") as queue, \
             patch("app.snapshot_batches._write_report"), \
             patch("app.snapshot_batches._release_lock"), \
             patch("app.snapshot_batches.snapshot_check_finished"):
            queue.return_value.capture_stops_at_boundary.return_value = set()
            snapshot_batches._capture_batch(Path("unused"), report, {1: recorder}, MagicMock())
        self.assertEqual(available.call_count, 2)
        self.assertEqual(item.status, "skipped")
        recorder.snapshot.assert_not_called()

    def test_unavailable_list_blocks_batch_and_single_capture(self):
        error = BranchUnavailable("Operational branch list unavailable.")
        selection = camera_configuration.SnapshotRequest(shop_code="001", region="Hong Kong", channel=1)
        with patch("app.snapshot_batches.available_shops", side_effect=error):
            with self.assertRaises(BranchUnavailable):
                snapshot_batches._plan_batch("test-only", Path("unused"))
        with patch("app.camera_configuration.available_shops", side_effect=error), \
             patch("app.camera_configuration.Recorder") as recorder:
            with self.assertRaises(HTTPException) as raised:
                camera_configuration.capture_snapshot(selection)
        self.assertEqual(raised.exception.status_code, 503)
        recorder.assert_not_called()

    def test_single_capture_rejects_closed_shop(self):
        selection = camera_configuration.SnapshotRequest(shop_code="002", region="Hong Kong", channel=1)
        with patch("app.camera_configuration.available_shops", return_value=frozenset({"001"})), \
             patch("app.camera_configuration.Recorder") as recorder:
            with self.assertRaises(HTTPException) as raised:
                camera_configuration.capture_snapshot(selection)
        self.assertEqual(raised.exception.status_code, 409)
        recorder.assert_not_called()
