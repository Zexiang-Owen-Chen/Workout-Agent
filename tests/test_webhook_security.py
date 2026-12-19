import base64
import hashlib
import hmac
import json
import time

import pytest

from fastapi.testclient import TestClient

import database
import message_handler as handler

from main import app
from message_worker import MessageWorker


SECRET_BYTES = b"workout-agent-test-webhook-secret"

SECRET = "whsec_" + base64.b64encode(
    SECRET_BYTES
).decode()

OWNER_PHONE = "+12025550101"
USER_PHONE = "+447700900101"

WEBHOOK_URL = "/webhooks/linq"


@pytest.fixture
def client(tmp_path, monkeypatch):

    monkeypatch.setattr(
        database,
        "DB_NAME",
        str(tmp_path / "webhook_test.db")
    )

    monkeypatch.setenv(
        "WORKOUT_API_KEY",
        "test-only-api-key-12345678901234567890"
    )

    monkeypatch.setenv(
        "LINQ_WEBHOOK_SECRET",
        SECRET
    )

    monkeypatch.setenv(
        "LINQ_PHONE_NUMBER",
        OWNER_PHONE
    )

    monkeypatch.setattr(
        MessageWorker,
        "start",
        lambda self: None
    )

    monkeypatch.setattr(
        MessageWorker,
        "stop",
        lambda self: None
    )

    monkeypatch.setattr(
        handler,
        "send_message",
        lambda **kwargs: {"success": True}
    )

    with TestClient(app) as test_client:

        yield test_client


def make_event(
    message_id="test-message-001",
    text="Bench press 60 kg for 12 reps"
):

    return {
        "event_id": "test-event-001",
        "webhook_version": "2026-02-03",
        "event_type": "message.received",
        "data": {
            "id": message_id,
            "direction": "inbound",
            "chat": {
                "is_group": False,
                "owner_handle": {
                    "handle": OWNER_PHONE,
                    "is_me": True
                }
            },
            "sender_handle": {
                "handle": USER_PHONE,
                "is_me": False
            },
            "parts": [
                {
                    "type": "text",
                    "value": text
                }
            ]
        }
    }


def signed_headers(
    body,
    timestamp=None,
    secret=SECRET_BYTES
):

    if timestamp is None:

        timestamp = int(time.time())

    webhook_id = "test-webhook-001"

    signed_content = (
        f"{webhook_id}.{timestamp}.".encode()
        + body
    )

    signature = base64.b64encode(
        hmac.new(
            secret,
            signed_content,
            hashlib.sha256
        ).digest()
    ).decode()

    return {
        "content-type": "application/json",
        "webhook-id": webhook_id,
        "webhook-timestamp": str(timestamp),
        "webhook-signature": f"v1,{signature}"
    }


def post_event(client, event, **kwargs):

    body = json.dumps(event).encode()

    return client.post(
        WEBHOOK_URL,
        content=body,
        headers=signed_headers(body, **kwargs)
    )


def read_messages():

    conn = database.get_connection()

    try:

        rows = conn.execute(
            "SELECT * FROM messages ORDER BY id"
        ).fetchall()

        return [dict(row) for row in rows]

    finally:

        conn.close()


def read_message(message_id):

    return next(
        row
        for row in read_messages()
        if row["id"] == message_id
    )


def make_stale(message_id, attempts=None):

    conn = database.get_connection()

    try:

        conn.execute(
            """
            UPDATE messages

            SET processing_started_at = ?

            WHERE id = ?
            """,
            (
                "2000-01-01T00:00:00Z",
                message_id
            )
        )

        if attempts is not None:

            conn.execute(
                """
                UPDATE messages

                SET retry_count = ?

                WHERE id = ?
                """,
                (attempts, message_id)
            )

        conn.commit()

    finally:

        conn.close()


# ============================================================
# Webhook security tests
# ============================================================

def test_valid_signed_webhook(client):

    response = post_event(
        client,
        make_event()
    )

    assert response.status_code == 200
    assert response.json()["status"] == "queued"

    messages = read_messages()

    assert len(messages) == 1
    assert messages[0]["processing_status"] == "pending"


def test_missing_signature(client):

    response = client.post(
        WEBHOOK_URL,
        json=make_event()
    )

    assert response.status_code == 401
    assert read_messages() == []


def test_invalid_signature(client):

    response = post_event(
        client,
        make_event(),
        secret=b"incorrect-secret"
    )

    assert response.status_code == 401
    assert read_messages() == []


