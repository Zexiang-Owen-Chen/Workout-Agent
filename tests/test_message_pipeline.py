import threading
import time

import pytest

import database
import message_handler as handler

from message_worker import MessageWorker


# ============================================================
# Isolated test environment
# ============================================================

PHONE_A = "+447700900101"
PHONE_B = "+447700900102"


@pytest.fixture
def pipeline(tmp_path, monkeypatch):

    monkeypatch.setattr(
        database,
        "DB_NAME",
        str(tmp_path / "message_pipeline.db")
    )

    database.init_db()

    calls = {
        "ai": [],
        "send": []
    }

    def fake_generate_reply(history):

        calls["ai"].append(history)

        return "Test AI reply"

    def fake_send_message(
        recipient,
        text,
        idempotency_key=None
    ):

        calls["send"].append({
            "recipient": recipient,
            "text": text,
            "idempotency_key": idempotency_key
        })

        return {"success": True}

    monkeypatch.setattr(
        handler,
        "generate_reply",
        fake_generate_reply
    )

    monkeypatch.setattr(
        handler,
        "send_message",
        fake_send_message
    )

    return calls


def enqueue(
    message_id="message-001",
    text="I completed four sets of bench press.",
    phone=PHONE_A
):

    return handler.handle_incoming_message(
        phone,
        message_id,
        text
    )


