from contextlib import closing
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pyodbc
from pydantic import ValidationError

from app.database import DatabaseSettings, connect
from app.recognition_models import (
    RecognitionCheck, RecognitionPage, RecognitionRecord, RecognitionSummary,
    ReviewHistoryEntry, ReviewHistoryPage, ReviewUpdate,
)

COLUMNS = (
    "id, shop_code, camera_name, region, filename, uploaded_at, captured_at, "
    "width, height, outcome, review_status, review_note, reviewed_at, analyzer_version, reviewed_by"
)
FIELD_NAMES = [column.strip() for column in COLUMNS.split(",")]
LATEST_RECORDS = (
    f"WITH latest_records AS (SELECT {COLUMNS}, "
    "ROW_NUMBER() OVER (PARTITION BY shop_code, region, camera_name "
    "ORDER BY COALESCE(captured_at, uploaded_at) DESC, uploaded_at DESC, id DESC) AS record_rank "
    "FROM dbo.recognition_records)"
)


def recorder_identifier(fingerprint: bytes) -> str:
    with closing(connect(DatabaseSettings())) as connection:
        connection.autocommit = False
        try:
            with closing(connection.cursor()) as cursor:
                row = cursor.execute(
                    "SELECT id FROM dbo.inspection_recorder_identities WITH (UPDLOCK, HOLDLOCK) "
                    "WHERE fingerprint=?", pyodbc.Binary(fingerprint),
                ).fetchone()
                identifier = str(row[0]) if row else str(uuid4())
                if row is None:
                    cursor.execute(
                        "INSERT INTO dbo.inspection_recorder_identities (fingerprint, id) VALUES (?, ?)",
                        pyodbc.Binary(fingerprint), identifier,
                    )
            connection.commit()
            return identifier
        except pyodbc.Error:
            connection.rollback()
            raise


def _records(cursor: pyodbc.Cursor, rows: list[pyodbc.Row]) -> list[RecognitionRecord]:
    if not rows:
        return []
    placeholders = ",".join("?" for _ in rows)
    check_rows = cursor.execute(
        f"SELECT record_id, category, status, explanation FROM dbo.recognition_checks "
        f"WHERE record_id IN ({placeholders})",
        *(str(row[0]) for row in rows),
    ).fetchall()
    checks: dict[str, list[RecognitionCheck]] = {}
    for row in check_rows:
        checks.setdefault(str(row[0]).lower(), []).append(RecognitionCheck(
            category=row[1], status=row[2], explanation=row[3],
        ))
    result = []
    for row in rows:
        values = dict(zip(FIELD_NAMES, row))
        for field in ("uploaded_at", "captured_at", "reviewed_at"):
            if values[field] is not None:
                values[field] = values[field].replace(tzinfo=timezone.utc)
        values["checks"] = sorted(
            checks.get(str(row[0]).lower(), []),
            key=lambda check: ("signal", "timestamp", "scene").index(check.category),
        )
        result.append(RecognitionRecord.model_validate(values))
    return result


def save_record(record: RecognitionRecord, evidence: bytes) -> None:
    with closing(connect(DatabaseSettings())) as connection:
        connection.autocommit = False
        try:
            with closing(connection.cursor()) as cursor:
                cursor.execute(
                    f"INSERT INTO dbo.recognition_records ({COLUMNS}, evidence) "
                    f"VALUES ({','.join('?' for _ in range(len(FIELD_NAMES) + 1))})",
                    str(record.id), record.shop_code, record.camera_name, record.region,
                    record.filename, record.uploaded_at.replace(tzinfo=None),
                    record.captured_at.astimezone(timezone.utc).replace(tzinfo=None)
                    if record.captured_at else None,
                    record.width, record.height, record.outcome, record.review_status,
                    record.review_note, record.reviewed_at, record.analyzer_version, record.reviewed_by,
                    pyodbc.Binary(evidence),
                )
                for check in record.checks:
                    cursor.execute(
                        "INSERT INTO dbo.recognition_checks "
                        "(record_id, category, status, explanation) VALUES (?, ?, ?, ?)",
                        str(record.id), check.category, check.status, check.explanation,
                    )
            connection.commit()
        except pyodbc.Error:
            connection.rollback()
            raise


