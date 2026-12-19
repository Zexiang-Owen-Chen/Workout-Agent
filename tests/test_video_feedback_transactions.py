import sqlite3

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

import database
import video_operations
import video_feedback
import message_handler


@pytest.fixture
def db(tmp_path, monkeypatch):

    path = tmp_path / "feedback_test.db"

    def connect():

        conn = sqlite3.connect(
            path,
            timeout=10,
        )

        conn.row_factory = sqlite3.Row

        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")

        return conn

    monkeypatch.setattr(
        database,
        "get_connection",
        connect,
    )

    database.init_db()

    with closing(connect()) as conn:

        conn.executemany(
            """
            INSERT INTO users (
                id,
                name,
                phone
            )
            VALUES (?, ?, ?)
            """,
            [
                (1, "Test User A", "+447700900001"),
                (2, "Test User B", "+447700900002"),
            ],
        )

        conn.commit()

    return connect


def insert_message(
    db,
    user_id,
    content="Analyse my squat",
    status="completed",
):

    with closing(db()) as conn:

        cursor = conn.execute(
            """
            INSERT INTO messages (
                user_id,
                channel,
                role,
                content,
                processing_status
            )
            VALUES (?, 'linq', 'user', ?, ?)
            """,
            (user_id, content, status),
        )

        message_id = cursor.lastrowid

        conn.commit()

    return message_id


def prepare_video(db, user_id=1):

    message_id = insert_message(
        db,
        user_id,
    )

    attachment = video_operations.register_video(
        user_id,
        message_id,
        0,
        "https://cdn.linqapp.com/test.mp4",
        "video/mp4",
    )

    video_operations.request_analysis(
        user_id,
        attachment["id"],
        "squat",
    )

    task = video_operations.claim_next_video()

    assert task["user_id"] == user_id

    video_operations.complete_analysis(
        task,
        {
            "status": "done",
            "quality": "good",
            "confidence": 0.9,
            "view": "side",
            "rep_count": 1,
            "overall_score": 85,
            "summary": "One repetition detected.",
            "reps": [
                {
                    "rep_number": 1,
                    "score": 85,
                    "metrics": {},
                    "issues": [],
                }
            ],
        },
    )

    return attachment["id"]


def read_message(db, message_id):

    with closing(db()) as conn:

        row = conn.execute(
            """
            SELECT *
            FROM messages
            WHERE id = ?
            """,
            (message_id,),
        ).fetchone()

        return dict(row) if row else None


def read_feedback(db, attachment_id):

    with closing(db()) as conn:

        row = conn.execute(
            """
            SELECT *
            FROM video_feedback
            WHERE attachment_id = ?
            """,
            (attachment_id,),
        ).fetchone()

        return dict(row) if row else None


def test_claim_feedback_persists_message(db):

    attachment_id = prepare_video(db)

    task = video_feedback.claim_feedback()

    assert task is not None

    assert task["attachment_id"] == attachment_id

    message = read_message(
        db,
        task["message_id"],
    )

    feedback = read_feedback(
        db,
        attachment_id,
    )

    assert message["role"] == "assistant"

    assert message["user_id"] == 1

    assert message["processing_status"] == "processing"

    assert feedback["status"] == "processing"

    assert feedback["message_id"] == message["id"]


def test_duplicate_feedback_claim(db):

    prepare_video(db)

    assert video_feedback.claim_feedback() is not None

    assert video_feedback.claim_feedback() is None


def test_concurrent_feedback_claim(db):

    prepare_video(db)

    with ThreadPoolExecutor(max_workers=8) as executor:

        results = list(
            executor.map(
                lambda _: video_feedback.claim_feedback(),
                range(20),
            )
        )

    claimed = [
        result
        for result in results
        if result is not None
    ]

    assert len(claimed) == 1

    with closing(db()) as conn:

        count = conn.execute(
            "SELECT COUNT(*) FROM video_feedback"
        ).fetchone()[0]

    assert count == 1


def test_pending_message_blocks_feedback(db):

    prepare_video(db)

    insert_message(
        db,
        1,
        "Another question",
        "pending",
    )

    assert video_feedback.claim_feedback() is None


