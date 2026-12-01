import logging

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import ValidationError

from app.auth import require_user
from app.vision_analysis import VisionSettings
from app.vision_config import (
    VisionConfigConflict, VisionConfigError, VisionConfigKeyRequired, VisionConfigPage, VisionConfigUpdate,
    VisionConnectionPage, vision_store,
)

logger = logging.getLogger(__name__)


def config_errors(response: Response):
    response.headers["Cache-Control"] = "no-store"
    try:
        yield
    except VisionConfigConflict:
        raise HTTPException(409, "Vision configuration changed. Reload before saving.") from None
    except VisionConfigKeyRequired:
        raise HTTPException(422, "A new API key is required when changing the endpoint.") from None
    except (VisionConfigError, ValidationError) as error:
        logger.error("Vision configuration operation failed (%s).", type(error).__name__)
        raise HTTPException(503, "Vision configuration storage unavailable.") from None


router = APIRouter(prefix="/api/vision-config", tags=["vision configuration"],
                   dependencies=[Depends(require_user), Depends(config_errors)])


def page(saved: VisionConfigUpdate | None, defaults: VisionSettings) -> VisionConfigPage:
    if saved is None:
        validated = VisionConfigUpdate(endpoint=defaults.endpoint, deployment=defaults.deployment, revision=0)
    else:
        validated = saved
    key = saved.api_key if saved and saved.api_key is not None else defaults.api_key
    secondary = validated.secondary
    return VisionConfigPage(
        endpoint=validated.endpoint, deployment=validated.deployment,
        configured=bool(key.get_secret_value().strip()), revision=validated.revision,
        dual_verification=validated.dual_verification,
        secondary=VisionConnectionPage(
            endpoint=secondary.endpoint, deployment=secondary.deployment,
            configured=secondary.api_key is not None and bool(secondary.api_key.get_secret_value().strip()),
        ) if secondary else None,
    )


@router.get("", response_model=VisionConfigPage)
def get_config() -> VisionConfigPage:
    return page(vision_store().get(), VisionSettings())


@router.put("", response_model=VisionConfigPage)
def update_config(update: VisionConfigUpdate) -> VisionConfigPage:
    defaults = VisionSettings()
    return page(vision_store().save(update, defaults.endpoint), defaults)
