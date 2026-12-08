"""Never let archive tests connect to the configured application database."""
import os
import unittest
from unittest.mock import patch

from app.database import connect as application_connect


def isolated_archive_connect(settings):
    name = os.environ.get("CCTV_TEST_DB_NAME", "")
    if not name:
        raise unittest.SkipTest("SQL Server archive integration requires CCTV_TEST_DB_NAME=cctv_test_...")
    if not name.startswith("cctv_test_") or name.casefold() == settings.name.casefold():
        raise RuntimeError("Archive tests require a separate database named cctv_test_...; never use DB_NAME.")
    return application_connect(settings.model_copy(update={"name": name}))


_archive_connection_patch = patch("app.archive_database.connect", isolated_archive_connect)
_archive_connection_patch.start()
_channel_scan_connection_patch = patch("app.channel_management.connect", isolated_archive_connect)
_channel_scan_connection_patch.start()
