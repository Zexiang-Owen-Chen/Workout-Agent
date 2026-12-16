import os

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from standardwebhooks.webhooks import (
    Webhook,
    WebhookVerificationError,
)

import services
from message_handler import handle_incoming_message


router = APIRouter()


@router.post("/webhooks/linq")
async def receive_linq_webhook(request: Request):

    secret = os.getenv("LINQ_WEBHOOK_SECRET")
    phone = os.getenv("LINQ_PHONE_NUMBER")

    if not secret or not phone:
        raise HTTPException(
            status_code=503,
            detail="Webhook is not configured",
        )

    raw_body = await request.body()

    try:
        verifier = Webhook(secret)
        event = verifier.verify(
            raw_body,
            dict(request.headers),
        )

    except WebhookVerificationError:
        raise HTTPException(
            status_code=401,
            detail="Invalid webhook signature",
        )

    if not isinstance(event, dict):
        raise HTTPException(
            status_code=400,
            detail="Invalid event",
        )

    if event.get("webhook_version") != "2026-02-03":
        raise HTTPException(
            status_code=400,
            detail="Unsupported webhook version",
        )

    if event.get("event_type") != "message.received":
        return {"status": "ignored"}

    data = event.get("data")

    if not isinstance(data, dict):
        raise HTTPException(
            status_code=400,
            detail="Invalid event data",
        )

    if data.get("direction") != "inbound":
        return {"status": "ignored"}

    chat = data.get("chat")
    sender_handle = data.get("sender_handle")

    if not isinstance(chat, dict):
        raise HTTPException(400, "Invalid chat")

    if not isinstance(sender_handle, dict):
        raise HTTPException(400, "Invalid sender")

    if chat.get("is_group") is not False:
        return {"status": "ignored"}

    owner = chat.get("owner_handle")

    if not isinstance(owner, dict):
        raise HTTPException(400, "Invalid chat owner")

    if owner.get("handle") != phone:
        return {"status": "ignored"}

    if sender_handle.get("is_me") is not False:
        return {"status": "ignored"}

    message_id = data.get("id")
    sender = sender_handle.get("handle")

    if not isinstance(message_id, str):
        raise HTTPException(400, "Invalid message ID")

    if not isinstance(sender, str):
        raise HTTPException(400, "Invalid sender")

    parts = data.get("parts", [])

    if not isinstance(parts, list):
        raise HTTPException(400, "Invalid message parts")

    text = "\n".join(
        part["value"]
        for part in parts
        if isinstance(part, dict)
        and part.get("type") == "text"
        and isinstance(part.get("value"), str)
    ).strip()

    if not text:
        return {"status": "ignored"}

    try:
        result = await run_in_threadpool(
            handle_incoming_message,
            sender,
            message_id,
            text,
        )

    except services.InvalidDataError:
        raise HTTPException(
            status_code=422,
            detail="Invalid incoming message",
        )

    print("MESSAGE STATUS:", result["status"])

    return {
        "status": result["status"],
        "event_id": event.get("event_id"),
    }