import unittest

from app.archive_database import archive_connection


class SqlServerArchiveTestCase(unittest.TestCase):
    """Uses only an explicitly named, pre-provisioned disposable test database."""

    def setUp(self):
        super().setUp()
        with archive_connection() as db:
            for table in (
                "email_alert_deliveries", "email_alert_batches", "email_alert_recipients",
                "snapshot_items", "snapshot_batches", "snapshot_catalog_pending", "snapshot_jobs",
                "snapshot_comparisons", "snapshot_captures", "snapshot_stopped_sources", "snapshot_capture_stops",
                "review_occurrences", "review_schedules", "review_seed", "checking_rules", "vision_config",
                "channel_exclusions", "channel_observations", "channel_imports", "channel_scan_state", "archive_migrations",
                "recognition_records",
            ):
                db.execute(f"DELETE FROM dbo.{table}")
            db.execute("UPDATE dbo.snapshot_catalog_state SET imported=0 WHERE id=1")
            db.execute("UPDATE dbo.snapshot_control SET owner='',expires=0,paused_until=0,auto_analyze=0 WHERE id=1")
            db.execute("UPDATE dbo.review_scheduler SET owner='',expires=0 WHERE id=1")