def test_feedback_blocks_same_user_message(db):

    prepare_video(db)

    feedback = video_feedback.claim_feedback()

    assert feedback is not None

    insert_message(
        db,
        1,
        "Another question",
        "pending",
    )

    assert message_handler.claim_next_message() is None


def test_feedback_does_not_block_other_user(db):

    prepare_video(db)

    assert video_feedback.claim_feedback() is not None

    message_id = insert_message(
        db,
        2,
        "Hello",
        "pending",
    )

    task = message_handler.claim_next_message()

    assert task is not None

    assert task["id"] == message_id

    assert task["user_id"] == 2


def test_feedback_recipient_isolation(db):

    first_id = prepare_video(db, 1)

    second_id = prepare_video(db, 2)

    first = video_feedback.claim_feedback()

    second = video_feedback.claim_feedback()

    assert first["attachment_id"] == first_id

    assert second["attachment_id"] == second_id

    assert first["recipient"] == "+447700900001"

    assert second["recipient"] == "+447700900002"

    assert first["user_id"] != second["user_id"]


def test_personalised_feedback_is_persisted(
    db,
    monkeypatch,
):

    prepare_video(db)

    task = video_feedback.claim_feedback()

    personalised = "Your squat analysis is ready."

    monkeypatch.setattr(
        video_feedback,
        "generate_video_feedback",
        lambda task: personalised,
    )

    prepared = (
        video_feedback.prepare_personalised_feedback(
            task
        )
    )

    assert prepared is not None

    assert prepared["content"] == personalised

    message = read_message(
        db,
        task["message_id"],
    )

    assert message["content"] == personalised


def test_ai_failure_preserves_fallback(
    db,
    monkeypatch,
):

    prepare_video(db)

    task = video_feedback.claim_feedback()

    original = task["content"]

    def fail(*args, **kwargs):

        raise RuntimeError("Simulated AI failure")

    monkeypatch.setattr(
        video_feedback,
        "generate_video_feedback",
        fail,
    )

    prepared = (
        video_feedback.prepare_personalised_feedback(
            task
        )
    )

    assert prepared is not None

    assert prepared["content"] == original

    message = read_message(
        db,
        task["message_id"],
    )

    assert message["content"] == original


def test_successful_delivery(
    db,
    monkeypatch,
):

    attachment_id = prepare_video(db)

    task = video_feedback.claim_feedback()

    calls = []

    def send(recipient, text, *args, **kwargs):

        calls.append((recipient, text))

        stored = read_message(
            db,
            task["message_id"],
        )

        assert stored["content"] == text

        return {"accepted": True}

    monkeypatch.setattr(
        video_feedback,
        "send_message",
        send,
    )

    video_feedback.deliver_feedback(task)

    assert len(calls) == 1

    assert calls[0][0] == "+447700900001"

    feedback = read_feedback(
        db,
        attachment_id,
    )

    assert feedback["status"] == "sent"

    message = read_message(
        db,
        task["message_id"],
    )

    assert message["processing_status"] == "completed"

    assert video_feedback.claim_feedback() is None


def test_delivery_failure_is_not_retried(
    db,
    monkeypatch,
):

    attachment_id = prepare_video(db)

    task = video_feedback.claim_feedback()

    calls = []

    def fail(*args, **kwargs):

        calls.append(True)

        raise TimeoutError("Delivery uncertain")

    monkeypatch.setattr(
        video_feedback,
        "send_message",
        fail,
    )

    video_feedback.deliver_feedback(task)

    assert len(calls) == 1

    feedback = read_feedback(
        db,
        attachment_id,
    )

    assert feedback["status"] == "uncertain"

    message = read_message(
        db,
        task["message_id"],
    )

    assert message["processing_status"] == "failed"

    assert video_feedback.claim_feedback() is None


