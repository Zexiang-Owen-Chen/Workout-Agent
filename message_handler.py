import hashlib
import logging
import re

from datetime import datetime, timedelta, timezone

import database
import services

from schemas import normalize_phone
from ai_agent import generate_reply
from linq_client import send_message

from video_database import initialise_video_schema

from video_operations import (
    register_video_in_transaction,
)


logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
RETRY_DELAYS = (5, 15, 60, 180)
PROCESSING_TIMEOUT = 300

FAILURE_NOTICE = (
    "Sorry, I couldn't finish processing your last message. "
    "Some changes may already have been saved. "
    "Please ask me to check your records before trying again."
)


# ============================================================
# Time utilities
# ============================================================

def utc_now() -> str:

    return datetime.now(timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def utc_after(seconds: int) -> str:

    return (
        datetime.now(timezone.utc)
        + timedelta(seconds=seconds)
    ).strftime("%Y-%m-%dT%H:%M:%SZ")


# ============================================================
# User identity
# ============================================================

def normalize_imessage_email(value: str) -> str:
    """Canonicalise an ASCII iMessage address, without guessing aliases."""

    if not isinstance(value, str):
        raise services.InvalidDataError("Invalid iMessage email address")

    value = value.strip()

    if len(value) > 254 or not value.isascii() or value.count("@") != 1:
        raise services.InvalidDataError("Invalid iMessage email address")

    local, domain = value.split("@")
    atom = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
    label = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"

    if (
        len(local) > 64
        or not re.fullmatch(atom + r"(?:\." + atom + r")*", local)
        or not re.fullmatch(label + r"(?:\." + label + r")+", domain)
    ):
        raise services.InvalidDataError("Invalid iMessage email address")

    return value.lower()


def get_or_create_email_user(sender: str) -> dict:
    email = normalize_imessage_email(sender)
    conn = database.get_connection()

    try:
        conn.execute("BEGIN IMMEDIATE")

        row = conn.execute(
            """
            SELECT u.*
            FROM linq_email_identities AS e
            JOIN users AS u ON u.id = e.user_id
            WHERE e.email = ?
            """,
            (email,),
        ).fetchone()

        if row is None:
            cursor = conn.execute(
                "INSERT INTO users (name) VALUES (?)",
                ("New User",),
            )
            user_id = cursor.lastrowid

            conn.execute(
                """
                INSERT INTO linq_email_identities (user_id, email)
                VALUES (?, ?)
                """,
                (user_id, email),
            )

            row = conn.execute(
                "SELECT * FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()

        conn.commit()
        return dict(row)

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


def get_or_create_user(sender: str) -> dict:
    if not isinstance(sender, str) or not sender.strip():
        raise services.InvalidDataError("Invalid sender")

    if "@" in sender:
        return get_or_create_email_user(sender)

    phone = sender

    try:

        phone = normalize_phone(phone)

    except ValueError as error:

        raise services.InvalidDataError(
            str(error)
        ) from None

    user = services.find_user_by_phone(phone)

    if user is not None:
        return user

    try:

        return services.register_user({
            "name": "New User",
            "phone": phone
        })

    except services.ConflictError:

        user = services.find_user_by_phone(phone)

        if user is None:
            raise

        return user


# ============================================================
# Durable incoming message registration
# ============================================================

def handle_incoming_message(
    sender: str,
    message_id: str,
    text: str,
    video_attachments=None,
) -> dict:

    video_attachments = video_attachments or []

    if not isinstance(message_id, str):
        raise services.InvalidDataError(
            "Invalid message ID"
        )

    if not isinstance(text, str):
        raise services.InvalidDataError(
            "Invalid message text"
        )

    message_id = message_id.strip()
    text = text.strip()

    if not message_id:
        raise services.InvalidDataError(
            "Missing message ID"
        )

    if message_id.startswith("reply:"):
        raise services.InvalidDataError(
            "Invalid message ID namespace"
        )

    if not text:
        return {"status": "ignored"}

    external_id = f"linq:{message_id}"

    payload = services.validate_payload(
        "messages",
        {
            "channel": "linq",
            "role": "user",
            "content": text,
            "external_id": external_id
        }
    )

    user = get_or_create_user(sender)

    user_id = user["id"]

    conn = database.get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        existing = conn.execute(
            """
            SELECT id, user_id, content, role, channel
            FROM messages
            WHERE external_id = ?
            """,
            (external_id,)
        ).fetchone()

        if existing is not None:

            if (
                existing["user_id"] != user_id
                or existing["content"] != text
                or existing["role"] != "user"
                or existing["channel"] != "linq"
            ):

                raise services.ConflictError(
                    "Message identity conflict"
                )

            conn.commit()

            return {
                "status": "duplicate",
                "user_id": user_id,
                "message_id": existing["id"]
            }

        cursor = conn.execute(
            """
            INSERT INTO messages (
                user_id,
                channel,
                role,
                content,
                external_id,
                processing_status,
                retry_count,
                next_retry_at
            )

            VALUES (?, ?, ?, ?, ?, 'pending', 0, ?)
            """,
            (
                user_id,
                payload["channel"],
                payload["role"],
                payload["content"],
                payload["external_id"],
                utc_now()
            )
        )

        internal_id = cursor.lastrowid

        if video_attachments:

            initialise_video_schema(conn)

            for attachment in video_attachments:

                register_video_in_transaction(
                    conn,
                    user_id=user_id,
                    message_id=internal_id,
                    **attachment,
                )

        conn.commit()

        return {
            "status": "queued",
            "user_id": user_id,
            "message_id": internal_id
        }

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


# ============================================================
# Reply identity
# ============================================================

def get_reply_external_id(task: dict) -> str:

    original_id = task["external_id"].removeprefix(
        "linq:"
    )

    return f"linq:reply:{original_id}"


# ============================================================
# Best-effort failure notification
# ============================================================

def send_failure_notice(task: dict) -> None:

    if not task.get("recipient"):
        return

    notice_key = hashlib.sha256(
        f"failure:{task['external_id']}".encode("utf-8")
    ).hexdigest()

    try:

        send_message(
            recipient=task["recipient"],
            text=FAILURE_NOTICE,
            idempotency_key=notice_key
        )

    except Exception as error:

        logger.warning(
            "Failure notification unsuccessful: %s",
            type(error).__name__
        )


# ============================================================
# Terminal failure database updates
# ============================================================

def mark_terminal_failure(
    conn,
    task: dict,
    error_name: str
) -> None:

    completed_at = utc_now()

    conn.execute(
        """
        UPDATE messages

        SET processing_status = 'failed',
            processing_started_at = NULL,
            next_retry_at = NULL,
            processed_at = ?,
            last_error = ?

        WHERE id = ?
        """,
        (
            completed_at,
            error_name,
            task["id"]
        )
    )

    conn.execute(
        """
        UPDATE messages

        SET processing_status = 'failed',
            processed_at = ?,
            last_error = ?

        WHERE external_id = ?
            AND user_id = ?
            AND role = 'assistant'
            AND channel = 'linq'
            AND processing_status != 'completed'
        """,
        (
            completed_at,
            error_name,
            get_reply_external_id(task),
            task["user_id"]
        )
    )


# ============================================================
# Recover interrupted processing
# ============================================================

def recover_stale_messages(
    active_message_ids: set[int] | None = None
) -> int:

    active_ids = set(active_message_ids or ())

    cutoff = utc_after(-PROCESSING_TIMEOUT)

    conn = database.get_connection()

    terminal_tasks = []

    try:

        conn.execute("BEGIN IMMEDIATE")

        rows = conn.execute(
            """
            SELECT
                m.*,
                u.recipient

            FROM messages AS m

            JOIN linq_recipients AS u
                ON u.id = m.user_id

            WHERE m.role = 'user'
                AND m.channel = 'linq'

                AND (
                    (
                        m.processing_status = 'processing'

                        AND (
                            m.processing_started_at IS NULL
                            OR m.processing_started_at <= ?
                        )
                    )

                    OR

                    (
                        m.processing_status = 'pending'
                        AND m.retry_count >= ?
                    )
                )

            ORDER BY m.id ASC
            """,
            (
                cutoff,
                MAX_ATTEMPTS
            )
        ).fetchall()

        recovered = 0

        for row in rows:

            task = dict(row)

            message_id = task["id"]

            if message_id in active_ids:
                continue

            if task["retry_count"] >= MAX_ATTEMPTS:

                mark_terminal_failure(
                    conn,
                    task,
                    "recovery:RetryLimitExceeded"
                )

                terminal_tasks.append(task)

            else:

                conn.execute(
                    """
                    UPDATE messages

                    SET processing_status = 'pending',
                        processing_started_at = NULL,
                        next_retry_at = ?,
                        last_error = ?,
                        processed_at = NULL

                    WHERE id = ?
                    """,
                    (
                        utc_now(),
                        "recovery:ProcessingInterrupted",
                        message_id
                    )
                )

            recovered += 1

        conn.commit()

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()

    for task in terminal_tasks:

        logger.warning(
            "Message %s exhausted recovery attempts",
            task["id"]
        )

        send_failure_notice(task)

    return recovered


# ============================================================
# Atomic task claiming
# ============================================================

def claim_next_message() -> dict | None:

    conn = database.get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        row = conn.execute(
            """
            SELECT
                m.*,
                u.recipient

            FROM messages AS m

            JOIN linq_recipients AS u
                ON u.id = m.user_id

            WHERE m.role = 'user'
                AND m.channel = 'linq'
                AND m.processing_status = 'pending'
                AND m.retry_count < ?

                AND (
                    m.next_retry_at IS NULL
                    OR m.next_retry_at <= ?
                )

                AND NOT EXISTS (
                    SELECT 1

                    FROM messages AS earlier

                    WHERE earlier.user_id = m.user_id
                        AND earlier.role = 'user'
                        AND earlier.channel = 'linq'
                        AND earlier.id < m.id

                        AND earlier.processing_status IN (
                            'pending',
                            'processing'
                        )
                )

                AND NOT EXISTS (
                    SELECT 1

                    FROM messages AS active

                    WHERE active.user_id = m.user_id
                        AND active.channel = 'linq'
                        AND active.processing_status = 'processing'

                        AND (
                            active.role = 'user'
                            OR (
                                active.role = 'assistant'
                                AND (
                                    active.external_id LIKE 'linq:proactive:%'
                                    OR active.external_id LIKE 'linq:video:%'
                                )
                            )
                        )
                )

            ORDER BY m.id ASC

            LIMIT 1
            """,
            (
                MAX_ATTEMPTS,
                utc_now()
            )
        ).fetchone()

        if row is None:

            conn.commit()

            return None

        task = dict(row)

        started_at = utc_now()

        cursor = conn.execute(
            """
            UPDATE messages

            SET processing_status = 'processing',
                processing_started_at = ?,
                retry_count = retry_count + 1,
                next_retry_at = NULL

            WHERE id = ?
                AND processing_status = 'pending'
                AND retry_count < ?
            """,
            (
                started_at,
                task["id"],
                MAX_ATTEMPTS
            )
        )

        if cursor.rowcount != 1:

            conn.rollback()

            return None

        task["retry_count"] += 1

        task["processing_status"] = "processing"

        task["processing_started_at"] = started_at

        task["next_retry_at"] = None

        conn.commit()

        return task

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


# ============================================================
# Verify task ownership
# ============================================================

def verify_task_claim(conn, task: dict) -> None:

    row = conn.execute(
        """
        SELECT id

        FROM messages

        WHERE id = ?
            AND user_id = ?
            AND role = 'user'
            AND channel = 'linq'
            AND processing_status = 'processing'
            AND retry_count = ?
            AND processing_started_at = ?
        """,
        (
            task["id"],
            task["user_id"],
            task["retry_count"],
            task["processing_started_at"]
        )
    ).fetchone()

    if row is None:

        raise RuntimeError(
            "Message processing claim expired"
        )


# ============================================================
# Conversation history for the current task
# ============================================================

def get_task_history(task: dict) -> list[dict]:

    conn = database.get_connection()

    try:

        rows = conn.execute(
            """
            SELECT m.*

            FROM messages AS m

            LEFT JOIN messages AS original

                ON m.role = 'assistant'

                AND m.external_id =
                    'linq:reply:' ||
                    SUBSTR(original.external_id, 6)

                AND original.user_id = m.user_id
                AND original.role = 'user'
                AND original.channel = 'linq'
                AND original.external_id LIKE 'linq:%'

            WHERE m.user_id = ?

                AND (
                    (
                        m.role = 'user'
                        AND m.id <= ?
                    )

                    OR

                    (
                        m.role = 'assistant'
                        AND m.processing_status = 'completed'

                        AND (
                            (
                                original.id IS NOT NULL
                                AND original.id < ?
                            )

                            OR

                            (
                                original.id IS NULL
                                AND m.id < ?
                            )
                        )
                    )
                )

            ORDER BY

                COALESCE(original.id, m.id) DESC,

                CASE
                    WHEN m.role = 'assistant' THEN 1
                    ELSE 0
                END DESC,

                m.id DESC

            LIMIT 50
            """,
            (
                task["user_id"],
                task["id"],
                task["id"],
                task["id"]
            )
        ).fetchall()

        return [
            dict(row)
            for row in reversed(rows)
        ]

    finally:

        conn.close()


# ============================================================
# Persistent reply storage
# ============================================================

def get_saved_reply(task: dict) -> dict | None:

    conn = database.get_connection()

    try:

        row = conn.execute(
            """
            SELECT *

            FROM messages

            WHERE external_id = ?
                AND user_id = ?
                AND role = 'assistant'
                AND channel = 'linq'
            """,
            (
                get_reply_external_id(task),
                task["user_id"]
            )
        ).fetchone()

        return dict(row) if row is not None else None

    finally:

        conn.close()


def save_generated_reply(
    task: dict,
    reply: str
) -> dict:

    external_id = get_reply_external_id(task)

    payload = services.validate_payload(
        "messages",
        {
            "channel": "linq",
            "role": "assistant",
            "content": reply,
            "external_id": external_id
        }
    )

    conn = database.get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        verify_task_claim(conn, task)

        conn.execute(
            """
            INSERT INTO messages (
                user_id,
                channel,
                role,
                content,
                external_id,
                processing_status
            )

            VALUES (?, ?, ?, ?, ?, 'pending')

            ON CONFLICT(external_id) DO NOTHING
            """,
            (
                task["user_id"],
                payload["channel"],
                payload["role"],
                payload["content"],
                payload["external_id"]
            )
        )

        row = conn.execute(
            """
            SELECT *

            FROM messages

            WHERE external_id = ?
                AND user_id = ?
                AND role = 'assistant'
                AND channel = 'linq'
            """,
            (
                external_id,
                task["user_id"]
            )
        ).fetchone()

        if row is None:

            raise RuntimeError(
                "Reply identity conflict"
            )

        result = dict(row)

        conn.commit()

        return result

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


# ============================================================
# Successful processing
# ============================================================

def mark_message_completed(
    task: dict,
    reply_id: int
) -> None:

    conn = database.get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        verify_task_claim(conn, task)

        completed_at = utc_now()

        cursor = conn.execute(
            """
            UPDATE messages

            SET processing_status = 'completed',
                processed_at = ?,
                last_error = NULL

            WHERE id = ?
                AND user_id = ?
                AND role = 'assistant'
                AND channel = 'linq'
                AND external_id = ?
            """,
            (
                completed_at,
                reply_id,
                task["user_id"],
                get_reply_external_id(task)
            )
        )

        if cursor.rowcount != 1:

            raise RuntimeError("Reply not found")

        conn.execute(
            """
            UPDATE messages

            SET processing_status = 'completed',
                processed_at = ?,
                processing_started_at = NULL,
                next_retry_at = NULL,
                last_error = NULL

            WHERE id = ?
            """,
            (
                completed_at,
                task["id"]
            )
        )

        conn.commit()

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


# ============================================================
# Retry and terminal failure
# ============================================================

def record_processing_failure(
    task: dict,
    stage: str,
    error: Exception
) -> str:

    error_name = (
        f"{stage}:{type(error).__name__}"
    )

    attempts = task["retry_count"]

    terminal = attempts >= MAX_ATTEMPTS

    conn = database.get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        verify_task_claim(conn, task)

        if terminal:

            status = "failed"

            mark_terminal_failure(
                conn,
                task,
                error_name
            )

        else:

            status = "pending"

            delay = RETRY_DELAYS[
                min(
                    max(attempts - 1, 0),
                    len(RETRY_DELAYS) - 1
                )
            ]

            next_retry_at = utc_after(delay)

            conn.execute(
                """
                UPDATE messages

                SET processing_status = 'pending',
                    processing_started_at = NULL,
                    next_retry_at = ?,
                    last_error = ?,
                    processed_at = NULL

                WHERE id = ?
                """,
                (
                    next_retry_at,
                    error_name,
                    task["id"]
                )
            )

        conn.commit()

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()

    logger.warning(
        "Message %s: stage=%s attempt=%s status=%s",
        task["id"],
        stage,
        attempts,
        status
    )

    return status


# ============================================================
# Process one claimed message
# ============================================================

def process_claimed_message(task: dict) -> dict:

    stage = "prepare"

    try:

        if not task.get("recipient"):

            raise RuntimeError("Missing recipient")

        conn = database.get_connection()

        try:

            verify_task_claim(conn, task)

        finally:

            conn.close()

        stage = "load_reply"

        saved_reply = get_saved_reply(task)

        if saved_reply is None:

            stage = "history"

            history = get_task_history(task)

            stage = "ai"

            reply = generate_reply(history)

            stage = "save_reply"

            saved_reply = save_generated_reply(
                task,
                reply
            )

        stage = "send"

        idempotency_key = hashlib.sha256(
            saved_reply["external_id"].encode("utf-8")
        ).hexdigest()

        conn = database.get_connection()

        try:

            verify_task_claim(conn, task)

        finally:

            conn.close()

        send_message(
            recipient=task["recipient"],
            text=saved_reply["content"],
            idempotency_key=idempotency_key
        )

        stage = "complete"

        mark_message_completed(
            task,
            saved_reply["id"]
        )

        return {
            "status": "replied",
            "user_id": task["user_id"],
            "message_id": task["id"]
        }

    except Exception as error:

        status = record_processing_failure(
            task,
            stage,
            error
        )

        if status == "failed":

            send_failure_notice(task)

        return {
            "status": status,
            "user_id": task["user_id"],
            "message_id": task["id"]
        }