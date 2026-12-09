# ADR-0027: Threat Model Summary

**Status:** Accepted  
**Date:** 2026-12-08  
**Related:** [Threat Model Document](../docs/threat_model.md), ADR-0025 (Circuit Breaker Thresholds)

## Context

Week 14 requires a threat model for the three riskiest endpoints in the Eveto API:

1. **`POST /api/v1/reservations`** — creates ticket reservations, locks inventory
2. **`POST /api/v1/webhooks/payment`** — receives payment confirmations from the payment provider
3. **`POST /api/v1/auth/login`** — authenticates users, issues JWT tokens

The threat model was performed using the STRIDE methodology (Spoofing, Tampering, Repudiation, Information disclosure, Denial of service, Elevation of privilege). The full analysis is in `docs/threat_model.md`.

This ADR summarizes the findings and documents the P0 fixes applied.

## Decision

Apply all P0 (critical/high priority) security fixes identified by the threat model. Defer P1/P2 items to future work with documented acceptance of residual risk.

### P0 Fixes Applied (Week 14)

| # | Fix | Endpoint | Threat Addressed |
|---|-----|----------|-----------------|
| 1 | Rate limiting on login + reservation | Login, Reservation | Brute force (L1), DoS (R5) |
| 2 | Dummy hash for non-existent users | Login | Timing attack / user enumeration (L2) |
| 3 | Pending reservation cap (max 5 per user) | Reservation | Inventory lock abuse (R3) |
| 4 | HMAC-SHA256 webhook signature verification | Webhook | Webhook forgery (W1, W2) — CRITICAL |
| 5 | WebhookPayload schema tightening | Webhook | Payload DoS (W6) |

### Risk Reduction Summary

| Endpoint | Risk Before | Risk After | Primary Fix |
|----------|-------------|------------|-------------|
| Webhook receiver | 🔴 CRITICAL | 🟡 MEDIUM | HMAC signature verification |
| Login | 🟠 HIGH | 🟢 LOW | Rate limiting + timing attack fix |
| Reservation create | 🟠 HIGH | 🟢 LOW | Rate limiting + pending cap |

## Detailed Findings

### Endpoint 1: Reservation Create (`POST /api/v1/reservations`)

**Risk before:** HIGH — no rate limiting, no cap on pending reservations (inventory lock abuse)

**P0 fixes applied:**
- Added `check_redis_rate_limit` dependency (20 req/min per IP)
- Added `MAX_PENDING_RESERVATIONS_PER_USER = 5` cap with `count_pending_reservations()` check

**Residual risk:** LOW
- Overselling still prevented by existing pessimistic lock (`SELECT ... FOR UPDATE`)
- Remaining P1: make idempotency key required + UUID format validation
- Remaining P2: remove inventory count from 409 error message

### Endpoint 2: Webhook Receiver (`POST /api/v1/webhooks/payment`)

**Risk before:** CRITICAL — no authentication at all. Anyone could forge payment confirmations.

**P0 fixes applied:**
- Added `verify_webhook_signature()` function using HMAC-SHA256 with shared secret
- Updated endpoint to verify signature BEFORE parsing payload
- Added `WebhookSettings` to settings with `SecretStr` for the webhook secret
- Updated Mock Payment Provider to sign webhooks with `X-Signature` header
- Tightened `WebhookPayload` schema (`max_length=255` on `provider_event_id`, `gt=0` on `reservation_id`, `Literal["paid", "failed", "pending"]` on `status`)

**Residual risk:** MEDIUM
- Remaining P1: timestamp validation (reject old webhooks), IP allowlisting, webhook-specific rate limiting
- The critical forgery gap is closed — attackers need the shared secret to forge webhooks

### Endpoint 3: Login (`POST /api/v1/auth/login`)

**Risk before:** HIGH — no rate limiting (brute force), timing attack (user enumeration)

**P0 fixes applied:**
- Added `check_redis_rate_limit` dependency (20 req/min per IP)
- Added `DUMMY_HASH` constant — `verify_password()` always runs, even for non-existent users, making response time constant

**Residual risk:** LOW
- Existing protections verified: Argon2id (OWASP params), RS256 JWT, generic error messages
- Remaining P1: account lockout after 5 failed attempts
- Remaining P2: CAPTCHA, HaveIBeenPwned integration, refresh token rotation verification

## What Was Already Well-Protected

The threat model also documented existing protections that were already in place:

