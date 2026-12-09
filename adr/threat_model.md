# Threat Model — Eveto API

**Date:** 2026-12-08  
**Scope:** Three highest-risk endpoints — reservation create, webhook receiver, login  
**Methodology:** STRIDE (Spoofing, Tampering, Repudiation, Information disclosure, Denial of service, Elevation of privilege)  
**Related:** ADR-0027 (threat model summary)  
**Status:** P0 threats mitigated; P1/P2 documented for future work

---

## Methodology

Each endpoint is analyzed against the six STRIDE threat categories. For each threat, we document:

- **Likelihood** (Low/Medium/High) — how easy is it to exploit?
- **Impact** (Low/Medium/High) — what's the damage if exploited?
- **Current mitigation** — what's already in the code (with file:line reference)
- **Residual risk** — what's still vulnerable after mitigations
- **Recommendation** — specific action to close the gap

---

## Endpoint 1: `POST /api/v1/reservations`

### Description

Creates a new ticket reservation. Locks inventory via pessimistic locking, supports optional idempotency, and holds tickets for 15 minutes pending checkout.

**File:** `app/api/reservation.py`  
**Service:** `app/services/reservation.py` (`create_new_reservation`)

### Threats

| ID | Threat | STRIDE | Likelihood | Impact | Status |
|----|--------|--------|------------|--------|--------|
| R1 | Overselling via race condition | Tampering | Medium | High | ✅ Mitigated |
| R2 | Duplicate reservation (no idempotency key) | Tampering | Medium | Medium | ⚠️ Partial |
| R3 | Inventory lock abuse (many pending reservations) | Denial of service | Medium | High | ✅ Mitigated |
| R4 | Information disclosure in 409 error | Information disclosure | Low | Low | ⚠️ Partial |
| R5 | No rate limiting | Denial of service | High | Medium | ✅ Mitigated |
| R6 | Idempotency key format not validated | Tampering | Low | Low | ⚠️ Open |

### Current Mitigations

- **R1 — Overselling**: ✅ Strongly mitigated. `get_ticket_type_for_update()` uses `SELECT ... FOR UPDATE` (pessimistic lock). Two concurrent requests for the last ticket serialize; the second sees `available_quantity = 0` and gets 409.
- **R2 — Duplicate reservation**: ⚠️ Partially mitigated. Idempotency key is supported via `Idempotency-key` header, and `get_reservation_by_idempotency_key()` returns the original reservation if the key matches. **But the header is optional** — clients that don't send it get no protection. (P1: make required)
- **R3 — Inventory lock abuse**: ✅ **Mitigated (Week 14).** Added `MAX_PENDING_RESERVATIONS_PER_USER = 5` cap in `create_new_reservation()`. Uses `count_pending_reservations()` to check before creating. Returns 429 if exceeded.
- **R4 — Information disclosure**: ⚠️ Partially present. The 409 response includes `"Available: {ticket_type.available_quantity}"` — reveals remaining inventory. (P2: remove)
- **R5 — Rate limiting**: ✅ **Mitigated (Week 14).** Added `check_redis_rate_limit` dependency on the endpoint. Limits to 20 req/min per IP for public endpoints.
- **R6 — Idempotency key format**: ⚠️ Not validated. The header accepts any string — no UUID format check, no length limit. (P1: validate format)

### Residual Risk

**LOW (was HIGH).** After the P0 fixes (rate limiting + pending reservation cap), the primary DoS vectors are closed. Remaining items are P1/P2 — nice-to-have hardening, not critical.

### Recommendations (P1/P2 — Future Work)

| Priority | Recommendation | Effort |
|----------|---------------|--------|
| P1 | Make `Idempotency-key` header required | 5 min |
| P1 | Validate idempotency key format: `pattern=r"^[a-zA-Z0-9-]{36}$"` | 10 min |
| P2 | Remove `Available: {quantity}` from 409 error | 2 min |
| P2 | Add validator: `ends_at > starts_at` on Event schema | 10 min |

---

## Endpoint 2: `POST /api/v1/webhooks/payment`

### Description

Receives payment confirmation webhooks from the Mock Payment Provider. Verifies HMAC-SHA256 signature, then enqueues background processing via Dramatiq. The background worker updates reservation status, moves inventory from "reserved" to "sold", and triggers a confirmation email.

