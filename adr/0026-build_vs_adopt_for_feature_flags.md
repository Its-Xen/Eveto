# ADR-0026: Build vs Adopt for Feature Flags

**Status:** Accepted  
**Date:** 2026-12-08  
**Related:** ADR-0027 (threat model summary)

## Context

Week 14 requires a feature flag system to gate the `waitlist_enabled` flag — the first real flag wired into the application. 

The flag must be:

- **Live-toggleable** — changing the flag value takes effect without an app restart
- **Redis-backed** — all uvicorn workers must see the same flag state
- **Admin-controlled** — an admin endpoint for toggling without direct Redis access
- **Test-covered** — both flag states (on/off) must have automated tests

Three options were considered:

1. **LaunchDarkly** (SaaS) — hosted feature flag platform with SDK
2. **Unleash** (self-hosted) — open-source feature flag service
3. **Flagsmith** (self-hosted) — open-source feature flag platform with UI
4. **In-house** — Redis hash with a thin Python service class

## Decision

Build a minimal in-house feature flag system backed by a Redis hash.

### Implementation Summary

- **Storage:** Single Redis hash at key `feature_flags` (`HSET`/`HGET`/`HDEL`)
- **Service:** `FeatureFlagService` class with `is_enabled()`, `set_flag()`, `delete_flag()`, `list_flags()`
- **Registry:** `FLAG_REGISTRY` dict — hardcoded list of known flags with defaults and descriptions (typo protection)
- **Admin API:** `GET/POST/DELETE /api/v1/admin/flags/{key}` (RBAC-protected via `require_role(UserRole.admin)`)
- **First flag:** `waitlist_enabled` (default: False) — gates `POST /api/v1/events/{event_id}/waitlist`
- **Tests:** 10 unit tests including DoD test (both states covered)

## Reasoning

### Scale-Appropriate Engineering

| Factor | Eveto (Current) | LaunchDarkly/Unleash Target Scale |
|--------|--------------------|-----------------------------------|
| Number of flags | 1 (`waitlist_enabled`) | 100+ |
| RPS | ~400 | 10,000+ |
| Workers | 4 | 50+ |
| Need per-user segmentation | No | Yes (beta access, A/B testing) |
| Need percentage rollout | No | Yes (1% → 10% → 50% → 100%) |
| Need non-engineer UI | No (admin API is fine) | Yes (product managers toggle flags) |
| Need audit log | No (single admin) | Yes (compliance, multiple operators) |

At Eveto's current scale, an in-house Redis hash handles 100% of the requirements. Adopting a full feature flag platform would be over-engineering.

### Total Cost of Ownership

| Option | Setup Time | Monthly Cost | Ops Burden | Complexity |
|--------|-----------|--------------|------------|------------|
| **In-house** | 2 hours | $0 (Redis already running) | None | ~80 lines of Python |
| LaunchDarkly | 1 hour | $15-200+/mo (tiered) | Low (SaaS) | SDK + config |
| Unleash | 4 hours | $0 (self-hosted) | Medium (another service to run) | Docker container + DB |
| Flagsmith | 4 hours | $0-50/mo | Medium (another service + UI) | Docker container + DB |

### What We Get for Free with Redis

- **Persistence:** Redis already persists data (RDB/AOF) — flags survive restarts
- **Multi-worker:** Redis is shared state — all 4 uvicorn workers see the same flag value
- **Atomic operations:** `HSET`/`HGET` are atomic — no race conditions on flag reads/writes
- **No new dependencies:** Redis is already in the stack (cache, rate limiting, broker)
- **No new containers:** No additional Docker services to run, monitor, or debug

### What We Give Up (and Why It's OK)

| Feature We Don't Have | Why It's OK at This Scale |
|----------------------|--------------------------|
| Per-user segmentation | We have 1 flag — global on/off is sufficient |
| Percentage rollout | Waitlist is binary — either the feature exists or it doesn't |
| Audit log (who toggled what, when) | Single admin — trust is implicit |
| Non-engineer UI | Admin API + Swagger UI is sufficient for now |
| Analytics on flag impact | Not needed for a single flag |
| SDK for multiple languages | Python-only app |