| Control | Status |
|---------|--------|
| Pessimistic locking (overselling) | ✅ Strong — `SELECT ... FOR UPDATE` |
| Idempotency check (webhook replay) | ✅ Good — `provider_event_id` deduplication |
| JWT RS256 signing | ✅ Strong — asymmetric, private key never leaves auth service |
| Argon2id password hashing | ✅ Strong — OWASP-recommended parameters |
| Generic error messages on login | ✅ Good — no user enumeration via error text |
| Circuit breaker on payment calls | ✅ Good — ADR-0025 |
| RBAC via `require_role` | ✅ Good — admin endpoints protected |
| Security headers (CSP, HSTS, X-Frame-Options) | ✅ Good — Week 14 |
| Pydantic schema validation | ✅ Good — max_lengths, enums, bounds |

## Deferred Items (P1/P2)

The following items were identified but NOT fixed in Week 14. They are documented for future work:

### P1 — Should Fix Soon (~2 hours total)

| Item | Endpoint | Effort |
|------|----------|--------|
| Timestamp validation (reject webhooks > 5 min old) | Webhook | 20 min |
| IP allowlisting for payment provider | Webhook | 30 min |
| Webhook-specific rate limiting (higher cap) | Webhook | 15 min |
| Account lockout (5 attempts → 15 min lock) | Login | 45 min |
| Make idempotency key required + UUID format | Reservation | 15 min |

### P2 — Nice to Have (~4 hours total)

| Item | Endpoint | Effort |
|------|----------|--------|
| Remove inventory count from 409 error | Reservation | 2 min |
| HaveIBeenPwned API integration | Login | 1 hour |
| CAPTCHA after 3 failed attempts | Login | 2 hours |
| Verify refresh token rotation | Login | 30 min |
| Cross-field validators (event dates, sales window) | All | 30 min |
| Webhook receipt logging (audit trail) | Webhook | 15 min |

## Consequences

**Positive:**
- All critical (CRITICAL/HIGH) security gaps are closed
- Webhook endpoint can no longer be forged without the shared secret
- Login brute force is rate-limited (20 req/min per IP)
- User enumeration via timing attack is eliminated
- Inventory lock abuse is capped (max 5 pending reservations per user)
- All fixes are tested and verified end-to-end

**Negative:**
- P1 items remain open (documented above)
- Webhook timestamp validation not yet implemented (replay with forged event IDs still possible if attacker has the secret)
- Account lockout not implemented (rate limiting provides some protection but distributed attacks still possible)
- No CAPTCHA or breach-database integration

**Risk Acceptance:**
The deferred P1/P2 items represent acceptable residual risk for a portfolio/learning project. In a production deployment with real payment processing, the P1 items (especially webhook timestamp validation and account lockout) should be addressed before launch.

## Methodology

### STRIDE Analysis

Each endpoint was analyzed against the six STRIDE threat categories:

| Category | Question Asked |
|----------|----------------|
| **S**poofing | Can someone pretend to be someone else? |
| **T**ampering | Can someone modify data they shouldn't? |
| **R**epudiation | Can someone deny actions they took? |
| **I**nformation disclosure | Can someone learn things they shouldn't? |
| **D**enial of service | Can someone make the service unavailable? |
| **E**levation of privilege | Can someone gain access they shouldn't have? |

### What Was Reviewed

- Code-level analysis of all three endpoints (API layer + service layer)
- Authentication and authorization mechanisms
- Input validation (Pydantic schemas)
- Rate limiting and brute force protection
- Information disclosure in error messages
- Timing attack vectors
- Replay attack vectors
- Webhook authentication

### What Was NOT Reviewed

- Infrastructure security (network, firewall, VPN)
- Database-level security (SQL injection mitigated by ORM, not separately tested)
- Third-party service security (Mock Payment Provider assumed trusted)
- Browser/client security (XSS, CSRF mitigated by CSP)
- Penetration testing (code review only)

## References

- [Full Threat Model Document](../docs/threat_model.md)
- [OWASP API Security Top 10 (2023)](https://owasp.org/API-Security/editions/2023/en/0x11-t10/)
- [STRIDE Threat Model](https://learn.microsoft.com/en-us/azure/security/develop/threat-modeling-tool-threats)
- [OWASP Authentication Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html)
- [Stripe Webhook Signature Verification](https://docs.stripe.com/webhooks/signatures)
- Related ADRs: ADR-0025 (Circuit Breaker), ADR-0026 (Feature Flags)