def list_records(
    page: int, page_size: int, search: str, outcome: str | None,
    review_status: str | None, region: str | None,
) -> RecognitionPage:
    clauses, parameters = [], []
    if search:
        clauses.append("(CHARINDEX(?, shop_code) > 0 OR CHARINDEX(?, camera_name) > 0 "
                       "OR CHARINDEX(?, filename) > 0)")
        parameters.extend([search] * 3)
    for column, value in (("outcome", outcome), ("review_status", review_status), ("region", region)):
        if value:
            clauses.append(f"{column} = ?")
            parameters.append(value)
    where = " AND " + " AND ".join(clauses) if clauses else ""
    with closing(connect(DatabaseSettings())) as connection:
        with closing(connection.cursor()) as cursor:
            summary_row = cursor.execute(
                LATEST_RECORDS +
                " SELECT COUNT(*), COALESCE(SUM(CASE WHEN outcome='flagged' THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN outcome='needs_review' THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN review_status='new' THEN 1 ELSE 0 END),0) "
                "FROM latest_records WHERE record_rank = 1"
            ).fetchone()
            summary = RecognitionSummary(
                total=summary_row[0], flagged=summary_row[1],
                needs_review=summary_row[2], unreviewed=summary_row[3],
            )
            total = cursor.execute(
                LATEST_RECORDS + " SELECT COUNT(*) FROM latest_records WHERE record_rank = 1" + where,
                *parameters,
            ).fetchone()[0]
            rows = cursor.execute(
                LATEST_RECORDS + f" SELECT {COLUMNS} FROM latest_records WHERE record_rank = 1{where} "
                "ORDER BY uploaded_at DESC, id DESC OFFSET ? ROWS FETCH NEXT ? ROWS ONLY",
                *parameters, (page - 1) * page_size, page_size,
            ).fetchall()
            records = _records(cursor, rows)
    return RecognitionPage(
        records=records, total=total, page=page, page_size=page_size, summary=summary,
    )


def get_record(record_id: UUID) -> RecognitionRecord | None:
    with closing(connect(DatabaseSettings())) as connection:
        with closing(connection.cursor()) as cursor:
            rows = cursor.execute(
                f"SELECT {COLUMNS} FROM dbo.recognition_records WHERE id = ?", str(record_id),
            ).fetchall()
            records = _records(cursor, rows)
            return records[0] if records else None


def delete_records(record_id: UUID | None = None) -> int:
    where = " WHERE id = ?" if record_id is not None else ""
    legacy_baseline_where = " WHERE record_id = ?" if record_id is not None else ""
    parameters = (str(record_id),) if record_id is not None else ()
    with closing(connect(DatabaseSettings())) as connection:
        connection.autocommit = False
        try:
            with closing(connection.cursor()) as cursor:
                cursor.execute(
                    "IF OBJECT_ID(N'dbo.recognition_baselines', N'U') IS NOT NULL "
                    "DELETE FROM dbo.recognition_baselines" + legacy_baseline_where,
                    *parameters,
                )
                row = cursor.execute(
                    "SET NOCOUNT ON; DECLARE @deleted TABLE (id UNIQUEIDENTIFIER); "
                    "DELETE FROM dbo.recognition_records OUTPUT deleted.id INTO @deleted" + where + "; "
                    "SELECT COUNT(*) FROM @deleted", *parameters,
                ).fetchone()
                count = int(row[0])
            connection.commit()
            return count
        except pyodbc.Error:
            connection.rollback()
            raise


def get_evidence(record_id: UUID) -> bytes | None:
    with closing(connect(DatabaseSettings())) as connection:
        with closing(connection.cursor()) as cursor:
            row = cursor.execute(
                "SELECT evidence FROM dbo.recognition_records WHERE id = ?", str(record_id),
            ).fetchone()
            return bytes(row[0]) if row else None


