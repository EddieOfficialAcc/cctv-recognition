import logging
from contextlib import closing
from uuid import UUID

import pyodbc
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.auth import SessionUser, require_superuser, require_user
from app.database import DatabaseSettings, connect

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/users", tags=["user management"])


class UserAccount(BaseModel):
    id: UUID
    username: str
    is_active: bool
    is_superuser: bool


class UserPermissions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_active: bool = Field(strict=True)
    is_superuser: bool = Field(strict=True)


@router.get("")
def list_users(response: Response, _: SessionUser = Depends(require_superuser)) -> list[UserAccount]:
    response.headers["Cache-Control"] = "no-store"
    try:
        with closing(connect(DatabaseSettings())) as connection:
            with closing(connection.cursor()) as cursor:
                rows = cursor.execute(
                    "SELECT id, username, is_active, is_superuser FROM dbo.auth_users ORDER BY username"
                ).fetchall()
                return [
                    UserAccount(id=row.id, username=row.username, is_active=bool(row.is_active),
                                is_superuser=bool(row.is_superuser))
                    for row in rows
                ]
    except (pyodbc.Error, ValidationError) as error:
        logger.error("User listing failed (%s).", type(error).__name__)
        raise HTTPException(503, "User storage unavailable.") from None


@router.put("/{user_id}")
def update_user(
    user_id: UUID, body: UserPermissions, response: Response,
    username: str = Depends(require_user),
) -> UserAccount:
    response.headers["Cache-Control"] = "no-store"
    try:
        with closing(connect(DatabaseSettings())) as connection:
            connection.autocommit = False
            try:
                with closing(connection.cursor()) as cursor:
                    # Serialize permission edits and recheck the actor under the same lock.
                    rows = cursor.execute(
                        "SELECT id, username, is_active, is_superuser "
                        "FROM dbo.auth_users WITH (UPDLOCK, HOLDLOCK) ORDER BY username"
                    ).fetchall()
                    actor = next((row for row in rows if row.username == username), None)
                    if actor is None or not actor.is_active or not actor.is_superuser:
                        raise HTTPException(403, "Superuser access required.")
                    target = next((row for row in rows if str(row.id).lower() == str(user_id)), None)
                    if target is None:
                        raise HTTPException(404, "User not found.")
                    if target.username == username:
                        raise HTTPException(409, "You cannot change your own permissions.")
                    cursor.execute(
                        "UPDATE dbo.auth_users SET is_active = ?, is_superuser = ? WHERE id = ?",
                        body.is_active, body.is_superuser, str(user_id),
                    )
                    if bool(target.is_active) != body.is_active or bool(target.is_superuser) != body.is_superuser:
                        cursor.execute("DELETE FROM dbo.auth_sessions WHERE user_id = ?", str(user_id))
                connection.commit()
                return UserAccount(
                    id=user_id, username=target.username,
                    is_active=body.is_active, is_superuser=body.is_superuser,
                )
            except (pyodbc.Error, ValidationError, HTTPException):
                connection.rollback()
                raise
    except (pyodbc.Error, ValidationError) as error:
        logger.error("User permission update failed (%s).", type(error).__name__)
        raise HTTPException(503, "User storage unavailable.") from None
