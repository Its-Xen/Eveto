from typing import Annotated, Any

from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import ValidationError

from app.core.tasks import process_webhook_event
from app.schemas.webhook import WebhookPayload
from app.services.webhook_security import verify_webhook_signature

router = APIRouter()


@router.post("/payment", status_code=status.HTTP_200_OK)
async def receive_payment_webhook(
    request: Request,
    x_signature: Annotated[str | None, Header(alias="X-Signature")] = None,
) -> dict[str, Any]:
    """
    Endpoint for the Mock Payment Provider to call.

    Verifies the HMAC-SHA256 signature before processing. Rejects
    unsigned or incorrectly signed requests with 401.

    The signature is computed by the payment provider as:
        HMAC-SHA256(raw_request_body, webhook_secret)

    The raw body is read (not parsed by FastAPI) so the signature
    can be verified against the exact bytes received.
    """
    # * read the raw body, needed for signature verification
    body = await request.body()

    # * verify signature BEFORE parsing the payload
    if not verify_webhook_signature(body, x_signature):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing webhook signature",
        )

    # * now safely parse the verified payload
    try:
        payload = WebhookPayload.model_validate_json(body)
    except ValidationError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid payload: {e.errors()}",
        )
    # * Enqueue Backgroud Processing
    process_webhook_event.send(payload.model_dump_json())
    return {"status": "processed"}
