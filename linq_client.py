import os
from uuid import uuid4

import httpx
from dotenv import load_dotenv

from message_formatting import format_message

load_dotenv()

LINQ_BASE_URL = "https://api.linqapp.com/api/partner/v3"


def send_message(
    recipient: str,
    text: str,
    idempotency_key: str | None = None,
) -> dict:

    token = os.getenv("LINQ_API_TOKEN")
    sender = os.getenv("LINQ_PHONE_NUMBER")

    if not token or not sender:
        raise RuntimeError("Missing Linq configuration")

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }

    payload = {
        "from": sender,
        "to": [recipient],
        "message": {
            "parts": [
                {
                    "type": "text",
                    "value": format_message(text),
                }
            ],
            "idempotency_key": idempotency_key or str(uuid4()),
        },
    }

    response = httpx.post(
        f"{LINQ_BASE_URL}/chats",
        headers=headers,
        json=payload,
        timeout=30.0,
    )

    response.raise_for_status()

    return response.json()