**File:** `app/api/webhooks.py`  
**Service:** `app/services/webhook.py` (`process_payment_webhook`)  
**Security:** `app/services/webhook_security.py` (`verify_webhook_signature`)

### Threats

| ID | Threat | STRIDE | Likelihood | Impact | Status |
|----|--------|--------|------------|--------|--------|
| W1 | **No authentication — anyone can forge webhooks** | Spoofing | HIGH | CRITICAL | ✅ **Mitigated** |
| W2 | No HMAC signature verification | Spoofing | High | Critical | ✅ **Mitigated** |
| W3 | No IP allowlisting | Spoofing | Medium | High | ⚠️ Open (P1) |
| W4 | Replay attacks with forged event IDs | Tampering | Medium | High | ⚠️ Partial |
| W5 | No rate limiting on webhook endpoint | Denial of service | High | Medium | ⚠️ Open (P1) |
| W6 | Payload size not capped | Denial of service | Medium | Medium | ✅ **Mitigated** |

### Current Mitigations

- **W1 + W2 — Authentication + HMAC**: ✅ **Mitigated (Week 14).** Added `verify_webhook_signature()` function using HMAC-SHA256 with a shared secret (`WEBHOOK__SECRET` env var). The endpoint reads the raw body, verifies the signature BEFORE parsing, and returns 401 if the signature is missing or invalid. Uses `hmac.compare_digest()` to prevent timing attacks on the comparison.

  ```python
  # app/api/webhooks.py
  body = await request.body()
  if not verify_webhook_signature(body, x_signature):
      raise HTTPException(401, "Invalid or missing webhook signature")
  payload = WebhookPayload.model_validate_json(body)
  ```

