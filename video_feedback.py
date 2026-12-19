import hashlib
import time

from video_failures import FAILURE_MESSAGES
import logging

import database

from linq_client import send_message

from video_intelligence import generate_video_feedback

from video_operations import (
    transaction,
    utc_now,
    format_time,
)


logger = logging.getLogger(__name__)


def initialise_feedback_schema(conn):

    conn.execute("""
        CREATE TABLE IF NOT EXISTS video_feedback (
            attachment_id INTEGER PRIMARY KEY
                REFERENCES video_attachments(id)
                ON DELETE CASCADE,

            message_id INTEGER UNIQUE
                REFERENCES messages(id)
                ON DELETE SET NULL,

            status TEXT NOT NULL
                CHECK (
                    status IN (
                        'processing',
                        'sent',
                        'uncertain',
                        'cancelled'
                    )
                ),

            updated_at TEXT NOT NULL
        )
    """)


def build_feedback(result, exercise_name):

    exercise = {
        "squat": "squat",
        "pushup": "push-up",
    }.get(exercise_name, "movement")

    if result.get("status") != "done":

        summary = result.get("summary")

        safe_messages = set(
            FAILURE_MESSAGES.values()
        )

        safe_messages.update({
            "The video took too long to analyse. "
            "Please send a shorter clip.",

            "I couldn't process this video. "
            "Please try a shorter, clearer clip.",

            "I couldn't analyse this video reliably. "
            "Please send a supported video with your "
            "whole body visible from the side.",
        })

        if isinstance(summary, str) and summary in safe_messages:

            return summary

        return (
            f"I couldn't reliably analyse your {exercise} "
            "video. Please try a shorter side-view clip "
            "with your whole body visible."
        )

    count = result.get("rep_count")

    score = result.get("overall_score")

    confidence = result.get("confidence")

    sections = [
        f"I've finished analysing your {exercise} video."
    ]

    if count is not None:

        sections.append(
            f"Detected repetitions: {count}."
        )

    reps = result.get("reps", [])

    scored_reps = [
        rep for rep in reps
        if rep.get("score") is not None
    ]

    if reps:

        sections.append(
            f"Usable technique scores: "
            f"{len(scored_reps)} of {len(reps)} detected reps."
        )

    if score is not None and scored_reps:

        sections.append(
            f"Estimated technique score: {score:g}/100 "
            f"for the scored repetitions only."
        )

    partial = result.get("partial_reps")

    if partial:

        sections.append(
            f"Partial repetitions detected: {partial}."
        )

    if confidence is not None and confidence < 0.75:

        sections.append(
            "The camera view or tracking quality limits "
            "the reliability of these results."
        )

    issues = {}

    for rep in scored_reps:

        for issue in set(rep.get("issues", [])):

            issues[issue] = issues.get(issue, 0) + 1

    ranked = sorted(
        issues.items(),
        key=lambda item: (-item[1], item[0]),
    )

    if ranked:

        sections.append(
            "Observations from scored repetitions: "
            + "; ".join(
                f"{issue} ({frequency} reps)"
                for issue, frequency in ranked[:3]
            )
            + "."
        )

    sections.append(
        "These are approximate video-based observations, "
        "not a medical assessment. "
        "I haven't changed your workout log."
    )

    return "\n\n".join(sections)[:2500]


def claim_feedback():

    with transaction() as conn:

        initialise_feedback_schema(conn)

        row = conn.execute("""
            SELECT
                v.*,
                u.recipient

            FROM video_attachments AS v

            JOIN linq_recipients AS u
                ON u.id = v.user_id

            JOIN messages AS original
                ON original.id = v.message_id
                AND original.user_id = v.user_id

            LEFT JOIN video_feedback AS feedback
                ON feedback.attachment_id = v.id

            WHERE v.status IN (
                'completed', 'failed', 'expired'
            )
                AND v.result_json IS NOT NULL
                AND feedback.attachment_id IS NULL
                AND original.processing_status = 'completed'
                AND u.recipient IS NOT NULL

                AND NOT EXISTS (
                    SELECT 1
                    FROM messages AS active
                    WHERE active.user_id = v.user_id
                        AND active.processing_status IN (
                            'pending', 'processing'
                        )
                        AND active.channel = 'linq'
                )

            AND NOT EXISTS (
                    SELECT 1
                    FROM messages AS outgoing
                    WHERE outgoing.user_id = v.user_id
                        AND outgoing.channel = 'linq'
                        AND outgoing.role = 'assistant'
                        AND outgoing.processing_status = 'processing'
                        AND (
                            outgoing.external_id LIKE 'linq:proactive:%'
                            OR outgoing.external_id LIKE 'linq:video:%'
                        )
                )
            ORDER BY v.id

            LIMIT 1
        """).fetchone()

        if row is None:

            return None

        import json

        result = json.loads(row["result_json"])

        content = build_feedback(
            result,
            row["exercise_name"],
        )

        external_id = f"linq:video:{row['id']}"

        cursor = conn.execute("""
            INSERT INTO messages (
                user_id,
                channel,
                role,
                content,
                external_id,
                processing_status
            )
            VALUES (?, 'linq', 'assistant', ?, ?, 'processing')
        """, (
            row["user_id"],
            content,
            external_id,
        ))

        message_id = cursor.lastrowid

        now = format_time(utc_now())

        conn.execute("""
            INSERT INTO video_feedback (
                attachment_id,
                message_id,
                status,
                updated_at
            )
            VALUES (?, ?, 'processing', ?)
        """, (
            row["id"],
            message_id,
            now,
        ))

        return {
            "attachment_id": row["id"],
            "user_id": row["user_id"],
            "message_id": message_id,
            "recipient": row["recipient"],
            "content": content,
            "external_id": external_id,
        }


