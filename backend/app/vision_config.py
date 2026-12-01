from contextlib import closing, contextmanager
import json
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


class VisionConnection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True)

    endpoint: str = Field(min_length=1, max_length=2048)
    deployment: str = Field(min_length=1, max_length=200)
    api_key: SecretStr | None = None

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


class VisionConfigUpdate(VisionConnection):
    revision: int = Field(strict=True, ge=0)
    dual_verification: bool = Field(default=False, strict=True)
    secondary: VisionConnection | None = None


class VisionConnectionPage(BaseModel):
    endpoint: str
    deployment: str
    configured: bool


class VisionConfigPage(VisionConnectionPage):
    revision: int
    dual_verification: bool = False
    secondary: VisionConnectionPage | None = None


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
                    db.execute("BEGIN IMMEDIATE")
                    db.execute("CREATE TABLE IF NOT EXISTS vision_config ("
                               "id INTEGER PRIMARY KEY CHECK(id=1), endpoint TEXT NOT NULL, "
                               "deployment TEXT NOT NULL, api_key TEXT, revision INTEGER NOT NULL)")
                    columns = {row["name"] for row in db.execute("PRAGMA table_info(vision_config)")}
                    if "dual_verification" not in columns:
                        db.execute("ALTER TABLE vision_config ADD COLUMN dual_verification INTEGER NOT NULL DEFAULT 0")
                    if "secondary" not in columns:
                        db.execute("ALTER TABLE vision_config ADD COLUMN secondary TEXT")
                    db.commit()
                yield db
        except (OSError, sqlite3.Error, ValidationError) as error:
            logger.error("Vision configuration storage failed (%s).", type(error).__name__)
            raise VisionConfigError("Vision configuration storage unavailable.") from None

    def get(self):
        if not self.path.exists():
            return None
        with self._connection() as db:
            row = db.execute("SELECT * FROM vision_config WHERE id=1").fetchone()
            if row is None:
                return None
            values = dict(row)
            values.pop("id")
            secondary = values.pop("secondary", None)
            values["dual_verification"] = bool(values.get("dual_verification", False))
            return VisionConfigUpdate(
                **values, secondary=VisionConnection.model_validate_json(secondary) if secondary else None,
            )

    def save(self, update: VisionConfigUpdate, default_endpoint: str):
        with self._connection(create=True) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM vision_config WHERE id=1").fetchone()
            revision = row["revision"] if row else 0
            if revision != update.revision:
                raise VisionConfigConflict("Vision configuration changed. Reload before saving.")
            previous_endpoint = row["endpoint"] if row else default_endpoint.rstrip("/")
            if update.endpoint != previous_endpoint and update.api_key is None:
                raise VisionConfigKeyRequired("A new API key is required when changing the endpoint.")
            key = update.api_key.get_secret_value() if update.api_key is not None else (row["api_key"] if row else None)
            previous_secondary = VisionConnection.model_validate_json(row["secondary"]) if row and row["secondary"] else None
            secondary = update.secondary if "secondary" in update.model_fields_set else previous_secondary
            dual = update.dual_verification if "dual_verification" in update.model_fields_set else bool(
                row["dual_verification"] if row else False
            )
            if secondary is not None:
                if secondary.api_key is None:
                    if previous_secondary is None or secondary.endpoint != previous_secondary.endpoint:
                        raise VisionConfigKeyRequired("A new API key is required for the secondary endpoint.")
                    secondary = secondary.model_copy(update={"api_key": previous_secondary.api_key})
                if secondary.api_key is None:
                    raise VisionConfigKeyRequired("The secondary API key is required.")
            if dual and (secondary is None or (secondary.endpoint, secondary.deployment) == (update.endpoint, update.deployment)):
                raise VisionConfigKeyRequired("Dual verification requires a different secondary endpoint or model.")
            secondary_json = None
            if secondary is not None and secondary.api_key is not None:
                secondary_json = json.dumps({
                    "endpoint": secondary.endpoint, "deployment": secondary.deployment,
                    "api_key": secondary.api_key.get_secret_value(),
                })
            db.execute(
                "INSERT INTO vision_config(id, endpoint, deployment, api_key, revision, dual_verification, secondary) "
                "VALUES(1, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                "endpoint=excluded.endpoint, deployment=excluded.deployment, "
                "api_key=excluded.api_key, revision=excluded.revision, "
                "dual_verification=excluded.dual_verification, secondary=excluded.secondary",
                (update.endpoint, update.deployment, key, revision + 1, dual, secondary_json),
            )
        return VisionConfigUpdate(endpoint=update.endpoint, deployment=update.deployment,
                                  api_key=key, revision=revision + 1, dual_verification=dual, secondary=secondary)


def vision_store() -> VisionConfigStore:
    from app.recorder import RecorderSettings
    return VisionConfigStore(RecorderSettings().snapshot_dir)
