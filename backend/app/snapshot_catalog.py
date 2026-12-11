"""Indexed SQL Server browsing metadata for the snapshot archive."""
from datetime import date, datetime, timezone
from contextlib import contextmanager
import hashlib
import json
import logging
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError

from app.inspection_reports import Item
from app.snapshot_analysis import AnalysisQueue, QueueError
from app.archive_database import ArchiveDatabase

if TYPE_CHECKING:
    from app.snapshot_batches import BatchReport


class SnapshotCatalog:
    def __init__(self, root: Path):
        self.root = root
        self.queue = AnalysisQueue(root)

    def ensure_imported(self) -> None:
        from app.snapshot_batches import BatchReport

        with self.queue.connection() as db:
            imported = db.execute("SELECT imported FROM dbo.snapshot_catalog_state WHERE id=1").fetchone()[0]
            pending = db.execute("SELECT TOP (1) 1 FROM dbo.snapshot_catalog_pending").fetchone()
            if imported and not pending:
                return
            if imported:
                # Another writer can repair the journal; browse the last committed index meanwhile.
                if not db.try_lock("cctv_snapshot_catalog"):
                    return
            else:
                db.lock("cctv_snapshot_catalog")
            imported = db.execute("SELECT imported FROM dbo.snapshot_catalog_state WHERE id=1").fetchone()[0]
            paths = ((self.root / "batches").glob("*/report.json") if not imported else
                     [self.root / "batches" / row[0] / "report.json"
                      for row in db.execute("SELECT id FROM dbo.snapshot_catalog_pending")])
            for path in paths:
                if not path.is_file():
                    continue
                report = BatchReport.model_validate_json(path.read_text("utf-8"))
                if path.parent.name != str(report.id):
                    raise ValueError("Snapshot report directory does not match its ID.")
                self._store(db, report)
            if not imported:
                db.execute("UPDATE dbo.snapshot_catalog_state SET imported=1 WHERE id=1")

    @staticmethod
    def _store(db: ArchiveDatabase, report: "BatchReport") -> None:
        from app.snapshot_batches import HONG_KONG

        identifier = str(report.id)
        day = report.started_at.astimezone(HONG_KONG).date().isoformat()
        values = (report.started_at.timestamp(), day, report.status, report.schedule_name,
                  report.summary().model_dump_json(),
                  len({(item.shop_code.strip(), item.region.strip()) for item in report.items if item.has_evidence}))
        existing = {row["id"]: row["digest"] for row in db.execute(
            "SELECT id, HASHBYTES('SHA2_256', item) AS digest FROM dbo.snapshot_items WHERE batch_id=?",
            (identifier,),
        )}
        items = []
        for item in report.items:
            serialized = item.model_dump_json()
            # HASHBYTES hashes SQL Server NVARCHAR values as UTF-16LE.
            if existing.get(str(item.id)) == hashlib.sha256(serialized.encode("utf-16le")).digest():
                continue
            items.append(dict(
                id=str(item.id), batch_id=identifier, shop=item.shop_code.strip(),
                region=item.region.strip(), recorder=item.recorder_index, channel=item.channel,
                camera=item.camera_name, saved=item.has_evidence, item=serialized,
                path=(Path("batches") / identifier / day / str(item.recorder_index) /
                      f"channel-{item.channel:03d}.jpeg").as_posix(),
                shop_search=item.shop_code.strip().casefold(), camera_search=item.camera_name.casefold(),
            ))
        merge = (
            "MERGE dbo.snapshot_items WITH (HOLDLOCK) AS target USING OPENJSON(?) WITH ("
            "id VARCHAR(36), batch_id VARCHAR(36), shop NVARCHAR(50), region NVARCHAR(20), "
            "recorder INT, channel INT, camera NVARCHAR(100), saved BIT, item NVARCHAR(MAX), "
            "path NVARCHAR(1024), shop_search NVARCHAR(100), camera_search NVARCHAR(200)) AS source "
            "ON target.id=source.id COLLATE Latin1_General_100_BIN2 "
            "WHEN MATCHED AND target.item COLLATE Latin1_General_100_BIN2<>"
            "source.item COLLATE Latin1_General_100_BIN2 THEN UPDATE SET "
            "shop=source.shop, region=source.region, recorder=source.recorder, channel=source.channel, "
            "camera=source.camera, saved=source.saved, item=source.item, path=source.path, "
            "shop_search=source.shop_search, camera_search=source.camera_search "
            "WHEN NOT MATCHED THEN INSERT "
            "(id,batch_id,shop,region,recorder,channel,camera,saved,item,path,shop_search,camera_search) "
            "VALUES(source.id,source.batch_id,source.shop,source.region,source.recorder,source.channel,"
            "source.camera,source.saved,source.item,source.path,source.shop_search,source.camera_search);"
        )
        for start in range(0, len(items), 500):
            db.execute(merge, (json.dumps(items[start:start + 500], ensure_ascii=False),))
        if report.email_alert:
            db.execute("IF NOT EXISTS (SELECT 1 FROM dbo.email_alert_batches WHERE batch_id=?) "
                       "INSERT INTO dbo.email_alert_batches(batch_id) VALUES(?)",
                       (identifier, identifier))
        db.execute(
            "UPDATE dbo.snapshot_batches SET started=?, day=?, status=?, schedule=?, summary=?, shops=? WHERE id=?; "
            "IF @@ROWCOUNT=0 INSERT INTO dbo.snapshot_batches(started,day,status,schedule,summary,shops,id) "
            "VALUES(?,?,?,?,?,?,?)", (*values, identifier, *values, identifier),
        )

    @contextmanager
    def writing(self, report: "BatchReport"):
        with self.queue.connection() as db:
            db.lock("cctv_snapshot_catalog")
            db.execute("IF NOT EXISTS (SELECT 1 FROM dbo.snapshot_catalog_pending WHERE id=?) "
                       "INSERT INTO dbo.snapshot_catalog_pending(id) VALUES(?)", (str(report.id), str(report.id)))
        yield
        with self.queue.connection() as db:
            db.lock("cctv_snapshot_catalog")
            self._store(db, report)
            # Only the writer clears this journal; a reader may run before file replacement.
            db.execute("DELETE FROM dbo.snapshot_catalog_pending WHERE id=?", (str(report.id),))

    def running_ids(self) -> list[UUID]:
        self.ensure_imported()
        with self.queue.connection() as db:
            return [UUID(row[0]) for row in db.execute(
                "SELECT id FROM dbo.snapshot_batches WHERE status='running'")]

    def unimported_channel_report_ids(self) -> list[UUID]:
        self.ensure_imported()
        with self.queue.connection() as db:
            return [UUID(row[0]) for row in db.execute(
                "SELECT b.id FROM dbo.snapshot_batches AS b WHERE b.status<>'running' "
                "AND NOT EXISTS (SELECT 1 FROM dbo.channel_imports AS i WHERE i.report_id=b.id)"
            )]

    def batches(self, page: int, page_size: int, source: str = "", schedule: str = "",
                status: str = "", from_date: date | None = None, to_date: date | None = None) -> dict:
        self.ensure_imported()
        clauses = ["1=1"]
        parameters: list[str] = []
        if source:
            clauses.append("schedule<>''" if source == "scheduled" else "schedule=''")
        for column, operator, value in (
            ("schedule", "=", schedule), ("status", "=", status),
            ("day", ">=", from_date.isoformat() if from_date else ""),
            ("day", "<=", to_date.isoformat() if to_date else ""),
        ):
            if value:
                clauses.append(f"{column}{operator}?")
                parameters.append(value)
        where = " AND ".join(clauses)
        with self.queue.connection() as db:
            total = db.execute(f"SELECT COUNT(*) FROM dbo.snapshot_batches WHERE {where}", parameters).fetchone()[0]
            rows = db.execute(
                f"SELECT summary FROM dbo.snapshot_batches WHERE {where} ORDER BY started DESC, id DESC "
                "OFFSET ? ROWS FETCH NEXT ? ROWS ONLY",
                (*parameters, (page - 1) * page_size, page_size),
            ).fetchall()
            schedules = [row[0] for row in db.execute(
                "SELECT DISTINCT schedule FROM dbo.snapshot_batches WHERE schedule<>'' ORDER BY schedule")]
        return dict(items=[json.loads(row[0]) for row in rows], total=total, page=page,
                    page_size=page_size, schedules=schedules)

    def batch(self, batch_id: UUID) -> dict:
        self.ensure_imported()
        with self.queue.connection() as db:
            row = db.execute("SELECT summary, shops FROM dbo.snapshot_batches WHERE id=?", (str(batch_id),)).fetchone()
        if row is None:
            raise HTTPException(404, "Snapshot batch not found.")
        return {**json.loads(row[0]), "shops": row[1]}

    def evidence(self, batch_id: UUID, item_id: UUID) -> Path:
        self.ensure_imported()
        with self.queue.connection() as db:
            row = db.execute("SELECT path FROM dbo.snapshot_items WHERE batch_id=? AND id=? AND saved=1",
                             (str(batch_id), str(item_id))).fetchone()
        if row is None:
            raise HTTPException(404, "Snapshot batch evidence not found.")
        path = self.root.joinpath(*PurePosixPath(row[0].replace("\\", "/")).parts).resolve()
        try:
            path.relative_to(self.root.resolve())
        except ValueError:
            raise HTTPException(404, "Snapshot batch evidence path is outside the archive.") from None
        if not path.is_file():
            raise HTTPException(404, "Snapshot batch evidence file is missing.")
        return path

    def gallery(self, batch_id: UUID, page: int, page_size: int, search: str = "",
                status: str = "", saved: bool = True,
                matching_shops: list[tuple[str, str]] | None = None) -> dict:
        batch = self.batch(batch_id)
        clauses = ["i.batch_id=?", "i.saved=?"]
        parameters: list[str | int] = [str(batch_id), int(saved)]
        query = search.strip().casefold()
        if query:
            fields = ["CHARINDEX(?,i.shop_search)>0", "CHARINDEX(?,i.camera_search)>0"]
            values: list[str | int] = [query, query]
            if query.isascii() and query.isdigit():
                fields = ["i.shop_search=?", "CAST(i.channel AS VARCHAR(12))=?"]
            else:
                compact = "".join(query.split())
                for prefix in ("recorder", "录像机", "錄影機"):
                    if any("0" <= char <= "9" for char in compact):
                        fields.append("(?+CAST(i.recorder AS NVARCHAR(12)))=?")
                        values.extend((prefix, compact))
                    else:
                        fields.append("CHARINDEX(?,?+CAST(i.recorder AS NVARCHAR(12)))>0")
                        values.extend((compact, prefix))
            if matching_shops:
                fields.append("EXISTS (SELECT 1 FROM OPENJSON(?) s WHERE "
                              "JSON_VALUE(s.value,'$[0]')=i.shop AND JSON_VALUE(s.value,'$[1]')=i.region)")
                values.append(json.dumps(matching_shops))
            clauses.append("(" + " OR ".join(fields) + ")")
            parameters.extend(values)
        if status == "not_analyzed":
            clauses.append("j.id IS NULL")
        elif status == "flagged":
            clauses.append("j.status='completed' AND JSON_VALUE(j.result,'$.outcome')='flagged'")
        elif status:
            clauses.append("j.status=?")
            parameters.append(status)
        join = "dbo.snapshot_items i LEFT JOIN dbo.snapshot_jobs j ON j.id=i.id AND j.source='batch:'+i.batch_id"
        where = " AND ".join(clauses)
        with self.queue.connection() as db:
            total = db.execute(f"SELECT COUNT(*) FROM {join} WHERE {where}", parameters).fetchone()[0]
            rows = db.execute(
                f"SELECT i.item, i.id FROM {join} WHERE {where} "
                "ORDER BY i.shop, i.region, i.recorder, i.channel, i.id OFFSET ? ROWS FETCH NEXT ? ROWS ONLY",
                (*parameters, (page - 1) * page_size, page_size),
            ).fetchall()
            jobs = []
            if rows:
                ids = [row["id"] for row in rows]
                jobs = db.execute(
                    f"SELECT id, status, result, message, available FROM dbo.snapshot_jobs WHERE source=? AND id IN ({','.join('?' for _ in ids)})",
                    (f"batch:{batch_id}", *ids),
                ).fetchall()
        return dict(items=[Item.model_validate_json(row["item"]) for row in rows],
                    jobs=[dict(id=row["id"], status=row["status"], message=row["message"],
                               retry_at=datetime.fromtimestamp(row["available"], timezone.utc) if row["available"] else None,
                               record=json.loads(row["result"]) if row["status"] == "completed" else None)
                          for row in jobs],
                    total=total, page=page, page_size=page_size, saved=batch["saved"],
                    shops=batch["shops"], unsaved=batch["total"] - batch["saved"])


if __name__ == "__main__":
    from app.recorder import RecorderSettings

    logging.basicConfig(level=logging.INFO)
    try:
        SnapshotCatalog(RecorderSettings().snapshot_dir).ensure_imported()
    except (OSError, ValueError, ValidationError, QueueError) as error:
        logging.error("Snapshot metadata import failed (%s).", type(error).__name__)
        raise SystemExit("Check archive access, free disk space and the saved batch reports.") from None
    print("Snapshot metadata is ready.")