def test_expired_signature(client):

    response = post_event(
        client,
        make_event(),
        timestamp=int(time.time()) - 3600
    )

    assert response.status_code == 401
    assert read_messages() == []


def test_modified_signed_payload(client):

    body = json.dumps(make_event()).encode()

    headers = signed_headers(body)

    modified_body = body.replace(
        b"60 kg",
        b"90 kg"
    )

    response = client.post(
        WEBHOOK_URL,
        content=modified_body,
        headers=headers
    )

    assert response.status_code == 401
    assert read_messages() == []


def test_duplicate_webhook(client):

    event = make_event()

    first = post_event(client, event)
    second = post_event(client, event)

    assert first.status_code == 200
    assert second.status_code == 200

    assert first.json()["status"] == "queued"
    assert second.json()["status"] == "duplicate"

    assert len(read_messages()) == 1


def test_conflicting_message_identity(client):

    first = post_event(
        client,
        make_event(text="Bench press 60 kg")
    )

    second = post_event(
        client,
        make_event(text="Bench press 90 kg")
    )

    assert first.status_code == 200
    assert second.status_code == 409

    messages = read_messages()

    assert len(messages) == 1
    assert messages[0]["content"] == "Bench press 60 kg"


def test_group_message_ignored(client):

    event = make_event()

    event["data"]["chat"]["is_group"] = True

    response = post_event(client, event)

    assert response.status_code == 200
    assert response.json()["status"] == "ignored"
    assert read_messages() == []


def test_wrong_owner_ignored(client):

    event = make_event()

    event["data"]["chat"]["owner_handle"][
        "handle"
    ] = "+12025550102"

    response = post_event(client, event)

    assert response.status_code == 200
    assert response.json()["status"] == "ignored"
    assert read_messages() == []


def test_outbound_message_ignored(client):

    event = make_event()

    event["data"]["direction"] = "outbound"

    response = post_event(client, event)

    assert response.status_code == 200
    assert response.json()["status"] == "ignored"
    assert read_messages() == []


def test_self_message_ignored(client):

    event = make_event()

    event["data"]["sender_handle"]["is_me"] = True

    response = post_event(client, event)

    assert response.status_code == 200
    assert response.json()["status"] == "ignored"
    assert read_messages() == []


def test_unsupported_version(client):

    event = make_event()

    event["webhook_version"] = "1900-01-01"

    response = post_event(client, event)

    assert response.status_code == 400
    assert read_messages() == []


def test_invalid_message_parts(client):

    event = make_event()

    event["data"]["parts"] = "invalid"

    response = post_event(client, event)

    assert response.status_code == 400
    assert read_messages() == []


def test_empty_message_ignored(client):

    response = post_event(
        client,
        make_event(text="   ")
    )

    assert response.status_code == 200
    assert response.json()["status"] == "ignored"
    assert read_messages() == []


def test_oversized_payload(client):

    response = client.post(
        WEBHOOK_URL,
        content=b"x" * (1024 * 1024 + 1)
    )

    assert response.status_code == 413
    assert read_messages() == []


def test_reserved_reply_namespace(client):

    response = post_event(
        client,
        make_event(message_id="reply:forged")
    )

    assert response.status_code == 422
    assert read_messages() == []


def test_missing_webhook_configuration(
    client,
    monkeypatch
):

    monkeypatch.delenv(
        "LINQ_WEBHOOK_SECRET",
        raising=False
    )

    response = post_event(
        client,
        make_event()
    )

    assert response.status_code == 503
    assert read_messages() == []


# ============================================================
# Crash recovery tests
# ============================================================

def test_recovery_attempt_limit(client):

    post_event(client, make_event())

    task = handler.claim_next_message()

    assert task is not None

    make_stale(
        task["id"],
        attempts=handler.MAX_ATTEMPTS
    )

    assert handler.recover_stale_messages() == 1

    message = read_message(task["id"])

    assert message["processing_status"] == "failed"
    assert message["retry_count"] == handler.MAX_ATTEMPTS
    assert message["next_retry_at"] is None

    assert handler.claim_next_message() is None


def test_active_task_not_recovered(client):

    post_event(client, make_event())

    task = handler.claim_next_message()

    assert task is not None

    make_stale(task["id"])

    recovered = handler.recover_stale_messages(
        active_message_ids={task["id"]}
    )

    assert recovered == 0

    message = read_message(task["id"])

    assert message["processing_status"] == "processing"


