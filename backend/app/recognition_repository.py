from contextlib import closing
from datetime import timezone
import json
from uuid import UUID, uuid4

import pyodbc

from app.database import DatabaseSettings, connect
from app.recognition_models import (
    RecognitionCheck, RecognitionPage, RecognitionRecord, RecognitionSummary,
)

COLUMNS = (
    "id, shop_code, camera_name, region, filename, uploaded_at, captured_at, "
    "width, height, outcome, analyzer_version"
)
FIELD_NAMES = [column.strip() for column in COLUMNS.split(",")]
LATEST_RECORDS = (
    f"WITH latest_records AS (SELECT {COLUMNS}, "
    "ROW_NUMBER() OVER (PARTITION BY shop_code, region, camera_name "
    "ORDER BY COALESCE(captured_at, uploaded_at) DESC, uploaded_at DESC, id DESC) AS record_rank "
    "FROM dbo.recognition_records)"
)
RECORD_METADATA = (
    " OUTER APPLY (SELECT COALESCE(i.batch_id, CASE WHEN j.source LIKE 'batch:%' "
    "THEN LOWER(CONVERT(VARCHAR(36), TRY_CONVERT(UNIQUEIDENTIFIER, SUBSTRING(j.source, 7, 36)))) "
    "COLLATE Latin1_General_100_BIN2 END) AS batch_id "
    "FROM (SELECT 1 AS n) x LEFT JOIN dbo.snapshot_items i ON i.id="
    "LOWER(CONVERT(VARCHAR(36), r.id)) COLLATE Latin1_General_100_BIN2 "
    "LEFT JOIN dbo.snapshot_jobs j ON j.id="
    "LOWER(CONVERT(VARCHAR(36), r.id)) COLLATE Latin1_General_100_BIN2) source "
    "LEFT JOIN dbo.snapshot_batches b ON b.id=source.batch_id"
)
RECORD_SELECT = ", ".join(f"r.{field}" for field in FIELD_NAMES) + ", source.batch_id, b.schedule"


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
        if len(row) > len(FIELD_NAMES):
            values["batch_id"], values["schedule_name"] = row[len(FIELD_NAMES):len(FIELD_NAMES) + 2]
        for field in ("uploaded_at", "captured_at"):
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
                    record.width, record.height, record.outcome, record.analyzer_version,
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
    region: str | None, latest_only: bool = False,
) -> RecognitionPage:
    clauses, parameters = [], []
    if search:
        from app.snapshot_batches import _matching_snapshot_shops

        shops = _matching_snapshot_shops(search)
        fields = ["CHARINDEX(?, r.shop_code) > 0", "CHARINDEX(?, r.camera_name) > 0",
                  "CHARINDEX(?, r.filename) > 0"]
        parameters.extend([search] * 3)
        if shops:
            fields.append("EXISTS (SELECT 1 FROM OPENJSON(?) s WHERE "
                          "JSON_VALUE(s.value,'$[0]')=r.shop_code AND JSON_VALUE(s.value,'$[1]')=r.region)")
            parameters.append(json.dumps(shops))
        clauses.append("(" + " OR ".join(fields) + ")")
    for column, value in (("outcome", outcome), ("region", region)):
        if value:
            clauses.append(f"r.{column} = ?")
            parameters.append(value)
    clauses.insert(0, "r.record_rank = 1" if latest_only else "1=1")
    where = " WHERE " + " AND ".join(clauses)
    source = LATEST_RECORDS + " " if latest_only else ""
    table = "latest_records" if latest_only else "dbo.recognition_records"
    scope = " WHERE record_rank = 1" if latest_only else ""
    with closing(connect(DatabaseSettings())) as connection:
        with closing(connection.cursor()) as cursor:
            summary_row = cursor.execute(
                source +
                " SELECT COUNT(*), COALESCE(SUM(CASE WHEN outcome='flagged' THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN outcome='needs_review' THEN 1 ELSE 0 END),0) "
                f"FROM {table}{scope}"
            ).fetchone()
            summary = RecognitionSummary(
                total=summary_row[0], flagged=summary_row[1],
                needs_review=summary_row[2],
            )
            total = cursor.execute(
                source + f"SELECT COUNT(*) FROM {table} r" + where,
                *parameters,
            ).fetchone()[0]
            rows = cursor.execute(
                source + f"SELECT {RECORD_SELECT} FROM {table} r" + RECORD_METADATA + where +
                " ORDER BY COALESCE(r.captured_at, r.uploaded_at) DESC, r.uploaded_at DESC, r.id DESC "
                "OFFSET ? ROWS FETCH NEXT ? ROWS ONLY",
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
                f"SELECT {RECORD_SELECT} FROM dbo.recognition_records r" + RECORD_METADATA + " WHERE r.id = ?", str(record_id),
            ).fetchall()
            records = _records(cursor, rows)
            return records[0] if records else None


def check_support_ticket_storage(record_id: UUID) -> bool:
    with closing(connect(DatabaseSettings())) as connection:
        with closing(connection.cursor()) as cursor:
            return cursor.execute(
                "SELECT support_ticket_created_at FROM dbo.recognition_records WHERE id = ?", str(record_id),
            ).fetchone() is not None


def mark_support_ticket_created(record_id: UUID) -> bool:
    with closing(connect(DatabaseSettings())) as connection:
        with closing(connection.cursor()) as cursor:
            cursor.execute(
                "UPDATE dbo.recognition_records SET support_ticket_created_at = "
                "COALESCE(support_ticket_created_at, SYSUTCDATETIME()) WHERE id = ?",
                str(record_id),
            )
            return cursor.rowcount == 1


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
