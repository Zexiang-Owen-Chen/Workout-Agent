import re
import hashlib

import services

from ai_agent import generate_reply
from linq_client import send_message


def get_or_create_user(phone: str) -> dict:
    phone = phone.strip()

    if not re.fullmatch(r"\+[1-9][0-9]{1,14}", phone):
        raise services.InvalidDataError("Invalid sender phone number")

    user = services.find_user_by_phone(phone)

    if user is not None:
        return user

    try:
        return services.register_user({
            "name": "New User",
            "phone": phone,
        })

    except services.ConflictError:
        user = services.find_user_by_phone(phone)

        if user is None:
            raise

        return user


def handle_incoming_message(
    sender: str,
    message_id: str,
    text: str,
) -> dict:

    text = text.strip()
    message_id = message_id.strip()

    if not message_id:
        raise services.InvalidDataError("Missing message ID")

    if not text:
        return {"status": "ignored"}

    external_id = f"linq:{message_id}"

    user = get_or_create_user(sender)
    user_id = user["id"]

    try:
        message = services.create_user_record(
            resource="messages",
            user_id=user_id,
            data={
                "channel": "linq",
                "role": "user",
                "content": text,
                "external_id": external_id,
            },
        )

    except services.ConflictError:
        return {"status": "duplicate"}

    history = services.get_conversation_history(
        user_id=user_id,
        limit=50,
    )

    try:
        reply = generate_reply(history)

    except Exception as error:
        print("AI ERROR:", type(error).__name__)

        return {
            "status": "ai_failed",
            "user_id": user_id,
        }

    reply_external_id = f"linq:reply:{message_id}"

    services.create_user_record(
        resource="messages",
        user_id=user_id,
        data={
            "channel": "linq",
            "role": "assistant",
            "content": reply,
            "external_id": reply_external_id,
        },
    )

    idempotency_key = hashlib.sha256(
        reply_external_id.encode("utf-8")
    ).hexdigest()

    try:
        send_message(
            recipient=sender,
            text=reply,
            idempotency_key=idempotency_key,
        )

    except Exception as error:
        print("LINQ SEND ERROR:", type(error).__name__)

        return {
            "status": "send_failed",
            "user_id": user_id,
        }

    return {
        "status": "replied",
        "user_id": user_id,
        "user": user,
        "message": message,
        "reply": reply,
    }