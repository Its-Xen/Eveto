"""
Webhook signature verification using HMAC-SHA256.

The payment provider signs each webhook with:
    signature = HMAC-SHA256(raw_payload_body, webhook_secret)

The receiver verifies the signature before processing the payload.
This prevents forgery — without the shared secret, an attacker cannot
produce a valid signature even if they know the payload format.
"""

import hashlib
import hmac

from app.core.settings import settings


def verify_webhook_signature(payload_body: bytes, signature_header: str | None) -> bool:
    """Verify the HMAC-SHA256 signature of a webhook payload.

    Args:
        payload_body: The raw request body bytes (NOT parsed JSON).
            Must be the exact bytes received — any re-serialization
            would invalidate the signature.
        signature_header: The value of the X-Signature header.

    Returns:
        True if the signature matches, False otherwise.
        Also returns False if the header is missing or empty.
    """
    if not signature_header:
        return False

    # * Compute the expected signature using the shared secret
    expected_signature = hmac.new(
        settings.webhook.secret.get_secret_value().encode(),
        payload_body,
        hashlib.sha256,
    ).hexdigest()

    # Use compare_digest to prevent timing attacks on the comparison itself.
    # A naive `==` comparison short-circuits on the first differing byte,
    # allowing an attacker to guess the signature byte-by-byte.
    return hmac.compare_digest(expected_signature, signature_header)