def test_recovery_during_active_processing(client):

    first = handler.handle_incoming_message(
        USER_PHONE,
        "active-message",
        "First user"
    )

    second = handler.handle_incoming_message(
        "+447700900102",
        "interrupted-message",
        "Second user"
    )

    active = handler.claim_next_message()
    interrupted = handler.claim_next_message()

    assert active["id"] == first["message_id"]
    assert interrupted["id"] == second["message_id"]

    make_stale(active["id"])
    make_stale(interrupted["id"])

    recovered = handler.recover_stale_messages(
        active_message_ids={active["id"]}
    )

    assert recovered == 1

    assert read_message(
        active["id"]
    )["processing_status"] == "processing"

    assert read_message(
        interrupted["id"]
    )["processing_status"] == "pending"

    reclaimed = handler.claim_next_message()

    assert reclaimed["id"] == interrupted["id"]
    assert reclaimed["retry_count"] == 2


def test_terminal_recovery_marks_saved_reply_failed(
    client
):

    post_event(client, make_event())

    task = handler.claim_next_message()

    reply = handler.save_generated_reply(
        task,
        "Test saved reply"
    )

    make_stale(
        task["id"],
        attempts=handler.MAX_ATTEMPTS
    )

    assert handler.recover_stale_messages() == 1

    assert read_message(
        task["id"]
    )["processing_status"] == "failed"

    assert read_message(
        reply["id"]
    )["processing_status"] == "failed"


def test_failed_task_does_not_block_later_message(
    client
):

    first = handler.handle_incoming_message(
        USER_PHONE,
        "first-message",
        "First message"
    )

    second = handler.handle_incoming_message(
        USER_PHONE,
        "second-message",
        "Second message"
    )

    task = handler.claim_next_message()

    assert task["id"] == first["message_id"]

    make_stale(
        task["id"],
        attempts=handler.MAX_ATTEMPTS
    )

    handler.recover_stale_messages()

    next_task = handler.claim_next_message()

    assert next_task is not None
    assert next_task["id"] == second["message_id"]

def test_signed_imessage_email_webhook_and_reply(client, monkeypatch):
    event = make_event(message_id="email-incoming-001", text="Hello coach")
    event["data"]["sender_handle"].update({
        "handle": "User+Gym@Example.com",
        "service": "iMessage",
    })

    response = post_event(client, event)
    assert response.status_code == 200
    assert response.json()["status"] == "queued"

    # Case variation and webhook replay must not create another user/message.
    event["data"]["sender_handle"]["handle"] = "user+gym@example.com"
    response = post_event(client, event)
    assert response.status_code == 200
    assert response.json()["status"] == "duplicate"

    calls = []
    monkeypatch.setattr(handler, "generate_reply", lambda history: "Hello!")
    monkeypatch.setattr(handler, "send_message", lambda **kwargs: calls.append(kwargs))
    task = handler.claim_next_message()
    assert task["recipient"] == "user+gym@example.com"
    assert handler.process_claimed_message(task)["status"] == "replied"
    assert calls[0]["recipient"] == "user+gym@example.com"
    assert calls[0]["text"] == "Hello!"

    # A phone sender continues to have an independent account, even if the
    # text contains the email address of the previous user.
    phone_event = make_event(message_id="phone-incoming-002", text="user+gym@example.com")
    assert post_event(client, phone_event).status_code == 200
    rows = [row for row in read_messages() if row["role"] == "user"]
    assert len(rows) == 2
    assert rows[0]["user_id"] != rows[1]["user_id"]


@pytest.mark.parametrize("email", [
    "bad@@example.com",
    "bad address@example.com",
    "bad..address@example.com",
    "bad@example",
    "bad@-example.com",
    "a" * 65 + "@example.com",
])
def test_malformed_imessage_email_rejected(client, email):
    event = make_event()
    event["data"]["sender_handle"].update({"handle": email, "service": "iMessage"})
    assert post_event(client, event).status_code == 422
    assert read_messages() == []
    conn = database.get_connection()
    try:
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
    finally:
        conn.close()


def test_email_without_imessage_service_rejected(client):
    event = make_event()
    event["data"]["sender_handle"].update({
        "handle": "user@example.com", "service": "SMS",
    })
    assert post_event(client, event).status_code == 422
    assert read_messages() == []


def test_email_requires_valid_webhook_signature(client):
    event = make_event()
    event["data"]["sender_handle"]["handle"] = "user@example.com"
    assert client.post(WEBHOOK_URL, json=event).status_code == 401
    assert read_messages() == []
