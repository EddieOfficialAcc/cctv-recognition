"""Shared operational branch snapshot and independent daily synchronizer."""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from http.client import HTTPException as HTTPClientError
import json
import logging
from pathlib import Path
from threading import Event, Thread
from typing import Annotated, Literal
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from zoneinfo import ZoneInfo

import pyodbc
from fastapi import APIRouter, Depends, HTTPException, Query
from holidays import country_holidays
from pydantic import BaseModel, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.archive_database import archive_connection
from app.auth import require_superuser

logger = logging.getLogger(__name__)
HK = ZoneInfo("Asia/Hong_Kong")
RUN_TIME = time(8)
PAGE_SIZE = 500
MAX_PAGES = 100
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
LOCK_RESOURCE = "operational-branches-sync"
BRANCH_SKIPPED = "Shop is not in the operational branch list."


class BranchUnavailable(RuntimeError):
    """The operational branch snapshot cannot safely be used."""


class BranchSyncError(RuntimeError):
    """The operational branch synchronization failed."""


class BranchSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="BRANCH_API_", env_file=Path(__file__).resolve().parents[1] / ".env",
        extra="ignore",
    )
    url: str = "http://192.168.1.198:8082/api/branches"
    token: SecretStr = SecretStr("")


class _SupportTokenSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SUPPORT_TICKET_", env_file=Path(__file__).resolve().parents[1] / ".env",
        extra="ignore",
    )
    token: SecretStr = SecretStr("")


class BranchStatus(BaseModel):
    configured: bool
    last_success_at: datetime | None
    shop_count: int
    last_error: str | None


@dataclass(frozen=True)
class Branch:
    code: str
    name: str
    active: bool


class BranchListItem(BaseModel):
    code: str
    name: str


class BranchPage(BaseModel):
    items: list[BranchListItem]
    total: int
    page: int
    page_size: int


def _token(settings: BranchSettings) -> str:
    return (settings.token.get_secret_value().strip()
            or _SupportTokenSettings().token.get_secret_value().strip())


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _db_time(value: datetime) -> datetime:
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


@lru_cache(maxsize=8)
def _holidays(year: int):
    return country_holidays("HK", years=[year], observed=True)


def _business_day(day: date) -> bool:
    return day.weekday() < 5 and day not in _holidays(day.year)


