from typing import Literal

from pydantic import BaseModel, Field


class WebhookPayload(BaseModel):
    """
    Payload schema for payment provider webhooks.
    All fields are bounded to prevent DoS via oversized payloads.
    Status is restricted to known payment states via Literal.
    """

    provider_event_id: str = Field(
        min_length=1,
        max_length=255,
        description="Unique event ID from the payment provider (for idempotency)",
    )
    reservation_id: int = Field(
        gt=0, description="The reservation this webhook confirms/fails"
    )
    status: Literal["paid", "failed", "pending"] = Field(
        description="Payment status frim the provider"
    )