### When to Revisit This Decision

Revisit if ANY of these become true:

1. **Flag count exceeds 10** — managing the registry becomes tedious without a UI
2. **Need per-user flags** — e.g., "enable new checkout for user_id=42 only"
3. **Need percentage rollout** — e.g., "enable for 10% of users, monitor, ramp to 100%"
4. **Multiple operators** — need audit trail of who toggled what and when
5. **Multiple services** — need a central flag service for multiple apps
6. **Non-engineer toggling** — product managers need a UI to toggle flags

At that point, evaluate LaunchDarkly (if budget allows) or Unleash/Flagsmith (if self-hosted is preferred).

## Consequences

**Positive:**
- Zero new dependencies — Redis already in the stack
- Zero monthly cost — no SaaS subscription
- Zero ops burden — no additional service to run/monitor
- Simple to understand — ~80 lines of Python, fully tested
- Fast — Redis HGET is sub-millisecond
- Persistent — flags survive Redis/app restarts
- Type-safe — Pydantic schemas for admin API
- Typo-protected — `FLAG_REGISTRY` rejects unknown flag names

**Negative:**
- No per-user segmentation (context parameter ignored)
- No percentage rollout
- No audit log
- No UI for non-engineers
- Flag registry requires code change to add new flags (not dynamic)

**Mitigation for Negatives:**
- The `context: dict | None = None` parameter in `is_enabled()` future-proofs the API for per-user flags
- New flags are added by editing `FLAG_REGISTRY` — a 3-line change, deployable in seconds
- When the limitations become painful, migrate to Unleash/Flagsmith (the `is_enabled()` API won't change)

## Alternatives Considered

### LaunchDarkly (SaaS)
**Rejected for now.** Excellent product with per-user targeting, percentage rollout, audit logs, and a polished UI. But:
- Monthly cost ($15-200+ depending on tier)
- Adds external dependency (if LaunchDarkly is down, flags don't update)
- Overkill for 1 flag at 400 RPS
- Revisit at scale (100+ flags, multiple services, need segmentation)

### Unleash (self-hosted)
**Rejected for now.** Open-source, feature-rich, self-hosted. But:
- Requires running another service (Docker container + PostgreSQL for Unleash's own state)
- 4+ hour setup vs 2 hour in-house
- Overkill for 1 flag
- Revisit if we need per-user flags or percentage rollout

### Flagsmith (self-hosted)
**Rejected for now.** Similar to Unleash but with a built-in UI for non-engineers. Same drawbacks:
- Another service to run
- Overkill for current scale
- Revisit if non-engineers need to toggle flags

### Pydantic Settings / Environment Variables
**Rejected.** Environment variables require app restart to take effect. Redis is the right store for live-toggleable state.

### PostgreSQL-backed Flags
**Considered.** Could store flags in a `feature_flags` table. But:
- PostgreSQL is for durable business data, not ephemeral config
- Redis is faster for this read-heavy, write-rare pattern
- Redis is already in the stack
- No schema migration needed for new flags

## Validation

The DoD was verified end-to-end:

| DoD Requirement | Verification | Status |
|-----------------|--------------|--------|
| Toggling the flag changes behavior | curl sequence: 503 → toggle ON → 200 → toggle OFF → 503 | ✅ Verified |
| No restart required | Toggle via admin API, immediately re-test endpoint | ✅ Verified |
| Test covers both states | `test_dod_toggling_flag_changes_behavior_both_states` | ✅ Passing |
| Redis-backed | `HGETALL feature_flags` shows the flag value | ✅ Verified |

## References

- [Martin Fowler — Feature Toggles](https://martinfowler.com/articles/feature-toggles.html)
- [LaunchDarkly](https://launchdarkly.com/)
- [Unleash](https://www.getunleash.io/)
- [Flagsmith](https://www.flagsmith.com/)
- Implementation: `app/services/feature_flag.py`, `app/api/admin.py`, `app/api/event.py`
- Tests: `tests/unit/test_feature_flag.py`
