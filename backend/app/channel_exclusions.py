"""Persistent, recorder-specific channel exclusions shared by both capture modes."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
from typing import Literal

import pyodbc
from pydantic import BaseModel, Field, ValidationError

from app.archive_database import ArchiveMigrationRequired, archive_connection, require_archive_migration
from app.recorder import MAX_CHANNELS
from app.snapshot_storage import SnapshotStorageError

logger = logging.getLogger(__name__)


def recorder_key(shop: str, region: str, base: str) -> str:
    return hashlib.sha256(f"{region}\0{shop}\0{base}".encode("utf-8")).hexdigest()


class ChannelObservation(BaseModel):
    channel: int
    status: Literal["available", "not_found", "unverified"]
    message: str
    checked_at: datetime


class ChannelExclusionRequest(BaseModel):
    skip: bool = Field(strict=True)


class ChannelExclusions:
    def __init__(self, root: Path):
        self.root = root

    @contextmanager
    def _connection(self):
        try:
            require_archive_migration(self.root)
            with archive_connection() as connection:
                yield connection
        except ArchiveMigrationRequired as error:
            logger.error("%s", error)
            raise SnapshotStorageError(str(error)) from None
        except (pyodbc.Error, ValidationError) as error:
            logger.error("Channel exclusions storage failed (%s).", type(error).__name__)
            raise SnapshotStorageError("Channel exclusions could not be read or saved to the archive.") from None

    def get(self, key: str) -> dict[int, str]:
        with self._connection() as connection:
            return {row[0]: row[1] for row in connection.execute(
                "SELECT channel, reason FROM dbo.channel_exclusions WHERE recorder_key=?", (key,),
            )}

    def get_many(self, keys: set[str]) -> dict[str, dict[int, str]]:
        if not keys:
            return {}
        result: dict[str, dict[int, str]] = {}
        with self._connection() as connection:
            for row in connection.execute(
                "SELECT e.recorder_key, e.channel, e.reason FROM dbo.channel_exclusions AS e "
                "JOIN OPENJSON(?) WITH (recorder_key VARCHAR(64) '$') AS requested "
                "ON e.recorder_key=requested.recorder_key COLLATE Latin1_General_100_BIN2",
                (json.dumps(sorted(keys)),),
            ):
                result.setdefault(row[0], {})[row[1]] = row[2]
        return result

    def channels(self, key: str, quantity: int) -> list[int]:
        with self._connection() as connection:
            discovered = {row[0] for row in connection.execute(
                "SELECT channel FROM dbo.channel_observations WHERE recorder_key=? AND available_once=1", (key,),
            )}
        return sorted(set(range(1, quantity + 1)) | discovered)

    def observations(self, key: str) -> dict[int, ChannelObservation]:
        with self._connection() as connection:
            return {row[0]: ChannelObservation(channel=row[0], status=row[1], message=row[2], checked_at=row[3])
                    for row in connection.execute(
                        "SELECT channel, status, message, checked_at FROM dbo.channel_observations WHERE recorder_key=?",
                        (key,),
                    )}

    def inventory(self) -> tuple[dict[str, dict[int, ChannelObservation]], dict[str, dict[int, str]]]:
        observations: dict[str, dict[int, ChannelObservation]] = {}
        exclusions: dict[str, dict[int, str]] = {}
        with self._connection() as connection:
            for row in connection.execute(
                "SELECT recorder_key, channel, status, message, checked_at FROM dbo.channel_observations"
            ):
                observations.setdefault(row[0], {})[row[1]] = ChannelObservation(
                    channel=row[1], status=row[2], message=row[3], checked_at=row[4],
                )
            for row in connection.execute("SELECT recorder_key, channel, reason FROM dbo.channel_exclusions"):
                exclusions.setdefault(row[0], {})[row[1]] = row[2]
        return observations, exclusions

    def imported(self, report_id: str) -> bool:
        with self._connection() as connection:
            return connection.execute(
                "SELECT 1 FROM dbo.channel_imports WHERE report_id=?", (report_id,),
            ).fetchone() is not None

    def record_observations(self, entries: dict[str, list[ChannelObservation]], *, report_id: str | None = None) -> None:
        with self._connection() as connection:
            connection.lock("channel_observations")
            for key, items in entries.items():
                for item in items:
                    checked_at = item.checked_at.astimezone(timezone.utc).isoformat(timespec="microseconds")
                    row = connection.execute(
                        "SELECT status, message, checked_at, available_once FROM dbo.channel_observations "
                        "WITH (UPDLOCK, HOLDLOCK) WHERE recorder_key=? AND channel=?",
                        (key, item.channel),
                    ).fetchone()
                    available_once = item.status == "available"
                    if row is None:
                        connection.execute(
                            "INSERT INTO dbo.channel_observations "
                            "(recorder_key, channel, status, message, checked_at, available_once) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (key, item.channel, item.status, item.message[:1000], checked_at, available_once),
                        )
                    else:
                        previous = ChannelObservation(
                            channel=item.channel,
                            status=row["status"],
                            message=row["message"],
                            checked_at=row["checked_at"],
                        )
                        incoming_checked_at = item.checked_at.astimezone(timezone.utc)
                        latest = incoming_checked_at >= previous.checked_at
                        connection.execute(
                            "UPDATE dbo.channel_observations SET status=?, message=?, checked_at=?, available_once=? "
                            "WHERE recorder_key=? AND channel=?",
                            (
                                item.status if latest else row["status"],
                                item.message[:1000] if latest else row["message"],
                                checked_at if latest else row["checked_at"],
                                bool(row["available_once"]) or available_once,
                                key, item.channel,
                            ),
                        )
            if report_id is not None:
                connection.lock("channel_imports")
                imported = connection.execute(
                    "SELECT 1 FROM dbo.channel_imports WITH (UPDLOCK, HOLDLOCK) WHERE report_id=?",
                    (report_id,),
                ).fetchone()
                if imported is None:
                    connection.execute("INSERT INTO dbo.channel_imports (report_id) VALUES (?)", (report_id,))

    def set_skipped(self, key: str, channel: int, skip: bool) -> None:
        if not 1 <= channel <= MAX_CHANNELS:
            raise ValueError("Invalid channel number.")
        with self._connection() as connection:
            connection.lock("channel_exclusions")
            if skip:
                row = connection.execute(
                    "SELECT reason FROM dbo.channel_exclusions WITH (UPDLOCK, HOLDLOCK) "
                    "WHERE recorder_key=? AND channel=?",
                    (key, channel),
                ).fetchone()
                if row is None:
                    connection.execute(
                        "INSERT INTO dbo.channel_exclusions (recorder_key, channel, reason) VALUES (?, ?, 'user')",
                        (key, channel),
                    )
                else:
                    connection.execute(
                        "UPDATE dbo.channel_exclusions SET reason='user' WHERE recorder_key=? AND channel=?",
                        (key, channel),
                    )
            else:
                connection.execute(
                    "DELETE FROM dbo.channel_exclusions WHERE recorder_key=? AND channel=?", (key, channel),
                )

    def record_results(self, key: str, present: set[int], not_found: set[int], *, recheck: bool = False) -> None:
        # A working snapshot endpoint is required before a 404 can identify a missing channel.
        if not present:
            return
        with self._connection() as connection:
            connection.lock("channel_exclusions")
            reason_filter = "" if recheck else " AND reason='not_found'"
            connection.executemany(
                f"DELETE FROM dbo.channel_exclusions WHERE recorder_key=? AND channel=?{reason_filter}",
                [(key, channel) for channel in present],
            )
            for channel in not_found - present:
                row = connection.execute(
                    "SELECT 1 FROM dbo.channel_exclusions WITH (UPDLOCK, HOLDLOCK) "
                    "WHERE recorder_key=? AND channel=?",
                    (key, channel),
                ).fetchone()
                if row is None:
                    connection.execute(
                        "INSERT INTO dbo.channel_exclusions (recorder_key, channel, reason) "
                        "VALUES (?, ?, 'not_found')",
                        (key, channel),
                    )


def exclusion_message(reason: str) -> str:
    detail = "excluded by a user" if reason == "user" else "previously returned HTTP 404 on a working recorder"
    return f"Skipped: channel {detail}. Re-enable it or use Recheck skipped channels to retry."
