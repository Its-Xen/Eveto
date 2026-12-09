from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_feature_flag_service, get_redis_client
from app.core.rate_limit import check_redis_rate_limit
from app.db.session import get_db
from app.schemas.event import EventRead
from app.services.event import get_published_event_or_404, list_published_events
from app.services.feature_flag import FeatureFlagService

router = APIRouter()


@router.get("", response_model=list[EventRead], status_code=status.HTTP_200_OK)
async def list_events(
    db: Annotated[AsyncSession, Depends(get_db)],
    redis: Annotated[Redis, Depends(get_redis_client)],
    _rate_limit: Annotated[None, Depends(check_redis_rate_limit)],
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=0, le=100),
) -> list[dict[str, Any]]:
    """Public endpoint: List all published events."""
    return await list_published_events(db, redis, skip, limit)


@router.get("/{event_id}", response_model=EventRead, status_code=status.HTTP_200_OK)
async def get_event(
    event_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    redis: Annotated[Redis, Depends(get_redis_client)],
    _rate_limit: Annotated[None, Depends(check_redis_rate_limit)],
) -> dict[str, Any]:
    """Public endpoint: Get a single published event."""
    return await get_published_event_or_404(db, redis, event_id)


@router.post("/{event_id}/waitlist", status_code=status.HTTP_200_OK)
async def join_waitlist(
    event_id: int,
    flag_service: Annotated[FeatureFlagService, Depends(get_feature_flag_service)],
    _rate_limit: Annotated[None, Depends(check_redis_rate_limit)],
) -> dict[str, Any]:
    """
    Join the waitlist for a (potentially sold-out) event.

    Gated by the `waitlist_enabled` feature flag. Returns 503 if the
    flag is disabled — toggling the flag changes this endpoint's
    behavior with no app restart required.
    """
    if not await flag_service.is_enabled("waitlist_enabled"):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Waitlist feature is currently disabled",
        )
    # TODO: In later i will implementing event capacity checker
    # ? just want to demonstrate the flag-gating behavior.
    return {"status": "added_to_waitlist", "event_id": event_id}