def get_burst_info(record_id: UUID) -> tuple[int, float] | None:
    with closing(connect(DatabaseSettings())) as connection:
        with closing(connection.cursor()) as cursor:
            row = cursor.execute(
                "SELECT COUNT(f.frame_index), MAX(f.duration_seconds) "
                "FROM dbo.recognition_records r LEFT JOIN dbo.recognition_burst_frames f "
                "ON r.id = f.record_id WHERE r.id = ? GROUP BY r.id",
                str(record_id),
            ).fetchone()
            return (int(row[0]) + 1, float(row[1])) if row and row[0] else None


def get_burst_frame(record_id: UUID, frame_index: int) -> bytes | None:
    with closing(connect(DatabaseSettings())) as connection:
        with closing(connection.cursor()) as cursor:
            row = cursor.execute(
                "SELECT evidence FROM dbo.recognition_burst_frames WHERE record_id = ? AND frame_index = ?",
                str(record_id), frame_index,
            ).fetchone()
            return bytes(row[0]) if row else None


def list_review_history(record_id: UUID, page: int, page_size: int) -> ReviewHistoryPage | None:
    with closing(connect(DatabaseSettings())) as connection:
        with closing(connection.cursor()) as cursor:
            if cursor.execute(
                "SELECT id FROM dbo.recognition_records WHERE id = ?", str(record_id),
            ).fetchone() is None:
                return None
            total = cursor.execute(
                "SELECT COUNT(*) FROM dbo.recognition_review_history WHERE record_id = ?", str(record_id),
            ).fetchone()[0]
            rows = cursor.execute(
                "SELECT id, reviewed_by, saved_at, review_status, review_note "
                "FROM dbo.recognition_review_history WHERE record_id = ? "
                "ORDER BY saved_at DESC, id DESC OFFSET ? ROWS FETCH NEXT ? ROWS ONLY",
                str(record_id), (page - 1) * page_size, page_size,
            ).fetchall()
            return ReviewHistoryPage(
                entries=[
                    ReviewHistoryEntry(
                        id=row[0], reviewed_by=row[1], saved_at=row[2].replace(tzinfo=timezone.utc),
                        review_status=row[3], review_note=row[4],
                    )
                    for row in rows
                ],
                total=total, page=page, page_size=page_size,
            )


def update_review(record_id: UUID, update: ReviewUpdate, username: str) -> RecognitionRecord | None:
    with closing(connect(DatabaseSettings())) as connection:
        connection.autocommit = False
        try:
            with closing(connection.cursor()) as cursor:
                if cursor.execute(
                    "SELECT id FROM dbo.recognition_records WITH (UPDLOCK, ROWLOCK) WHERE id = ?",
                    str(record_id),
                ).fetchone() is None:
                    connection.rollback()
                    return None
                saved_at = datetime.now(timezone.utc).replace(tzinfo=None)
                note = update.note.strip()
                cursor.execute(
                    "UPDATE dbo.recognition_records SET review_status = ?, review_note = ?, "
                    "reviewed_at = ?, reviewed_by = ? WHERE id = ?",
                    update.status, note, saved_at if update.status != "new" else None, username, str(record_id),
                )
                cursor.execute(
                    "INSERT INTO dbo.recognition_review_history "
                    "(id, record_id, reviewed_by, saved_at, review_status, review_note) VALUES (?, ?, ?, ?, ?, ?)",
                    str(uuid4()), str(record_id), username, saved_at, update.status, note,
                )
                rows = cursor.execute(
                    f"SELECT {COLUMNS} FROM dbo.recognition_records WHERE id = ?", str(record_id),
                ).fetchall()
                record = _records(cursor, rows)[0]
            connection.commit()
            return record
        except (pyodbc.Error, ValidationError):
            connection.rollback()
            raise
