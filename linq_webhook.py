import json
import logging
import os

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from standardwebhooks.webhooks import (
    Webhook,
    WebhookVerificationError
)

import services

from message_handler import handle_incoming_message

from video_ingress import (
    extract_video_parts,
    build_video_message,
)


logger = logging.getLogger(__name__)

router = APIRouter()

SUPPORTED_WEBHOOK_VERSION = "2026-02-03"

MAX_WEBHOOK_BODY_BYTES = 1024 * 1024


# ============================================================
# Bounded request body reading
# ============================================================

async def read_webhook_body(request: Request) -> bytes:

    content_length = request.headers.get("content-length")

    if content_length is not None:

        try:

            declared_size = int(content_length)

        except ValueError:

            raise HTTPException(
                status_code=400,
                detail="Invalid content length"
            ) from None

        if declared_size < 0:

            raise HTTPException(
                status_code=400,
                detail="Invalid content length"
            )

        if declared_size > MAX_WEBHOOK_BODY_BYTES:

            raise HTTPException(
                status_code=413,
                detail="Webhook payload too large"
            )

    body = bytearray()

    async for chunk in request.stream():

        if len(body) + len(chunk) > MAX_WEBHOOK_BODY_BYTES:

            raise HTTPException(
                status_code=413,
                detail="Webhook payload too large"
            )

        body.extend(chunk)

    if not body:

        raise HTTPException(
            status_code=400,
            detail="Empty webhook payload"
        )

    return bytes(body)


# ============================================================
# Webhook signature verification
# ============================================================

def verify_webhook(
    secret: str,
    raw_body: bytes,
    headers: dict
) -> dict:

    try:

        verifier = Webhook(secret)

    except Exception as error:

        logger.error(
            "Webhook configuration error: %s",
            type(error).__name__
        )

        raise HTTPException(
            status_code=503,
            detail="Webhook configuration unavailable"
        ) from None

    try:

        event = verifier.verify(
            raw_body,
            headers
        )

    except WebhookVerificationError:

        raise HTTPException(
            status_code=401,
            detail="Invalid webhook signature"
        ) from None

    except (json.JSONDecodeError, UnicodeDecodeError):

        raise HTTPException(
            status_code=400,
            detail="Invalid webhook payload"
        ) from None

    if not isinstance(event, dict):

        raise HTTPException(
            status_code=400,
            detail="Invalid event"
        )

    return event


# ============================================================
# Incoming Linq webhook
# ============================================================

@router.post("/webhooks/linq")
async def receive_linq_webhook(request: Request):

    secret = os.getenv("LINQ_WEBHOOK_SECRET")

    phone = os.getenv("LINQ_PHONE_NUMBER")

    if not secret or not phone:

        raise HTTPException(
            status_code=503,
            detail="Webhook is not configured"
        )

    raw_body = await read_webhook_body(request)

    event = verify_webhook(
        secret,
        raw_body,
        dict(request.headers)
    )

    # --------------------------------------------------------
    # Validate event version and type
    # --------------------------------------------------------

    if event.get("webhook_version") != SUPPORTED_WEBHOOK_VERSION:

        raise HTTPException(
            status_code=400,
            detail="Unsupported webhook version"
        )

    if event.get("event_type") != "message.received":

        return {"status": "ignored"}

    data = event.get("data")

    if not isinstance(data, dict):

        raise HTTPException(
            status_code=400,
            detail="Invalid event data"
        )

    if data.get("direction") != "inbound":

        return {"status": "ignored"}

    # --------------------------------------------------------
    # Validate chat and sender
    # --------------------------------------------------------

    chat = data.get("chat")

    sender_handle = data.get("sender_handle")

    if not isinstance(chat, dict):

        raise HTTPException(
            status_code=400,
            detail="Invalid chat"
        )

    if not isinstance(sender_handle, dict):

        raise HTTPException(
            status_code=400,
            detail="Invalid sender"
        )

    if chat.get("is_group") is not False:

        return {"status": "ignored"}

    owner = chat.get("owner_handle")

    if not isinstance(owner, dict):

        raise HTTPException(
            status_code=400,
            detail="Invalid chat owner"
        )

    if owner.get("handle") != phone:

        return {"status": "ignored"}

    if sender_handle.get("is_me") is not False:

        return {"status": "ignored"}

    # --------------------------------------------------------
    # Validate message identity
    # --------------------------------------------------------

    message_id = data.get("id")

    sender = sender_handle.get("handle")

    if not isinstance(message_id, str) or not message_id.strip():

        raise HTTPException(
            status_code=400,
            detail="Invalid message ID"
        )

    if not isinstance(sender, str) or not sender.strip():

        raise HTTPException(
            status_code=400,
            detail="Invalid sender"
        )

    # An email handle is an iMessage address, not an SMTP mailbox or SMS
    # number. Older events may omit service metadata.
    service = sender_handle.get("service")
    if "@" in sender and service is not None and (
        not isinstance(service, str)
        or service.lower() != "imessage"
    ):
        raise HTTPException(
            status_code=422,
            detail="Invalid iMessage sender service"
        )

    # --------------------------------------------------------
    # Extract text message content
    # --------------------------------------------------------

    parts = data.get("parts", [])

    if not isinstance(parts, list):

        raise HTTPException(
            status_code=400,
            detail="Invalid message parts"
        )

    text = "\n".join(
        part["value"]
        for part in parts
        if isinstance(part, dict)
        and part.get("type") == "text"
        and isinstance(part.get("value"), str)
    ).strip()

    attachments, rejected = extract_video_parts(parts)

    text = build_video_message(
        text,
        attachments,
        rejected,
    )

    if not text:

        return {"status": "ignored"}

    # --------------------------------------------------------
    # Persist incoming message
    # --------------------------------------------------------

    try:

        result = await run_in_threadpool(
            handle_incoming_message,
            sender,
            message_id,
            text,
            *([attachments] if attachments else [])
        )

    except services.InvalidDataError:

        raise HTTPException(
            status_code=422,
            detail="Invalid incoming message"
        ) from None

    except services.ConflictError:

        raise HTTPException(
            status_code=409,
            detail="Message identity conflict"
        ) from None

    except Exception as error:

        logger.error(
            "Incoming message persistence failed: %s",
            type(error).__name__
        )

        raise HTTPException(
            status_code=503,
            detail="Message processing temporarily unavailable"
        ) from None

    # --------------------------------------------------------
    # Acknowledge durable message registration
    # --------------------------------------------------------

    logger.info(
        "Linq incoming message status: %s",
        result["status"]
    )

    return {
        "status": result["status"],
        "event_id": event.get("event_id")
    }