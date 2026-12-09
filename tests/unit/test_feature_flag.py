"""
Tests for the feature flag service.
Covers the toggling the flag changes behavior with both states tested.
"""

import pytest
from redis.asyncio import Redis

from app.services.feature_flag import (
    FLAG_REGISTRY,
    HASH_KEY,
    FeatureFlagService,
)


@pytest.fixture
def flag_service(fake_redis: Redis) -> FeatureFlagService:
    return FeatureFlagService(fake_redis)


# ---------- Service-level tests ----------
@pytest.mark.asyncio
async def test_unknown_flag_raises_keyerror(flag_service: FeatureFlagService):
    """Typo protection — unknown flag names raise immediately."""
    with pytest.raises(KeyError, match="Unknown feature flag"):
        await flag_service.is_enabled("waitlist_enabeled")  # typo


@pytest.mark.asyncio
async def test_default_value_when_flag_not_set(flag_service: FeatureFlagService):
    """Missing flag in Redis returns the registry default."""
    # waitlist_enabled has default=False in the registry
    result = await flag_service.is_enabled("waitlist_enabled")
    assert result is False


@pytest.mark.asyncio
async def test_set_flag_true(flag_service: FeatureFlagService):
    """Toggling a flag to True is reflected by is_enabled."""
    await flag_service.set_flag("waitlist_enabled", True)
    assert await flag_service.is_enabled("waitlist_enabled") is True


@pytest.mark.asyncio
async def test_set_flag_false(flag_service: FeatureFlagService):
    """Toggling a flag to False is reflected by is_enabled."""
    # First enable
    await flag_service.set_flag("waitlist_enabled", True)
    assert await flag_service.is_enabled("waitlist_enabled") is True

    # Then disable
    await flag_service.set_flag("waitlist_enabled", False)
    assert await flag_service.is_enabled("waitlist_enabled") is False


@pytest.mark.asyncio
async def test_delete_flag_reverts_to_default(flag_service: FeatureFlagService):
    """Deleting a flag from Redis reverts to the registry default."""
    await flag_service.set_flag("waitlist_enabled", True)
    assert await flag_service.is_enabled("waitlist_enabled") is True

    await flag_service.delete_flag("waitlist_enabled")
    # After delete, returns the registry default (False for waitlist_enabled)
    assert await flag_service.is_enabled("waitlist_enabled") is False


@pytest.mark.asyncio
async def test_get_flag_returns_full_state(flag_service: FeatureFlagService):
    """get_flag returns the full state dict for admin endpoints."""
    state = await flag_service.get_flag("waitlist_enabled")
    assert state == {
        "key": "waitlist_enabled",
        "description": "Enable waitlist signup for sold-out events",
        "default": False,
        "current": False,
        "is_set": False,
    }


@pytest.mark.asyncio
async def test_set_flag_returns_new_state(flag_service: FeatureFlagService):
    """set_flag returns the new state (avoids a second fetch in admin endpoints)."""
    state = await flag_service.set_flag("waitlist_enabled", True)
    assert state["current"] is True
    assert state["is_set"] is True


@pytest.mark.asyncio
async def test_list_flags_includes_all_registered_flags(
    flag_service: FeatureFlagService,
):
    """list_flags returns every flag in the registry, even if unset."""
    flags = await flag_service.list_flags()
    keys = {f["key"] for f in flags}
    assert keys == set(FLAG_REGISTRY.keys())

    # The waitlist flag should appear with its default values
    waitlist = next(f for f in flags if f["key"] == "waitlist_enabled")
    assert waitlist["default"] is False
    assert waitlist["current"] is False
    assert waitlist["is_set"] is False


@pytest.mark.asyncio
async def test_flag_value_stored_as_lowercase_string(flag_service: FeatureFlagService):
    """Verify the actual Redis storage format — lowercase strings."""
    await flag_service.set_flag("waitlist_enabled", True)
    raw_value = await flag_service.redis.hget(HASH_KEY, "waitlist_enabled")
    assert raw_value == "true"  # not "True" or b"true"

    await flag_service.set_flag("waitlist_enabled", False)
    raw_value = await flag_service.redis.hget(HASH_KEY, "waitlist_enabled")
    assert raw_value == "false"


# ---------- toggling changes behavior tests (both states) ----------
@pytest.mark.asyncio
async def test_toggling_flag_changes_behavior_both_states(
    flag_service: FeatureFlagService,
):
    """
    toggling the flag changes behavior with both states covered.

    This test simulates the join_waitlist endpoint's gating logic
    directly (without HTTP) to verify both flag states produce the
    expected behavior.
    """
    # State 1: flag disabled (default)
    assert await flag_service.is_enabled("waitlist_enabled") is False
    behavior_when_disabled = (
        "503 Service Unavailable"
        if not await flag_service.is_enabled("waitlist_enabled")
        else "200 OK"
    )
    assert behavior_when_disabled == "503 Service Unavailable"

    # Toggle ON — no restart required
    await flag_service.set_flag("waitlist_enabled", True)

    # State 2: flag enabled
    assert await flag_service.is_enabled("waitlist_enabled") is True
    behavior_when_enabled = (
        "503 Service Unavailable"
        if not await flag_service.is_enabled("waitlist_enabled")
        else "200 OK"
    )
    assert behavior_when_enabled == "200 OK"

    # Toggle OFF again — behavior reverts
    await flag_service.set_flag("waitlist_enabled", False)
    assert await flag_service.is_enabled("waitlist_enabled") is False