def test_feedback_transaction_rollback(db):

    attachment_id = prepare_video(db)

    with closing(db()) as conn:

        conn.execute(
            """
            CREATE TRIGGER reject_feedback
            BEFORE INSERT ON video_feedback
            BEGIN
                SELECT RAISE(
                    ABORT,
                    'Simulated feedback storage failure'
                );
            END
            """
        )

        conn.commit()

    with pytest.raises(sqlite3.IntegrityError):

        video_feedback.claim_feedback()

    assert read_feedback(
        db,
        attachment_id,
    ) is None

    with closing(db()) as conn:

        count = conn.execute(
            """
            SELECT COUNT(*)
            FROM messages
            WHERE role = 'assistant'
            """
        ).fetchone()[0]

    assert count == 0


def test_database_integrity(db):

    prepare_video(db)

    video_feedback.claim_feedback()

    with closing(db()) as conn:

        assert conn.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0] == "ok"

        assert conn.execute(
            "PRAGMA foreign_key_check"
        ).fetchall() == []


def insert_active_proactive(db, user_id):

    with closing(db()) as conn:

        cursor = conn.execute(
            """
            INSERT INTO messages (
                user_id,
                channel,
                role,
                content,
                external_id,
                processing_status
            )
            VALUES (
                ?, 'linq', 'assistant',
                'Test proactive message',
                ?, 'processing'
            )
            """,
            (
                user_id,
                f"linq:proactive:test-{user_id}",
            ),
        )

        conn.commit()

        return cursor.lastrowid


def test_proactive_blocks_same_user_video_feedback(db):

    prepare_video(db, 1)

    insert_active_proactive(db, 1)

    assert video_feedback.claim_feedback() is None


def test_proactive_does_not_block_other_user_feedback(db):

    prepare_video(db, 1)

    second_id = prepare_video(db, 2)

    insert_active_proactive(db, 1)

    task = video_feedback.claim_feedback()

    assert task is not None

    assert task["attachment_id"] == second_id

    assert task["user_id"] == 2


def test_video_feedback_blocks_second_same_user_feedback(db):

    prepare_video(db, 1)

    prepare_video(db, 1)

    assert video_feedback.claim_feedback() is not None

    assert video_feedback.claim_feedback() is None


def test_video_feedback_blocks_proactive_permission(db):

    from proactive_policy import evaluate_contact_permission

    prepare_video(db, 1)

    assert video_feedback.claim_feedback() is not None

    with closing(db()) as conn:

        permission = evaluate_contact_permission(
            conn,
            1,
        )

        assert (
            "video_feedback_in_progress"
            in permission["blocking_reasons"]
        )


def test_video_feedback_does_not_block_other_user_permission(db):

    from proactive_policy import evaluate_contact_permission

    prepare_video(db, 1)

    assert video_feedback.claim_feedback() is not None

    with closing(db()) as conn:

        permission = evaluate_contact_permission(
            conn,
            2,
        )

        assert (
            "video_feedback_in_progress"
            not in permission["blocking_reasons"]
        )


def test_concurrent_feedback_same_user_multiple_videos(db):

    for _ in range(3):

        prepare_video(db, 1)

    with ThreadPoolExecutor(max_workers=8) as executor:

        results = list(
            executor.map(
                lambda _: video_feedback.claim_feedback(),
                range(20),
            )
        )

    claimed = [
        result
        for result in results
        if result is not None
    ]

    assert len(claimed) == 1


def test_email_video_feedback_returns_to_email_user(db, monkeypatch):
    user = message_handler.get_or_create_user("video@example.com")
    attachment_id = prepare_video(db, user_id=user["id"])
    task = video_feedback.claim_feedback()
    assert task["recipient"] == "video@example.com"
    assert task["user_id"] == user["id"]
    monkeypatch.setattr(
        video_feedback, "generate_video_feedback", lambda task: "Your analysis is ready.",
    )
    task = video_feedback.prepare_personalised_feedback(task)
    assert task is not None
    calls = []
    monkeypatch.setattr(
        video_feedback, "send_message", lambda **kwargs: calls.append(kwargs),
    )
    video_feedback.deliver_feedback(task)
    assert calls[0]["recipient"] == "video@example.com"
    assert calls[0]["text"] == "Your analysis is ready."
    assert read_feedback(db, attachment_id)["status"] == "sent"
