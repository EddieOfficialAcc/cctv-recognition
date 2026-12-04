from contextlib import contextmanager
import json
import logging
from pathlib import Path
from urllib.parse import urlsplit

import pyodbc
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator

from app.archive_database import ArchiveMigrationRequired, archive_connection, require_archive_migration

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
        self.root = root

    @contextmanager
    def _connection(self):
        try:
            require_archive_migration(self.root)
            with archive_connection() as db:
                yield db
        except ArchiveMigrationRequired as error:
            logger.error("%s", error)
            raise VisionConfigError(str(error)) from None
        except (pyodbc.Error, ValidationError) as error:
            logger.error("Vision configuration storage failed (%s).", type(error).__name__)
            raise VisionConfigError("Vision configuration storage unavailable.") from None

    def get(self):
        with self._connection() as db:
            row = db.execute(
                "SELECT endpoint, deployment, api_key, revision, dual_verification, secondary "
                "FROM dbo.vision_config WHERE id=1"
            ).fetchone()
            if row is None:
                return None
            values = {
                "endpoint": row["endpoint"],
                "deployment": row["deployment"],
                "api_key": row["api_key"],
                "revision": row["revision"],
                "dual_verification": bool(row["dual_verification"]),
            }
            secondary = row["secondary"]
            return VisionConfigUpdate(
                **values, secondary=VisionConnection.model_validate_json(secondary) if secondary else None,
            )

    def save(self, update: VisionConfigUpdate, default_endpoint: str):
        with self._connection() as db:
            db.lock("vision_config")
            row = db.execute(
                "SELECT endpoint, deployment, api_key, revision, dual_verification, secondary "
                "FROM dbo.vision_config WITH (UPDLOCK, HOLDLOCK) WHERE id=1"
            ).fetchone()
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
            parameters = (update.endpoint, update.deployment, key, revision + 1, dual, secondary_json)
            if row is None:
                db.execute(
                    "INSERT INTO dbo.vision_config "
                    "(id, endpoint, deployment, api_key, revision, dual_verification, secondary) "
                    "VALUES (1, ?, ?, ?, ?, ?, ?)",
                    parameters,
                )
            else:
                db.execute(
                    "UPDATE dbo.vision_config SET endpoint=?, deployment=?, api_key=?, revision=?, "
                    "dual_verification=?, secondary=? WHERE id=1",
                    parameters,
                )
        return VisionConfigUpdate(endpoint=update.endpoint, deployment=update.deployment,
                                  api_key=key, revision=revision + 1, dual_verification=dual, secondary=secondary)


def vision_store() -> VisionConfigStore:
    from app.recorder import RecorderSettings
    return VisionConfigStore(RecorderSettings().snapshot_dir)
