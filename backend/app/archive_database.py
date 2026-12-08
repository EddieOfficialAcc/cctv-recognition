"""Transactional SQL Server access for archive metadata and automation state."""
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

import pyodbc

from app.database import DatabaseSettings, connect

LEGACY_ARCHIVE_FILES = (
    "analysis.sqlite3", "checking-rules.sqlite3", "vision-config.sqlite3", "channel-exclusions.sqlite3",
)


class ArchiveMigrationRequired(RuntimeError):
    pass


def require_archive_migration(root: Path) -> None:
    if not any((root / name).is_file() for name in LEGACY_ARCHIVE_FILES):
        return
    with archive_connection() as db:
        if db.execute("SELECT 1 FROM dbo.archive_migrations WHERE name='legacy-archive-v1'").fetchone() is None:
            raise ArchiveMigrationRequired(
                "Legacy archive data requires migration. Stop all backends and run python -m app.migrate_archive_sqlserver."
            )


class ArchiveRow(Mapping[str, Any]):
    def __init__(self, names: Sequence[str], values: Sequence[Any]):
        self._names = tuple(names)
        self._values = tuple(values)

    def __getitem__(self, key: str | int) -> Any:
        if isinstance(key, int):
            return self._values[key]
        try:
            return self._values[self._names.index(key)]
        except ValueError:
            raise KeyError(key) from None

    def __iter__(self) -> Iterator[str]:
        return iter(self._names)

    def __len__(self) -> int:
        return len(self._names)


class ArchiveResult:
    def __init__(self, rows: list[ArchiveRow], rowcount: int):
        self.rows = iter(rows)
        self.rowcount = rowcount

    def fetchone(self) -> ArchiveRow | None:
        return next(self.rows, None)

    def fetchall(self) -> list[ArchiveRow]:
        return list(self.rows)

    def __iter__(self) -> Iterator[ArchiveRow]:
        while (row := self.fetchone()) is not None:
            yield row


class ArchiveDatabase:
    def __init__(self, connection: pyodbc.Connection):
        self.connection = connection

    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> ArchiveResult:
        with closing(self.connection.cursor()) as cursor:
            cursor.execute(sql, *parameters)
            rows: list[ArchiveRow] = []
            rowcount = -1
            while True:
                if cursor.description:
                    names = tuple(column[0] for column in cursor.description)
                    rows.extend(ArchiveRow(names, row) for row in cursor.fetchall())
                elif cursor.rowcount >= 0:
                    rowcount = cursor.rowcount
                if not cursor.nextset():
                    break
            return ArchiveResult(rows, rowcount)

    def executemany(self, sql: str, parameters: Sequence[Sequence[Any]]) -> None:
        if parameters:
            with closing(self.connection.cursor()) as cursor:
                cursor.executemany(sql, parameters)

    def lock(self, resource: str) -> None:
        result = self.execute(
            "DECLARE @result int; EXEC @result=sp_getapplock "
            "@Resource=?, @LockMode='Exclusive', @LockOwner='Transaction', @LockTimeout=5000; SELECT @result",
            (resource,),
        ).fetchone()
        if result is None or result[0] < 0:
            raise pyodbc.OperationalError("Could not acquire archive transaction lock.")

    def try_lock(self, resource: str) -> bool:
        result = self.execute(
            "DECLARE @result int; EXEC @result=sp_getapplock "
            "@Resource=?, @LockMode='Exclusive', @LockOwner='Transaction', @LockTimeout=0; SELECT @result",
            (resource,),
        ).fetchone()
        if result is not None and result[0] == -1:
            return False
        if result is None or result[0] < 0:
            raise pyodbc.OperationalError("Could not acquire archive transaction lock.")
        return True


@contextmanager
def archive_connection():
    with closing(connect(DatabaseSettings())) as connection:
        connection.autocommit = False
        db = ArchiveDatabase(connection)
        try:
            db.execute("SET NOCOUNT OFF; SET XACT_ABORT ON")
            yield db
            connection.commit()
        except Exception:
            connection.rollback()
            raise
