from contextlib import closing, contextmanager
import logging
import os
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator

logger = logging.getLogger(__name__)


class VisionConfigError(RuntimeError):
    pass


class VisionConfigConflict(RuntimeError):
    pass


class VisionConfigKeyRequired(RuntimeError):
    pass


class VisionConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True)

    endpoint: str = Field(min_length=1, max_length=2048)
    deployment: str = Field(min_length=1, max_length=200)
    api_key: SecretStr | None = None
    revision: int = Field(strict=True, ge=0)

    @field_validator("endpoint")
    @classmethod
    def valid_endpoint(cls, value: str) -> str:
        try:
            url = urlsplit(value)
            port = url.port
            if (url.scheme != "https" or not url.hostname or url.username or url.password
                    or url.query or url.fragment or any(c.isspace() or ord(c) < 32 for c in value)):
                raise ValueError
            if port is not None and not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            raise ValueError("Endpoint must be an HTTPS URL without credentials or query parameters.") from None
        return value.rstrip("/")

    @field_validator("api_key")
    @classmethod
    def valid_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            key = value.get_secret_value()
            if not key.strip() or len(key) > 4096 or any(ord(c) < 32 or ord(c) > 126 for c in key):
                raise ValueError("API key must contain printable ASCII characters.")
        return value


class VisionConfigPage(BaseModel):
    endpoint: str
    deployment: str
    configured: bool
    revision: int


class VisionConfigStore:
    def __init__(self, root: Path):
        self.path = root / "vision-config.sqlite3"

    @contextmanager
    def _connection(self, create: bool = False):
        try:
            if create:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
                os.close(fd)
            with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
                db.row_factory = sqlite3.Row
                if create:
                    db.execute("CREATE TABLE IF NOT EXISTS vision_config ("
                               "id INTEGER PRIMARY KEY CHECK(id=1), endpoint TEXT NOT NULL, "
                               "deployment TEXT NOT NULL, api_key TEXT, revision INTEGER NOT NULL)")
                yield db
        except (OSError, sqlite3.Error, ValidationError) as error:
            logger.error("Vision configuration storage failed (%s).", type(error).__name__)
            raise VisionConfigError("Vision configuration storage unavailable.") from None

    def get(self):
        if not self.path.exists():
            return None
        with self._connection() as db:
            row = db.execute("SELECT endpoint, deployment, api_key, revision FROM vision_config WHERE id=1").fetchone()
            if row is None:
                return None
            return VisionConfigUpdate(**dict(row))

    def save(self, update: VisionConfigUpdate, default_endpoint: str):
        with self._connection(create=True) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT endpoint, api_key, revision FROM vision_config WHERE id=1").fetchone()
            revision = row["revision"] if row else 0
            if revision != update.revision:
                raise VisionConfigConflict("Vision configuration changed. Reload before saving.")
            previous_endpoint = row["endpoint"] if row else default_endpoint.rstrip("/")
            if update.endpoint != previous_endpoint and update.api_key is None:
                raise VisionConfigKeyRequired("A new API key is required when changing the endpoint.")
            key = update.api_key.get_secret_value() if update.api_key is not None else (row["api_key"] if row else None)
            db.execute(
                "INSERT INTO vision_config VALUES(1, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                "endpoint=excluded.endpoint, deployment=excluded.deployment, "
                "api_key=excluded.api_key, revision=excluded.revision",
                (update.endpoint, update.deployment, key, revision + 1),
            )
        return VisionConfigUpdate(endpoint=update.endpoint, deployment=update.deployment,
                                  api_key=key, revision=revision + 1)


def vision_store() -> VisionConfigStore:
    from app.recorder import RecorderSettings
    return VisionConfigStore(RecorderSettings().snapshot_dir)