def read_messages():

    conn = database.get_connection()

    try:

        rows = conn.execute(
            """
            SELECT *
            FROM messages
            ORDER BY id ASC
            """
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


def make_retry_due(message_id):

    conn = database.get_connection()

    try:

        conn.execute(
            """
            UPDATE messages
            SET next_retry_at = ?
            WHERE id = ?
            """,
            (
                "2000-01-01T00:00:00Z",
                message_id
            )
        )

        conn.commit()

    finally:
        conn.close()


def process_next():

    task = handler.claim_next_message()

    assert task is not None

    return handler.process_claimed_message(task)


def wait_until(condition, timeout=10):

    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:

        if condition():
            return True

        time.sleep(0.05)

    return False


# ============================================================
# 1. Durable message storage
# ============================================================

def test_incoming_message_is_persisted(pipeline):

    result = enqueue()

    assert result["status"] == "queued"

    rows = read_messages()

    assert len(rows) == 1

    assert rows[0]["role"] == "user"

    assert rows[0]["processing_status"] == "pending"

    assert rows[0]["retry_count"] == 0

    assert pipeline["ai"] == []

    assert pipeline["send"] == []


def test_duplicate_incoming_message(pipeline):

    first = enqueue()

    second = enqueue()

    assert second["status"] == "duplicate"

    assert first["message_id"] == second["message_id"]

    assert len(read_messages()) == 1


def test_conflicting_message_identity(pipeline):

    enqueue()

    with pytest.raises(handler.services.ConflictError):

        enqueue(text="Different message content")

    assert len(read_messages()) == 1


# ============================================================
# 2. Successful processing
# ============================================================

def test_successful_message_processing(pipeline):

    enqueue()

    result = process_next()

    assert result["status"] == "replied"

    rows = read_messages()

    assert len(rows) == 2

    assert rows[0]["role"] == "user"

    assert rows[1]["role"] == "assistant"

    assert all(
        row["processing_status"] == "completed"
        for row in rows
    )

    assert len(pipeline["ai"]) == 1

    assert len(pipeline["send"]) == 1

    assert (
        pipeline["send"][0]["recipient"]
        == PHONE_A
    )

    assert handler.claim_next_message() is None


def test_completed_message_not_processed_again(pipeline):

    enqueue()

    process_next()

    enqueue()

    assert handler.claim_next_message() is None

    assert len(pipeline["ai"]) == 1

    assert len(pipeline["send"]) == 1


# ============================================================
# 3. AI failure and retry
# ============================================================

def test_ai_failure_then_recovery(
    pipeline,
    monkeypatch
):

    original_generate = handler.generate_reply

    attempts = []

    def unstable_generate(history):

        attempts.append(1)

        if len(attempts) == 1:
            raise TimeoutError("Simulated AI timeout")

        return original_generate(history)

    monkeypatch.setattr(
        handler,
        "generate_reply",
        unstable_generate
    )

    queued = enqueue()

    result = process_next()

    assert result["status"] == "pending"

    message = read_message(queued["message_id"])

    assert message["retry_count"] == 1

    assert message["next_retry_at"] is not None

    assert handler.claim_next_message() is None

    assert pipeline["send"] == []

    make_retry_due(queued["message_id"])

    result = process_next()

    assert result["status"] == "replied"

    assert len(attempts) == 2

    assert len(pipeline["send"]) == 1


# ============================================================
# 4. Linq failure and reply reuse
# ============================================================

def test_send_failure_reuses_saved_reply(
    pipeline,
    monkeypatch
):

    original_send = handler.send_message

    attempted_keys = []

    def unstable_send(
        recipient,
        text,
        idempotency_key=None
    ):

        attempted_keys.append(idempotency_key)

        if len(attempted_keys) == 1:
            raise TimeoutError("Simulated Linq timeout")

        return original_send(
            recipient,
            text,
            idempotency_key
        )

    monkeypatch.setattr(
        handler,
        "send_message",
        unstable_send
    )

    queued = enqueue()

    result = process_next()

    assert result["status"] == "pending"

    assert len(pipeline["ai"]) == 1

    rows = read_messages()

    assert len(rows) == 2

    assert rows[1]["role"] == "assistant"

    assert rows[1]["processing_status"] == "pending"

    make_retry_due(queued["message_id"])

    result = process_next()

    assert result["status"] == "replied"

    assert len(pipeline["ai"]) == 1

    assert len(attempted_keys) == 2

    assert attempted_keys[0] is not None

    assert attempted_keys[0] == attempted_keys[1]

    assert len(read_messages()) == 2


# ============================================================
# 5. Retry exhaustion
# ============================================================

def test_retry_limit(
    pipeline,
    monkeypatch
):

    def unavailable_ai(history):

        raise TimeoutError("AI unavailable")

    monkeypatch.setattr(
        handler,
        "generate_reply",
        unavailable_ai
    )

    queued = enqueue()

    message_id = queued["message_id"]

    for attempt in range(handler.MAX_ATTEMPTS):

        make_retry_due(message_id)

        result = process_next()

        if attempt < handler.MAX_ATTEMPTS - 1:

            assert result["status"] == "pending"

        else:

            assert result["status"] == "failed"

    message = read_message(message_id)

    assert message["processing_status"] == "failed"

    assert message["retry_count"] == handler.MAX_ATTEMPTS

    assert handler.claim_next_message() is None

    assert len(pipeline["send"]) == 1

    assert (
        pipeline["send"][0]["text"]
        == handler.FAILURE_NOTICE
    )


# ============================================================
# 6. Interrupted processing recovery
# ============================================================

def test_stale_processing_recovery(pipeline):

    queued = enqueue()

    task = handler.claim_next_message()

    assert task is not None

    message_id = queued["message_id"]

    assert (
        read_message(message_id)["processing_status"]
        == "processing"
    )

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

        conn.commit()

    finally:
        conn.close()

    recovered = handler.recover_stale_messages()

    assert recovered == 1

    assert (
        read_message(message_id)["processing_status"]
        == "pending"
    )

    result = process_next()

    assert result["status"] == "replied"


def test_recent_processing_not_recovered(pipeline):

    queued = enqueue()

    handler.claim_next_message()

    recovered = handler.recover_stale_messages()

    assert recovered == 0

    assert (
        read_message(
            queued["message_id"]
        )["processing_status"]
        == "processing"
    )


# ============================================================
# 7. Conversation ordering
# ============================================================

def test_same_user_messages_processed_in_order(pipeline):

    first = enqueue(
        message_id="first",
        text="First message"
    )

    second = enqueue(
        message_id="second",
        text="Second message"
    )

    task = handler.claim_next_message()

    assert task["id"] == first["message_id"]

    assert handler.claim_next_message() is None

    handler.process_claimed_message(task)

    task = handler.claim_next_message()

    assert task["id"] == second["message_id"]

    handler.process_claimed_message(task)

    first_history = pipeline["ai"][0]

    second_history = pipeline["ai"][1]

    assert [
        item["content"]
        for item in first_history
    ] == [
        "First message"
    ]

    assert [
        item["content"]
        for item in second_history
    ] == [
        "First message",
        "Test AI reply",
        "Second message"
    ]


def test_pending_retry_blocks_later_same_user(
    pipeline,
    monkeypatch
):

    def unavailable_ai(history):

        raise TimeoutError("AI unavailable")

    monkeypatch.setattr(
        handler,
        "generate_reply",
        unavailable_ai
    )

    enqueue(
        message_id="first",
        text="First message"
    )

    enqueue(
        message_id="second",
        text="Second message"
    )

    process_next()

    assert handler.claim_next_message() is None


# ============================================================
# 8. Cross-user isolation
# ============================================================

def test_different_users_can_be_claimed(pipeline):

    first = enqueue(
        message_id="user-a",
        phone=PHONE_A
    )

    second = enqueue(
        message_id="user-b",
        phone=PHONE_B
    )

    task_a = handler.claim_next_message()

    task_b = handler.claim_next_message()

    assert task_a["id"] == first["message_id"]

    assert task_b["id"] == second["message_id"]

    assert task_a["user_id"] != task_b["user_id"]

    handler.process_claimed_message(task_a)

    handler.process_claimed_message(task_b)

    assert len(pipeline["send"]) == 2


def test_conversation_history_isolation(pipeline):

    enqueue(
        message_id="user-a",
        phone=PHONE_A,
        text="Private information A"
    )

    enqueue(
        message_id="user-b",
        phone=PHONE_B,
        text="Private information B"
    )

    process_next()

    process_next()

    history_a = pipeline["ai"][0]

    history_b = pipeline["ai"][1]

    assert [
        row["content"]
        for row in history_a
    ] == ["Private information A"]

    assert [
        row["content"]
        for row in history_b
    ] == ["Private information B"]


# ============================================================
# 9. Failure after external sending
# ============================================================

def test_completion_failure_reuses_idempotency_key(
    pipeline,
    monkeypatch
):

    original_complete = handler.mark_message_completed

    attempts = []

    def unstable_complete(task, reply_id):

        attempts.append(1)

        if len(attempts) == 1:

            raise RuntimeError(
                "Simulated database completion failure"
            )

        return original_complete(task, reply_id)

    monkeypatch.setattr(
        handler,
        "mark_message_completed",
        unstable_complete
    )

    queued = enqueue()

    result = process_next()

    assert result["status"] == "pending"

    assert len(pipeline["send"]) == 1

    make_retry_due(queued["message_id"])

    result = process_next()

    assert result["status"] == "replied"

    assert len(pipeline["ai"]) == 1

    assert len(pipeline["send"]) == 2

    assert (
        pipeline["send"][0]["idempotency_key"]
        == pipeline["send"][1]["idempotency_key"]
    )


# ============================================================
# 10. Real worker concurrency
# ============================================================

def test_worker_processes_queued_messages(pipeline):

    queued = enqueue()

    worker = MessageWorker()

    worker.start()

    try:

        completed = wait_until(
            lambda: read_message(
                queued["message_id"]
            )["processing_status"] == "completed"
        )

        assert completed

    finally:

        worker.stop()

    assert len(pipeline["send"]) == 1


def test_worker_parallel_users(
    pipeline,
    monkeypatch
):

    barrier = threading.Barrier(
        parties=2,
        timeout=5
    )

    def parallel_generate(history):

        barrier.wait()

        return "Parallel reply"

    monkeypatch.setattr(
        handler,
        "generate_reply",
        parallel_generate
    )

    first = enqueue(
        message_id="parallel-a",
        phone=PHONE_A
    )

    second = enqueue(
        message_id="parallel-b",
        phone=PHONE_B
    )

    worker = MessageWorker()

    worker.start()

    try:

        completed = wait_until(
            lambda: all(
                read_message(message_id)
                ["processing_status"] == "completed"
                for message_id in [
                    first["message_id"],
                    second["message_id"]
                ]
            )
        )

        assert completed

    finally:

        worker.stop()

    assert len(pipeline["send"]) == 2

def test_email_users_have_separate_durable_history(pipeline):
    first = enqueue(message_id="email-1", text="My squat", phone="First@example.com")
    assert process_next()["status"] == "replied"

    second = enqueue(message_id="email-2", text="My bench press", phone="SECOND@example.com")
    assert process_next()["status"] == "replied"

    third = enqueue(message_id="email-3", text="What did I do?", phone="first@example.com")
    assert process_next()["status"] == "replied"

    assert first["user_id"] == third["user_id"]
    assert first["user_id"] != second["user_id"]
    assert [call["recipient"] for call in pipeline["send"]] == [
        "first@example.com", "second@example.com", "first@example.com",
    ]
    history = pipeline["ai"][-1]
    assert any(row["content"] == "My squat" for row in history)
    assert not any(row["content"] == "My bench press" for row in history)


def test_concurrent_email_registration(pipeline):
    from concurrent.futures import ThreadPoolExecutor

    def register(index):
        email = "Case+Gym@Example.com" if index % 2 else "case+gym@example.com"
        return handler.get_or_create_user(email)["id"]

    with ThreadPoolExecutor(max_workers=8) as executor:
        ids = list(executor.map(register, range(20)))

    assert len(set(ids)) == 1
    with database.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM linq_email_identities").fetchone()[0] == 1