def _latest_deadline(now: datetime) -> datetime:
    local = now.astimezone(HK)
    day = local.date()
    if local.time().replace(tzinfo=None) < RUN_TIME:
        day -= timedelta(days=1)
    while not _business_day(day):
        day -= timedelta(days=1)
    return datetime.combine(day, RUN_TIME, HK).astimezone(timezone.utc)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _fetch_branches(url: str, token: str) -> list[Branch]:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("Invalid branch API URL")
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    codes: set[str] = set()
    branches: list[Branch] = []
    ids: set[str] = set()
    expected_total = expected_pages = expected_size = None
    page = 1
    while True:
        query = urlencode({"pagination[page]": page, "pagination[pageSize]": PAGE_SIZE})
        request = Request(urlunsplit((parts.scheme, parts.netloc, parts.path, query, "")),
                          headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
        with opener.open(request, timeout=30) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
        if len(body) > MAX_RESPONSE_BYTES:
            raise ValueError("Branch response too large")
        payload = json.loads(body)
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise ValueError("Invalid branch response")
        meta = payload.get("meta")
        pagination = meta.get("pagination") if isinstance(meta, dict) else None
        if not isinstance(pagination, dict):
            raise ValueError("Missing branch pagination")
        current, size, pages, total = (pagination.get(key) for key in ("page", "pageSize", "pageCount", "total"))
        if (any(type(value) is not int for value in (current, size, pages, total))
                or current != page or not 1 <= size <= PAGE_SIZE or not 1 <= pages <= MAX_PAGES
                or total < 1 or pages != (total + size - 1) // size):
            raise ValueError("Invalid branch pagination")
        if page == 1:
            expected_total, expected_pages, expected_size = total, pages, size
        if (total, pages, size) != (expected_total, expected_pages, expected_size):
            raise ValueError("Branch pagination changed")
        rows = payload["data"]
        if len(rows) != min(size, total - (page - 1) * size):
            raise ValueError("Incomplete branch page")
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("attributes"), dict):
                raise ValueError("Invalid branch")
            branch_id = row.get("id")
            if not ((type(branch_id) is int and branch_id > 0) or
                    (isinstance(branch_id, str) and branch_id.strip())):
                raise ValueError("Invalid branch ID")
            branch_id = str(branch_id)
            attributes = row["attributes"]
            code, enabled, name = attributes.get("code"), attributes.get("active"), attributes.get("name")
            if (not isinstance(code, str) or not code or code != code.strip()
                    or len(code.encode("utf-16-le")) > 100 or type(enabled) is not bool
                    or (name is not None and (not isinstance(name, str) or len(name.encode("utf-16-le")) > 512))
                    or code in codes or branch_id in ids):
                raise ValueError("Invalid or duplicate branch")
            codes.add(code)
            ids.add(branch_id)
            branches.append(Branch(code=code, name=name.strip() if name else "", active=enabled))
        if page == pages:
            return branches
        page += 1


def _read_state(db, *, hold: bool = False):
    hint = " WITH (HOLDLOCK)" if hold else ""
    row = db.execute(
        "SELECT last_attempt_at, last_success_at, last_error, last_scheduled_day, details_synced_at "
        f"FROM dbo.operational_branch_state{hint} WHERE id=1"
    ).fetchone()
    if row is None:
        raise BranchUnavailable("Operational branch state is unavailable.")
    return row


def available_shops() -> frozenset[str]:
    """Read one consistent snapshot, failing closed when it is stale or failed."""
    try:
        with archive_connection() as db:
            state = _read_state(db, hold=True)
            success = _as_utc(state["last_success_at"])
            if success is None:
                raise BranchUnavailable("Operational branches have not been synchronized.")
            if state["last_error"]:
                raise BranchUnavailable("The latest operational branch synchronization failed.")
            if success < _latest_deadline(_utc_now()):
                raise BranchUnavailable("Operational branch data is overdue for synchronization.")
            rows = db.execute("SELECT code FROM dbo.operational_branches").fetchall()
            return frozenset(row["code"] for row in rows)
    except (pyodbc.Error, ValidationError, OSError) as error:
        raise BranchUnavailable("Operational branch data is unavailable.") from error


def _status(settings: BranchSettings) -> BranchStatus:
    with archive_connection() as db:
        state = _read_state(db, hold=True)
        count = db.execute("SELECT COUNT(*) AS shop_count FROM dbo.operational_branches").fetchone()
        return BranchStatus(configured=bool(_token(settings)), last_success_at=_as_utc(state["last_success_at"]),
                            shop_count=count["shop_count"], last_error=state["last_error"])


def _refresh(settings: BranchSettings, scheduled_day: date | None = None) -> bool:
    """Return False if another process owns the session lock or the day was claimed."""
    with archive_connection() as db:
        lock = db.execute(
            "DECLARE @result int; EXEC @result=sp_getapplock @Resource=?, "
            "@LockMode='Exclusive', @LockOwner='Session', @LockTimeout=0; SELECT @result",
            (LOCK_RESOURCE,),
        ).fetchone()
        if lock is not None and lock[0] == -1:
            return False
        if lock is None or lock[0] < 0:
            raise pyodbc.OperationalError("Could not acquire branch synchronization lock.")
        try:
            state = _read_state(db)
            if scheduled_day is not None and state["last_scheduled_day"] == scheduled_day:
                return False
            db.execute(
                "UPDATE dbo.operational_branch_state SET last_attempt_at=?, "
                "last_error=?, last_scheduled_day=COALESCE(?, last_scheduled_day) WHERE id=1",
                (_db_time(_utc_now()), "Synchronization did not complete.", scheduled_day),
            )
            db.connection.commit()
            try:
                token = _token(settings)
                if not token:
                    raise BranchSyncError("Operational branch integration is not configured.")
                shops = _fetch_branches(settings.url, token)
            except (OSError, ValueError, HTTPClientError, BranchSyncError) as error:
                db.execute("UPDATE dbo.operational_branch_state SET last_error=? WHERE id=1",
                           ("Branch synchronization failed.",))
                db.connection.commit()
                logger.warning("Operational branch synchronization failed (%s).", type(error).__name__)
                if isinstance(error, BranchSyncError):
                    raise
                raise BranchSyncError("Operational branch synchronization failed.") from None
            db.execute("UPDATE dbo.operational_branch_state SET last_error=last_error WHERE id=1")
            db.execute("DELETE FROM dbo.operational_branches")
            db.execute("DELETE FROM dbo.closed_branches")
            db.executemany("INSERT INTO dbo.operational_branches(code, name) VALUES(?, ?)",
                           [(shop.code, shop.name) for shop in shops if shop.active])
            db.executemany("INSERT INTO dbo.closed_branches(code, name) VALUES(?, ?)",
                           [(shop.code, shop.name) for shop in shops if not shop.active])
            synced_at = _db_time(_utc_now())
            db.execute("UPDATE dbo.operational_branch_state SET last_success_at=?, last_error=NULL, details_synced_at=? WHERE id=1",
                       (synced_at, synced_at))
            db.connection.commit()
            return True
        finally:
            db.connection.rollback()
            db.execute("EXEC sp_releaseapplock @Resource=?, @LockOwner='Session'", (LOCK_RESOURCE,))
            db.connection.commit()


class BranchScheduler:
    def __init__(self):
        self._stop = Event()
        self._thread = Thread(target=self._run, name="operational-branches", daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=35)

    def _run(self):
        completed_day = None
        while not self._stop.is_set():
            try:
                now = _utc_now().astimezone(HK)
                if (now.time().replace(tzinfo=None) >= RUN_TIME and _business_day(now.date())
                        and completed_day != now.date()):
                    try:
                        if _refresh(BranchSettings(), now.date()):
                            completed_day = now.date()
                        else:
                            with archive_connection() as db:
                                if _read_state(db)["last_scheduled_day"] == now.date():
                                    completed_day = now.date()
                    except BranchSyncError as error:
                        completed_day = now.date()
                        logger.warning("Operational branch scheduler failed (%s).", type(error).__name__)
            except (pyodbc.Error, ValidationError, OSError, BranchUnavailable) as error:
                logger.warning("Operational branch scheduler failed (%s).", type(error).__name__)
            self._stop.wait(60)


router = APIRouter(prefix="/api/operational-branches", tags=["operational branches"],
                   dependencies=[Depends(require_superuser)])


@router.get("", response_model=BranchStatus)
def branch_status() -> BranchStatus:
    try:
        return _status(BranchSettings())
    except (pyodbc.Error, ValidationError, OSError, BranchUnavailable):
        raise HTTPException(503, "Operational branch status is unavailable.") from None


@router.get("/shops", response_model=BranchPage)
def list_branches(
    status: Literal["active", "closed"],
    page: Annotated[int, Query(ge=1, le=2147483647)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    search: Annotated[str, Query(max_length=100)] = "",
) -> BranchPage:
    try:
        with archive_connection() as db:
            state = _read_state(db, hold=True)
            if (state["details_synced_at"] is None
                    or state["details_synced_at"] != state["last_success_at"]):
                raise BranchUnavailable("Refresh branches to load shop details.")
            term = search.strip()
            table = "dbo.operational_branches" if status == "active" else "dbo.closed_branches"
            where = ("(?='' OR CHARINDEX(?, code COLLATE Latin1_General_100_CI_AS)>0 "
                     "OR CHARINDEX(?, name COLLATE Latin1_General_100_CI_AS)>0)")
            parameters = (term, term, term)
            total = db.execute(f"SELECT COUNT(*) AS total FROM {table} WHERE {where}",
                               parameters).fetchone()["total"]
            rows = db.execute(
                f"SELECT code, name FROM {table} WHERE {where} ORDER BY code "
                "OFFSET ? ROWS FETCH NEXT ? ROWS ONLY",
                (*parameters, (page - 1) * page_size, page_size),
            ).fetchall()
            return BranchPage(items=[BranchListItem(code=row["code"], name=row["name"]) for row in rows],
                              total=total, page=page, page_size=page_size)
    except BranchUnavailable as error:
        raise HTTPException(503, str(error)) from None
    except (pyodbc.Error, ValidationError, OSError):
        raise HTTPException(503, "Operational branch list is unavailable.") from None


@router.post("/refresh", response_model=BranchStatus)
def refresh_branches() -> BranchStatus:
    try:
        settings = BranchSettings()
        if not _refresh(settings):
            raise HTTPException(409, "Operational branch synchronization is already running.")
        return _status(settings)
    except BranchSyncError as error:
        raise HTTPException(503, str(error)) from None
    except (pyodbc.Error, ValidationError, OSError, BranchUnavailable):
        raise HTTPException(503, "Operational branch synchronization is unavailable.") from None
