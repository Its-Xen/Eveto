"""
Feature Flag service backed by Redis hash.

All flags live in a single hash at the key 'feature_flags'. this gives us:
- O(1) reads via HGET
- O(1) toggles via HSET
- One HGETALL to list all flags (vs KEYS ff_* which scans the whole keyspace)
- Clean redis-cli inspection: 'HGETALL feature_flags'

Flags are stored as lowercase strings ("true" / "false") to avoid the
type coercion surprises that redis-py v8+ now rejects at SET time.
"""

from typing import Any, TypedDict

from redis.asyncio import Redis


class FlagMeta(TypedDict):
    """Metadata for a feature flag in the registry."""

    default: bool
    description: str


# Registry of known feature flags.
# Add new flags here as they're introduced — this is the typo protection:
# the admin endpoint returns 404 for any flag name not in this dict.
FLAG_REGISTRY: dict[str, FlagMeta] = {
    "waitlist_enabled": {
        "default": False,
        "description": "Enable waitlist signup for sold-out events",
    },
}

HASH_KEY = "feature_flags"


class FeatureFlagService:
    """
    Redis-Backend feature flag service.
    No in-memory cache layer at ~400RPS, hitting redis per request is
    fine(sub-milisecond redis op), Add a TTL cache only if profiling
    shows Redis a bottleneck.
    """

    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def is_enabled(
        self, flag_key: str, context: dict[str, Any] | None = None
    ) -> bool:
        """
        Check if a feature flag is enabled.

        Args:
            flag_key: Flag name(must exist in FLAG_REGISTRY).
            context: Optional evaluation context for future per-user
                segmentation. currently ignored, global flags only.

        Returns:
            The flag value, or the registry default if not set in Redis.

        Raises:
            KeyError: If flag_key is not in FLAG_REGISTRY(typo protection).
        """
        if flag_key not in FLAG_REGISTRY:
            raise KeyError(f"Unknown feature flag: {flag_key!r}")
        value = await self.redis.hget(HASH_KEY, flag_key)
        if value is None:
            return FLAG_REGISTRY[flag_key]["default"]
        return bool(value == "true")

    async def get_flag(self, flag_key: str) -> dict[str, Any]:
        """Get full flag state -- used by admin endpoints."""
        if flag_key not in FLAG_REGISTRY:
            raise KeyError(f"Unknown feature flag: {flag_key!r}")
        meta: FlagMeta = FLAG_REGISTRY[flag_key]
        value = await self.redis.hget(HASH_KEY, flag_key)
        return {
            "key": flag_key,
            "description": meta["description"],
            "default": meta["default"],
            "current": value == "true" if value is not None else meta["default"],
            "is_set": value is not None,
        }

    async def set_flag(self, flag_key: str, enabled: bool) -> dict[str, Any]:
        """Toggle a flag and return its new state."""
        if flag_key not in FLAG_REGISTRY:
            raise KeyError(f"Unknown feature flag: {flag_key!r}")
        await self.redis.hset(HASH_KEY, flag_key, "true" if enabled else "false")
        return await self.get_flag(flag_key)

    async def delete_flag(self, flag_key: str) -> dict[str, Any]:
        """Remove a flag from Redis, reverting to registry default"""
        if flag_key not in FLAG_REGISTRY:
            raise KeyError(f"Unknown feature flag: {flag_key!r}")
        await self.redis.hdel(HASH_KEY, flag_key)
        return await self.get_flag(flag_key)

    async def list_flags(self) -> list[dict[str, Any]]:
        """List all registered flags with their current state"""
        all_values = await self.redis.hgetall(HASH_KEY)
        result = []
        for key, meta in FLAG_REGISTRY.items():
            value = all_values.get(key)
            result.append(
                {
                    "key": key,
                    "description": meta["description"],
                    "default": meta["default"],
                    "current": (
                        (value == "true") if value is not None else meta["default"]
                    ),
                    "is_set": value is not None,
                },
            )
        return result