def finalise_feedback(task, status):

    now = format_time(utc_now())

    with transaction() as conn:

        initialise_feedback_schema(conn)

        cursor = conn.execute("""
            UPDATE video_feedback

            SET status = ?,
                updated_at = ?

            WHERE attachment_id = ?
                AND message_id = ?
                AND status = 'processing'
        """, (
            status,
            now,
            task["attachment_id"],
            task["message_id"],
        ))

        if cursor.rowcount != 1:

            return

        conn.execute("""
            UPDATE messages

            SET processing_status = ?,
                processed_at = ?,
                last_error = ?

            WHERE id = ?
                AND user_id = ?
                AND role = 'assistant'
                AND external_id = ?
        """, (
            "completed" if status == "sent" else "failed",
            now,
            None if status == "sent" else f"video:{status}",
            task["message_id"],
            task["user_id"],
            task["external_id"],
        ))


def prepare_personalised_feedback(task):

    try:

        content = generate_video_feedback(task)

    except Exception as error:

        logger.warning(
            "AI video feedback unavailable: %s",
            type(error).__name__,
        )

        content = task["content"]

    with transaction() as conn:

        cursor = conn.execute("""
            UPDATE messages

            SET content = ?

            WHERE id = ?
                AND user_id = ?
                AND role = 'assistant'
                AND processing_status = 'processing'
                AND external_id = ?

                AND EXISTS (
                    SELECT 1
                    FROM video_feedback AS f
                    JOIN video_attachments AS v
                        ON v.id = f.attachment_id
                    JOIN linq_recipients AS u
                        ON u.id = v.user_id

                    WHERE f.message_id = messages.id
                        AND f.attachment_id = ?
                        AND f.status = 'processing'
                        AND v.user_id = messages.user_id
                        AND v.status IN (
                            'completed', 'failed', 'expired'
                        )
                        AND u.recipient = ?
                )
        """, (
            content,
            task["message_id"],
            task["user_id"],
            task["external_id"],
            task["attachment_id"],
            task["recipient"],
        ))

        if cursor.rowcount != 1:

            return None

    return {
        **task,
        "content": content,
    }


def deliver_feedback(task):

    conn = database.get_connection()

    try:

        row = conn.execute("""
            SELECT
                u.recipient,
                v.status,
                f.status AS feedback_status

            FROM video_attachments AS v

            JOIN linq_recipients AS u
                ON u.id = v.user_id

            JOIN video_feedback AS f
                ON f.attachment_id = v.id

            WHERE v.id = ?
                AND v.user_id = ?
                AND f.message_id = ?
        """, (
            task["attachment_id"],
            task["user_id"],
            task["message_id"],
        )).fetchone()

    finally:

        conn.close()

    if (
        row is None
        or row["recipient"] != task["recipient"]
        or row["status"] not in (
            "completed", "failed", "expired"
        )
        or row["feedback_status"] != "processing"
    ):

        finalise_feedback(task, "cancelled")

        return

    try:

        send_message(
            recipient=task["recipient"],
            text=task["content"],
            idempotency_key=hashlib.sha256(
                task["external_id"].encode("utf-8")
            ).hexdigest(),
        )

    except Exception as error:

        logger.warning(
            "Video feedback delivery uncertain: %s",
            type(error).__name__,
        )

        finalise_feedback(task, "uncertain")

        return

    finalise_feedback(task, "sent")


def deliver_next_feedback():

    task = claim_feedback()

    if task is None:

        return False

    preparation_started = time.monotonic()

    prepared = prepare_personalised_feedback(task)

    logger.info(
        "Video %s feedback_preparation_seconds=%.3f",
        task["attachment_id"],
        time.monotonic() - preparation_started,
    )

    if prepared is None:

        finalise_feedback(task, "cancelled")

        return True

    delivery_started = time.monotonic()

    deliver_feedback(prepared)

    logger.info(
        "Video %s feedback_delivery_seconds=%.3f",
        task["attachment_id"],
        time.monotonic() - delivery_started,
    )

    return True


def recover_feedback():

    from datetime import timedelta

    cutoff = format_time(
        utc_now() - timedelta(minutes=10)
    )

    now = format_time(utc_now())

    with transaction() as conn:

        initialise_feedback_schema(conn)

        conn.execute("""
            UPDATE messages

            SET processing_status = 'failed',
                processed_at = ?,
                last_error = 'video:InterruptedDeliveryUncertain'

            WHERE id IN (
                SELECT message_id
                FROM video_feedback
                WHERE status = 'processing'
                    AND updated_at <= ?
            )
        """, (now, cutoff))

        conn.execute("""
            UPDATE video_feedback

            SET status = 'uncertain',
                updated_at = ?

            WHERE status = 'processing'
                AND updated_at <= ?
        """, (now, cutoff))