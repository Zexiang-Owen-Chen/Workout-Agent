import hashlib

from datetime import timedelta
from uuid import uuid4

import database

from linq_client import send_message

from proactive_agent import ProactiveDecision

from proactive_policy import (
    normalise_now,
    format_utc,
    evaluate_contact_permission,
)


EVALUATION_INTERVAL_HOURS = 6

MESSAGE_EXPIRY_MINUTES = 30

BLOCKED_RECHECK_MINUTES = 30


def claim_evaluation(user_id, now=None):

    now = normalise_now(now)

    conn = database.get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        permission = evaluate_contact_permission(
            conn,
            user_id,
            now,
        )

        if not permission["allowed"]:

            next_check = format_utc(
                now + timedelta(
                    minutes=BLOCKED_RECHECK_MINUTES
                )
            )

            conn.execute(
                '''
                INSERT INTO proactive_schedule (
                    user_id,
                    evaluation_token,
                    next_evaluation_at
                )
                VALUES (?, NULL, ?)

                ON CONFLICT(user_id)
                DO UPDATE SET
                    next_evaluation_at = MAX(
                        proactive_schedule.next_evaluation_at,
                        excluded.next_evaluation_at
                    )
                ''',
                (user_id, next_check),
            )

            conn.commit()

            return None

        row = conn.execute(
            """
            SELECT *
            FROM proactive_schedule
            WHERE user_id = ?
            """,
            (user_id,),
        ).fetchone()

        timestamp = format_utc(now)

        if (
            row is not None
            and row["next_evaluation_at"] > timestamp
        ):

            conn.commit()

            return None

        token = uuid4().hex

        next_evaluation = format_utc(
            now + timedelta(
                hours=EVALUATION_INTERVAL_HOURS
            )
        )

        conn.execute(
            """
            INSERT INTO proactive_schedule (
                user_id,
                evaluation_token,
                next_evaluation_at
            )

            VALUES (?, ?, ?)

            ON CONFLICT(user_id)
            DO UPDATE SET
                evaluation_token =
                    excluded.evaluation_token,

                next_evaluation_at =
                    excluded.next_evaluation_at
            """,
            (
                user_id,
                token,
                next_evaluation,
            ),
        )

        conn.commit()

        return {
            "user_id": user_id,
            "token": token,

            "source_message_id": permission[
                "history"
            ]["latest_user_message_id"],
        }

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