- **W3 — IP allowlisting**: ⚠️ Not implemented. The endpoint accepts requests from any IP. (P1: add IP allowlist for payment provider's IP range)
- **W4 — Replay attacks**: ⚠️ Partially mitigated. The `provider_event_id` idempotency check prevents the SAME event from being processed twice. But an attacker with the webhook secret could forge new event IDs. (P1: add timestamp validation — reject webhooks older than 5 minutes)
- **W5 — Rate limiting**: ⚠️ Not implemented on this endpoint. Webhooks typically need a higher rate limit than user endpoints (payment providers retry rapidly). (P1: add separate rate limit with higher cap)
- **W6 — Payload size**: ✅ **Mitigated (Week 14).** Tightened `WebhookPayload` schema with `max_length=255` on `provider_event_id`, `gt=0` on `reservation_id`, and `Literal["paid", "failed", "pending"]` on `status`. Oversized or malformed payloads get 422 before reaching the service layer.

### Residual Risk

**MEDIUM (was CRITICAL).** The critical authentication gap is closed — attackers can no longer forge payment confirmations without the shared secret. Remaining risks (IP allowlisting, timestamp validation, webhook-specific rate limiting) are P1 hardening items.

### Recommendations (P1/P2 — Future Work)

| Priority | Recommendation | Effort |
|----------|---------------|--------|
| P1 | Add timestamp validation: reject webhooks older than 5 minutes | 20 min |
| P1 | Add IP allowlisting for payment provider's IP range | 30 min |
| P1 | Add webhook-specific rate limiting (higher cap than user endpoints) | 15 min |
| P2 | Log all webhook receipts (with signature validation result) | 15 min |

---

## Endpoint 3: `POST /api/v1/auth/login`

### Description

Authenticates a user with email + password. Returns JWT access and refresh tokens (RS256-signed). Always runs Argon2 verification (even for non-existent users) to prevent timing attacks.

**File:** `app/api/auth.py`  
**Service:** `app/services/auth.py` (`login`)

### Threats

| ID | Threat | STRIDE | Likelihood | Impact | Status |
|----|--------|--------|------------|--------|--------|
| L1 | **No rate limiting — brute force possible** | Denial of service | HIGH | HIGH | ✅ **Mitigated** |
| L2 | **Timing attack enables user enumeration** | Information disclosure | Medium | Medium | ✅ **Mitigated** |
| L3 | No account lockout after failed attempts | Denial of service | High | Medium | ⚠️ Open (P1) |
| L4 | Credential stuffing (lists of known pairs) | Spoofing | Medium | High | ⚠️ Open (P2) |
| L5 | No CAPTCHA for automated protection | Denial of service | Medium | Low | ⚠️ Open (P2) |
| L6 | Refresh token rotation not verified | Tampering | Low | Medium | ⚠️ Open (P2) |

### Current Mitigations

- **L1 — Rate limiting**: ✅ **Mitigated (Week 14).** Added `check_redis_rate_limit` dependency on the login endpoint. Limits to 20 req/min per IP for public endpoints. An attacker can no longer try thousands of passwords per second.

- **L2 — Timing attack**: ✅ **Mitigated (Week 14).** The login function now always runs `verify_password`, even when the user doesn't exist:

  ```python
  # app/services/auth.py
  if user:
      password_valid = verify_password(password, user.hashed_password)
  else:
      # Verify against dummy hash to make timing indistinguishable
      password_valid = verify_password(password, DUMMY_HASH)
  ```

  Response time is now ~equal regardless of whether the email exists. Attackers cannot enumerate valid emails via timing.

- **L3 — Account lockout**: ⚠️ Not implemented. No counter for failed attempts per email or per IP. The rate limiter (20 req/min) provides some protection, but a distributed attacker could still try many passwords across multiple IPs. (P1: add Redis-based failed attempt counter)
- **L4 — Credential stuffing**: ⚠️ Not mitigated. Without breach-detection integration (e.g., HaveIBeenPwned API), lists of known email/password pairs can be tested at the rate limit (20/min). (P2: integrate HIBP API at registration)
- **L5 — CAPTCHA**: ⚠️ Not implemented. (P2: add CAPTCHA after 3 failed attempts)
- **L6 — Refresh token rotation**: ⚠️ Not verified in this review. Need to confirm the refresh endpoint issues a new refresh token and invalidates the old one. (P2: verify and document)

### Positive Findings

- ✅ **Generic error message**: `"Incorrect email or password"` doesn't distinguish "user not found" from "wrong password"
- ✅ **Argon2id password hashing**: OWASP-recommended parameters (`time_cost=3, memory_cost=65536, parallelism=4`)
- ✅ **RS256 JWT signing**: Asymmetric — private key never leaves the auth service
- ✅ **OAuth2 standard form**: Uses `OAuth2PasswordRequestForm` — follows the OAuth2 spec
- ✅ **WWW-Authenticate header**: Returns `WWW-Authenticate: Bearer` on 401

### Residual Risk

**LOW (was HIGH).** After the P0 fixes (rate limiting + timing attack), the primary brute-force and enumeration vectors are closed. Remaining items (account lockout, CAPTCHA, credential stuffing) are P1/P2 hardening.

### Recommendations (P1/P2 — Future Work)

| Priority | Recommendation | Effort |
|----------|---------------|--------|
| P1 | Add account lockout: after 5 failed attempts, lock for 15 minutes | 45 min |
| P1 | Add IP-based rate limit (separate from per-email) | 20 min |
| P2 | Integrate HaveIBeenPwned API to reject breached passwords | 1 hour |
| P2 | Add CAPTCHA after 3 failed attempts | 2 hours |
| P2 | Verify refresh token rotation | 30 min |

---

## Summary — Risk Register

| Endpoint | Risk Level (Before) | Risk Level (After) | Top Threat | Status |
|----------|---------------------|---------------------|------------|--------|
| **Webhook receiver** | 🔴 CRITICAL | 🟡 MEDIUM | No authentication (W1) | ✅ HMAC added |
| **Login** | 🟠 HIGH | 🟢 LOW | No rate limiting + timing (L1, L2) | ✅ Both fixed |
| **Reservation create** | 🟠 HIGH | 🟢 LOW | No rate limiting + lock abuse (R3, R5) | ✅ Both fixed |

### P0 Fixes Applied (Week 14)

| # | Fix | Endpoint | Threat Addressed | Files Changed |
|---|-----|----------|-----------------|---------------|
| 1 | Rate limiting on login + reservation | Login, Reservation | L1, R5 | `app/api/auth.py`, `app/api/reservation.py` |
| 2 | Dummy hash for non-existent users | Login | L2 (timing attack) | `app/services/auth.py` |
| 3 | Pending reservation cap (max 5) | Reservation | R3 (lock abuse) | `app/repositories/reservation.py`, `app/services/reservation.py` |
| 4 | HMAC-SHA256 webhook signature verification | Webhook | W1, W2 (forgery) | `app/api/webhooks.py`, `app/services/webhook_security.py`, `app/core/settings.py` |
| 5 | WebhookPayload schema tightening | Webhook | W6 (payload DoS) | `app/schemas/webhook.py` |

### Remaining P1/P2 Items (Future Work)

| # | Priority | Endpoint | Action | Effort |
|---|----------|----------|--------|--------|
| 1 | P1 | Webhook | Add timestamp validation (5 min window) | 20 min |
| 2 | P1 | Webhook | Add IP allowlisting | 30 min |
| 3 | P1 | Webhook | Add webhook-specific rate limiting | 15 min |
| 4 | P1 | Login | Add account lockout (5 attempts → 15 min) | 45 min |
| 5 | P1 | Reservation | Make idempotency key required + UUID format | 15 min |
| 6 | P2 | Reservation | Remove inventory count from 409 error | 2 min |
| 7 | P2 | Login | Integrate HaveIBeenPwned API | 1 hour |
| 8 | P2 | Login | Add CAPTCHA after 3 failed attempts | 2 hours |
| 9 | P2 | Login | Verify refresh token rotation | 30 min |
| 10 | P2 | All | Add cross-field validators (event dates, sales window) | 30 min |

**Total P0 effort: ~3 hours (completed).**  
**Total P1 effort: ~2 hours (future).**  
**Total P2 effort: ~4 hours (future).**

---

## What's Well-Protected

| Control | Endpoint | Status |
|---------|----------|--------|
| Pessimistic locking (overselling) | Reservation | ✅ Strong |
| HMAC-SHA256 webhook verification | Webhook | ✅ Strong (Week 14) |
| Idempotency check (replay) | Webhook | ✅ Good |
| Rate limiting (brute force) | Login, Reservation | ✅ Good (Week 14) |
| Timing attack prevention | Login | ✅ Good (Week 14) |
| Pending reservation cap | Reservation | ✅ Good (Week 14) |
| JWT RS256 signing | Login | ✅ Strong |
| Argon2id password hashing (OWASP params) | Login | ✅ Strong |
| Generic error messages | Login | ✅ Good |
| Circuit breaker on payment | Reservation checkout | ✅ Good (ADR-0025) |
| RBAC via `require_role` | Admin endpoints | ✅ Good |
| Security headers (CSP, HSTS, X-Frame-Options) | All | ✅ Good (Week 14) |
| Feature flag system | Waitlist | ✅ Good (Week 14) |
| Pydantic schema validation (max_length, enums) | All | ✅ Good (Week 14) |

---

## Methodology Notes

### What This Threat Model Covers

- Three endpoints specified by the Week 14 task: reservation create, webhook receiver, login
- Code-level analysis of authentication, authorization, input validation, rate limiting, and information disclosure
- STRIDE categorization for each threat
- P0 fixes verified as applied and working

### What This Threat Model Does NOT Cover

- **Infrastructure threats**: network security, firewall rules, VPN access
- **Database security**: SQL injection (mitigated by SQLAlchemy ORM, but not separately tested)
- **Secret management**: how JWT private keys and DB passwords are stored (in `.env`, gitignored)
- **Third-party risks**: Mock Payment Provider security (assumed trusted but not verified)
- **Browser/client security**: XSS, CSRF (mitigated by CSP from security headers task)
- **Logging/monitoring**: whether attacks are detected and alerted on

### Review Limitations

- Refresh token endpoint not reviewed (only login endpoint analyzed)
- No penetration testing performed — this is a code review only
- Mock Payment Provider assumed to be trusted (in production, the real provider would have its own security review)

---

## References

- [OWASP API Security Top 10 (2023)](https://owasp.org/API-Security/editions/2023/en/0x11-t10/)
- [STRIDE threat model](https://learn.microsoft.com/en-us/azure/security/develop/threat-modeling-tool-threats)
- [Stripe webhook signature verification](https://docs.stripe.com/webhooks/signatures)
- [OWASP Authentication Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html)
- [OWASP Password Storage Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)
- Code files reviewed: `app/api/{reservation,webhooks,auth}.py`, `app/services/{reservation,webhook,auth,webhook_security}.py`, `app/models/{reservation,user}.py`, `app/schemas/{auth,event,reservation,webhook,ticket_type,venue}.py`
