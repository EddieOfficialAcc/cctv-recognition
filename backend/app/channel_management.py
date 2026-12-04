"""Channel inventory and exclusions, backed by capture evidence rather than image appearance."""
from collections import defaultdict
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path as PathParameter, Query
from pydantic import BaseModel

from app.auth import require_user
from app.channel_exclusions import ChannelExclusions, ChannelObservation, recorder_key
from app.recorder import MAX_CHANNELS, RecorderError, RecorderSettings, _address
from app.scheduled_inspection import _eligible_recorders
from app.snapshot_batches import ChannelExclusionRequest, _read_report, storage_errors
from app.snapshot_catalog import SnapshotCatalog


class ManagedChannel(BaseModel):
    recorder_key: str | None
    shop_code: str
    region: str
    brand: str
    channel: int
    configured_count: int | None
    status: Literal["available", "not_found", "unverified", "unchecked"]
    message: str = ""
    checked_at: str | None = None
    excluded: bool = False
    exclusion_reason: str | None = None


class ChannelPage(BaseModel):
    items: list[ManagedChannel]
    total: int
    page: int
    page_size: int


router = APIRouter(prefix="/api/camera-channels", tags=["camera channels"],
                   dependencies=[Depends(require_user), Depends(storage_errors)])


def _import_history(store: ChannelExclusions) -> None:
    root = store.root
    for report_id in SnapshotCatalog(root).unimported_channel_report_ids():
        report = _read_report(root, report_id)
        if report.status == "running":
            continue
        observations: dict[str, list[ChannelObservation]] = defaultdict(list)
        for item in report.items:
            key = report.recorder_keys.get(item.recorder_index)
            if not key or item.channel < 1 or item.status not in ("completed", "failed"):
                continue
            if item.message.startswith("Not attempted:"):
                continue
            status: Literal["available", "not_found", "unverified"] = (
                "available" if item.has_evidence else
                "not_found" if item.message.startswith("Recorder returned HTTP 404") else "unverified"
            )
            observations[key].append(ChannelObservation(
                channel=item.channel, status=status, message=item.message,
                checked_at=item.captured_at or report.finished_at or report.started_at,
            ))
        store.record_observations(observations, report_id=str(report.id))


def _configuration_key(row) -> str:
    shop, region, address = row[:3]
    if not shop or not region or not isinstance(address, str):
        raise RecorderError("Shop, region or recorder address is missing.")
    return recorder_key(shop.strip(), region.strip(), f"http://{_address(address)}")


@router.get("", response_model=ChannelPage)
def list_channels(
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
    search: Annotated[str, Query(max_length=100)] = "",
    status: Literal["available", "not_found", "unverified", "unchecked"] | None = None,
    excluded_only: bool = False,
) -> ChannelPage:
    store = ChannelExclusions(RecorderSettings().snapshot_dir)
    _import_history(store)
    all_observations, all_exclusions = store.inventory()
    items: list[ManagedChannel] = []
    seen: set[str] = set()
    term = search.strip().casefold()
    for row in _eligible_recorders(include_missing_addresses=True):
        shop, region, _, quantity = row[:4]
        brand = str(row[4] or "") if len(row) >= 7 else "DAHAU"
        try:
            key = _configuration_key(row)
        except RecorderError as error:
            items.append(ManagedChannel(
                recorder_key=None, shop_code=shop or "", region=region or "", brand=brand,
                channel=0, configured_count=quantity, status="unverified", message=str(error),
            ))
            continue
        if key in seen:
            continue
        seen.add(key)
        observations = all_observations.get(key, {})
        excluded = all_exclusions.get(key, {})
        configured = range(1, quantity + 1) if isinstance(quantity, int) and 1 <= quantity <= MAX_CHANNELS else ()
        channels = sorted(set(configured) | observations.keys() | excluded.keys())
        if not channels:
            items.append(ManagedChannel(
                recorder_key=key, shop_code=shop or "", region=region or "", brand=brand,
                channel=0, configured_count=quantity, status="unverified",
                message=f"Configured camera count must be between 1 and {MAX_CHANNELS}. Run a channel audit.",
            ))
        for channel in channels:
            observation = observations.get(channel)
            items.append(ManagedChannel(
                recorder_key=key, shop_code=shop or "", region=region or "", brand=brand,
                channel=channel, configured_count=quantity,
                status=observation.status if observation else "unchecked",
                message=observation.message if observation else "",
                checked_at=observation.checked_at.isoformat() if observation else None,
                excluded=channel in excluded, exclusion_reason=excluded.get(channel),
            ))
    filtered = [item for item in items
                if (not status or item.status == status) and (not excluded_only or item.excluded)
                and (not term or term in f"{item.shop_code} {item.region} {item.brand}".casefold()
                     or (term.isdecimal() and item.channel == int(term)))]
    start = (page - 1) * page_size
    return ChannelPage(items=filtered[start:start + page_size], total=len(filtered),
                       page=page, page_size=page_size)


@router.patch("/{key}/{channel}", response_model=ChannelExclusionRequest)
def set_exclusion(key: str, channel: Annotated[int, PathParameter(ge=1, le=MAX_CHANNELS)],
                  selection: ChannelExclusionRequest) -> ChannelExclusionRequest:
    valid_keys = set()
    for row in _eligible_recorders(include_missing_addresses=True):
        try:
            valid_keys.add(_configuration_key(row))
        except RecorderError:
            continue
    if key not in valid_keys:
        raise HTTPException(404, "Recorder not found in current configuration.")
    ChannelExclusions(RecorderSettings().snapshot_dir).set_skipped(key, channel, selection.skip)
    return selection