def queue_contact(claim, evaluation, now=None):

    now = normalise_now(now)

    decision = ProactiveDecision.model_validate(
        evaluation["decision"]
    )

    if not decision.should_contact:
        return None

    user_id = claim["user_id"]

    conn = database.get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        schedule = conn.execute(
            """
            SELECT *
            FROM proactive_schedule
            WHERE user_id = ?
                AND evaluation_token = ?
            """,
            (
                user_id,
                claim["token"],
            ),
        ).fetchone()

        if (
            schedule is None
            or schedule["next_evaluation_at"]
                <= format_utc(now)
        ):

            conn.commit()

            return None

        permission = evaluate_contact_permission(
            conn,
            user_id,
            now,
            decision.category,
        )

        if (
            not permission["allowed"]
            or permission["history"][
                "latest_user_message_id"
            ] != claim["source_message_id"]
        ):

            conn.commit()

            return None

        user = conn.execute(
            """
            SELECT recipient
            FROM linq_recipients
            WHERE id = ?
            """,
            (user_id,),
        ).fetchone()

        if user is None or not user["recipient"]:

            conn.commit()

            return None

        external_id = (
            "linq:proactive:"
            + claim["token"]
        )

        cursor = conn.execute(
            """
            INSERT INTO messages (
                user_id,
                channel,
                role,
                content,
                external_id,
                created_at,
                processing_status
            )

            VALUES (
                ?,
                'linq',
                'assistant',
                ?,
                ?,
                ?,
                'pending'
            )
            """,
            (
                user_id,
                decision.message,
                external_id,
                format_utc(now),
            ),
        )

        message_id = cursor.lastrowid

        conn.execute(
            """
            INSERT INTO proactive_deliveries (
                message_id,
                user_id,
                category,
                source_message_id,
                recipient,
                expires_at
            )

            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                message_id,
                user_id,
                decision.category,
                claim["source_message_id"],
                user["recipient"],
                format_utc(
                    now + timedelta(
                        minutes=MESSAGE_EXPIRY_MINUTES
                    )
                ),
            ),
        )

        conn.execute(
            """
            UPDATE proactive_schedule
            SET evaluation_token = NULL
            WHERE user_id = ?
            """,
            (user_id,),
        )

        conn.commit()

        return message_id

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


def cancel_contact(conn, message_id, reason, now):

    conn.execute(
        """
        UPDATE messages

        SET
            processing_status = 'failed',
            processed_at = ?,
            processing_started_at = NULL,
            last_error = ?

        WHERE id = ?
            AND processing_status = 'pending'
        """,
        (
            format_utc(now),
            reason,
            message_id,
        ),
    )


def claim_next_contact(now=None):

    now = normalise_now(now)

    conn = database.get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        rows = conn.execute(
            """
            SELECT
                m.id,
                m.content,
                m.external_id,
                d.user_id,
                d.category,
                d.source_message_id,
                d.recipient,
                d.expires_at,
                u.recipient AS current_recipient

            FROM proactive_deliveries AS d

            JOIN messages AS m
                ON m.id = d.message_id
                AND m.user_id = d.user_id

            JOIN linq_recipients AS u
                ON u.id = d.user_id

            WHERE m.processing_status = 'pending'
                AND m.role = 'assistant'
                AND m.channel = 'linq'

            ORDER BY m.id ASC

            LIMIT 100
            """
        ).fetchall()

        for row in rows:

            task = dict(row)

            message_id = task["id"]

            if task["expires_at"] <= format_utc(now):

                cancel_contact(
                    conn,
                    message_id,
                    "proactive:Expired",
                    now,
                )

                continue

            if task["recipient"] != task["current_recipient"]:

                cancel_contact(
                    conn,
                    message_id,
                    "proactive:RecipientChanged",
                    now,
                )

                continue

            permission = evaluate_contact_permission(
                conn,
                task["user_id"],
                now,
                task["category"],
            )

            reasons = set(
                permission["blocking_reasons"]
            )

            reasons.discard(
                "proactive_contact_already_pending"
            )

            if (
                permission["history"][
                    "latest_user_message_id"
                ] != task["source_message_id"]
            ):

                reasons.add(
                    "conversation_changed"
                )

            if reasons:

                cancel_contact(
                    conn,
                    message_id,
                    "proactive:" + ",".join(
                        sorted(reasons)
                    ),
                    now,
                )

                continue

            cursor = conn.execute(
                """
                UPDATE messages

                SET
                    processing_status = 'processing',
                    processing_started_at = ?,
                    retry_count = retry_count + 1

                WHERE id = ?
                    AND processing_status = 'pending'
                """,
                (
                    format_utc(now),
                    message_id,
                ),
            )

            if cursor.rowcount != 1:
                continue

            # Reserve the contact interval before
            # attempting the external API request.

            conn.execute(
                """
                UPDATE user_agent_preferences

                SET last_proactive_at = ?

                WHERE user_id = ?
                """,
                (
                    format_utc(now),
                    task["user_id"],
                ),
            )

            conn.commit()

            return task

        conn.commit()

        return None

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


def finalise_contact(
    task,
    successful,
    error_name=None,
    now=None,
):

    now = normalise_now(now)

    conn = database.get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        cursor = conn.execute(
            """
            UPDATE messages

            SET
                processing_status = ?,
                processed_at = ?,
                processing_started_at = NULL,
                last_error = ?

            WHERE id = ?
                AND user_id = ?
                AND external_id = ?
                AND processing_status = 'processing'
            """,
            (
                "completed" if successful else "failed",
                format_utc(now),
                error_name,
                task["id"],
                task["user_id"],
                task["external_id"],
            ),
        )

        if cursor.rowcount != 1:

            raise RuntimeError(
                "Proactive delivery claim expired"
            )

        conn.commit()

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


def verify_before_send(task, now=None):

    now = normalise_now(now)

    conn = database.get_connection()

    try:

        conn.execute("BEGIN")

        row = conn.execute(
            """
            SELECT
                m.processing_status,
                d.expires_at,
                u.recipient

            FROM messages AS m

            JOIN proactive_deliveries AS d
                ON d.message_id = m.id
                AND d.user_id = m.user_id

            JOIN linq_recipients AS u
                ON u.id = m.user_id

            WHERE m.id = ?
                AND m.user_id = ?
                AND m.external_id = ?
            """,
            (
                task["id"],
                task["user_id"],
                task["external_id"],
            ),
        ).fetchone()

        if (
            row is None
            or row["processing_status"] != "processing"
            or row["recipient"] != task["recipient"]
            or row["expires_at"] <= format_utc(now)
        ):

            return False

        permission = evaluate_contact_permission(
            conn,
            task["user_id"],
            now,
            task["category"],
        )

        reasons = set(
            permission["blocking_reasons"]
        )

        # These two restrictions are expected because
        # this task already reserved its own contact.

        reasons.discard(
            "proactive_contact_already_pending"
        )

        reasons.discard(
            "minimum_contact_interval"
        )

        return (
            not reasons
            and permission["history"][
                "latest_user_message_id"
            ] == task["source_message_id"]
        )

    finally:

        conn.close()


def deliver_contact(task):

    if not verify_before_send(task):

        finalise_contact(
            task,
            False,
            "proactive:PermissionChanged",
        )

        return "cancelled"

    idempotency_key = hashlib.sha256(
        task["external_id"].encode("utf-8")
    ).hexdigest()

    try:

        send_message(
            recipient=task["recipient"],
            text=task["content"],
            idempotency_key=idempotency_key,
        )

    except Exception as error:

        finalise_contact(
            task,
            False,
            "proactive:DeliveryUncertain:"
            + type(error).__name__,
        )

        return "delivery_uncertain"

    finalise_contact(
        task,
        True,
    )

    return "accepted"


def recover_interrupted_contacts(now=None):

    now = normalise_now(now)

    cutoff = format_utc(
        now - timedelta(minutes=10)
    )

    conn = database.get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        cursor = conn.execute(
            """
            UPDATE messages

            SET
                processing_status = 'failed',
                processed_at = ?,
                processing_started_at = NULL,
                last_error =
                    'proactive:InterruptedDeliveryUncertain'

            WHERE id IN (
                SELECT message_id
                FROM proactive_deliveries
            )

            AND processing_status = 'processing'

            AND (
                processing_started_at IS NULL
                OR processing_started_at <= ?
            )
            """,
            (
                format_utc(now),
                cutoff,
            ),
        )

        count = cursor.rowcount

        conn.commit()

        return count

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


def get_candidate_users(limit=20, now=None):

    now = normalise_now(now)

    conn = database.get_connection()

    try:

        rows = conn.execute(
            """
            SELECT p.user_id

            FROM user_agent_preferences AS p

            JOIN linq_recipients AS u
                ON u.id = p.user_id

            LEFT JOIN proactive_schedule AS s
                ON s.user_id = p.user_id

            WHERE p.proactive_enabled = 1
                AND u.recipient IS NOT NULL

                AND (
                    s.next_evaluation_at IS NULL
                    OR s.next_evaluation_at <= ?
                )

            ORDER BY
                COALESCE(
                    s.next_evaluation_at,
                    ''
                ),
                p.user_id

            LIMIT ?
            """,
            (
                format_utc(now),
                limit,
            ),
        ).fetchall()

        return [
            row["user_id"]
            for row in rows
        ]

    finally:

        conn.close()