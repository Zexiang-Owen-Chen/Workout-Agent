from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import database

from preference_operations import read_preferences


MIN_CONTACT_INTERVAL_HOURS = 24

MAX_CONTACTS_PER_WEEK = 3

MAX_UNANSWERED_CONTACTS = 2

QUIET_HOURS_START = 22

QUIET_HOURS_END = 8

PREFERRED_TIME_TOLERANCE_MINUTES = 60

PROACTIVE_PREFIX = "linq:proactive:"


def normalise_now(now=None):

    if now is None:

        return datetime.now(timezone.utc)

    if not isinstance(now, datetime):

        raise ValueError(
            "Expected a datetime"
        )

    if now.tzinfo is None:

        raise ValueError(
            "Datetime must include timezone"
        )

    return now.astimezone(timezone.utc)


def format_utc(value):

    return value.astimezone(
        timezone.utc
    ).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def parse_utc(value):

    if value is None:
        return None

    result = datetime.fromisoformat(
        value.replace("Z", "+00:00")
    )

    if result.tzinfo is None:

        raise ValueError(
            "Stored timestamp has no timezone"
        )

    return result.astimezone(timezone.utc)


def get_local_time(now, timezone_name):

    return now.astimezone(
        ZoneInfo(timezone_name)
    )


def is_quiet_time(local_time):

    return (
        local_time.hour >= QUIET_HOURS_START
        or local_time.hour < QUIET_HOURS_END
    )


def matches_preferred_time(
    local_time,
    preferred_contact_time,
):

    if preferred_contact_time is None:
        return True

    hour, minute = map(
        int,
        preferred_contact_time.split(":"),
    )

    if not (
        0 <= hour <= 23
        and 0 <= minute <= 59
    ):

        return False

    preferred_minutes = hour * 60 + minute

    current_minutes = (
        local_time.hour * 60
        + local_time.minute
    )

    return (
        abs(
            current_minutes - preferred_minutes
        )
        <= PREFERRED_TIME_TOLERANCE_MINUTES
    )


def get_contact_history(conn, user_id, now):

    cutoff = format_utc(
        now - timedelta(days=7)
    )

    weekly_count = conn.execute(
        """
        SELECT COUNT(*) AS total

        FROM messages

        WHERE user_id = ?
            AND role = 'assistant'
            AND channel = 'linq'
            AND external_id LIKE 'linq:proactive:%'
            AND (
                processing_status = 'completed'
                OR (
                    processing_status = 'failed'
                    AND (
                        last_error LIKE
                            'proactive:DeliveryUncertain:%'
                        OR last_error =
                            'proactive:InterruptedDeliveryUncertain'
                    )
                )
            )
            AND COALESCE(
                processed_at,
                created_at
            ) > ?
        """,
        (user_id, cutoff),
    ).fetchone()["total"]

    latest_contact = conn.execute(
        """
        SELECT
            id,
            COALESCE(
                processed_at,
                created_at
            ) AS contact_at

        FROM messages

        WHERE user_id = ?
            AND role = 'assistant'
            AND channel = 'linq'
            AND external_id LIKE 'linq:proactive:%'
            AND (
                processing_status = 'completed'
                OR (
                    processing_status = 'failed'
                    AND (
                        last_error LIKE
                            'proactive:DeliveryUncertain:%'
                        OR last_error =
                            'proactive:InterruptedDeliveryUncertain'
                    )
                )
            )

        ORDER BY contact_at DESC, id DESC

        LIMIT 1
        """,
        (user_id,),
    ).fetchone()

    latest_user_message = conn.execute(
        """
        SELECT id, created_at

        FROM messages

        WHERE user_id = ?
            AND role = 'user'
            AND channel = 'linq'

        ORDER BY id DESC

        LIMIT 1
        """,
        (user_id,),
    ).fetchone()

    latest_user_id = (
        latest_user_message["id"]
        if latest_user_message is not None
        else 0
    )

    unanswered_count = conn.execute(
        """
        SELECT COUNT(*) AS total

        FROM messages

        WHERE user_id = ?
            AND role = 'assistant'
            AND channel = 'linq'
            AND external_id LIKE 'linq:proactive:%'
            AND (
                processing_status = 'completed'
                OR (
                    processing_status = 'failed'
                    AND (
                        last_error LIKE
                            'proactive:DeliveryUncertain:%'
                        OR last_error =
                            'proactive:InterruptedDeliveryUncertain'
                    )
                )
            )
            AND id > ?
        """,
        (
            user_id,
            latest_user_id,
        ),
    ).fetchone()["total"]

    pending_contact = conn.execute(
        """
        SELECT id

        FROM messages

        WHERE user_id = ?
            AND role = 'assistant'
            AND channel = 'linq'
            AND external_id LIKE 'linq:proactive:%'
            AND processing_status IN (
                'pending',
                'processing'
            )

        LIMIT 1
        """,
        (user_id,),
    ).fetchone()

    pending_user_message = conn.execute(
        """
        SELECT id

        FROM messages

        WHERE user_id = ?
            AND role = 'user'
            AND channel = 'linq'
            AND processing_status IN (
                'pending',
                'processing'
            )

        LIMIT 1
        """,
        (user_id,),
    ).fetchone()

    return {
        "weekly_contact_count": weekly_count,

        "unanswered_contact_count": unanswered_count,

        "latest_contact_at": (
            latest_contact["contact_at"]
            if latest_contact is not None
            else None
        ),

        "latest_user_message_id": latest_user_id,

        "latest_user_message_at": (
            latest_user_message["created_at"]
            if latest_user_message is not None
            else None
        ),

        "pending_proactive_contact": (
            pending_contact is not None
        ),

        "pending_user_message": (
            pending_user_message is not None
        ),
    }


def evaluate_contact_permission(
    conn,
    user_id,
    now=None,
    category="general",
):

    if category not in {
        "general",
        "training",
        "recovery",
        "nutrition",
        "goal_progress",
        "check_in",
    }:

        raise ValueError(
            "Unknown proactive category"
        )

    now = normalise_now(now)

    preferences = read_preferences(
        conn,
        user_id,
    )

    history = get_contact_history(
        conn,
        user_id,
        now,
    )

    local_time = get_local_time(
        now,
        preferences["timezone"],
    )

    reasons = []

    if not preferences["proactive_enabled"]:

        reasons.append(
            "proactive_disabled"
        )

    if (
        category == "nutrition"
        and not preferences[
            "nutrition_reminders_enabled"
        ]
    ):

        reasons.append(
            "nutrition_reminders_disabled"
        )

    if history["latest_user_message_id"] == 0:

        reasons.append(
            "no_existing_conversation"
        )

    if is_quiet_time(local_time):

        reasons.append(
            "quiet_hours"
        )

    if not matches_preferred_time(
        local_time,
        preferences["preferred_contact_time"],
    ):

        reasons.append(
            "outside_preferred_contact_time"
        )

    latest_times = [
        parse_utc(value)

        for value in (
            history["latest_contact_at"],
            preferences["last_proactive_at"],
        )

        if value is not None
    ]

    if latest_times:

        latest_contact = max(latest_times)

        if (
            now - latest_contact
            < timedelta(
                hours=MIN_CONTACT_INTERVAL_HOURS
            )
        ):

            reasons.append(
                "minimum_contact_interval"
            )

    if (
        history["weekly_contact_count"]
        >= MAX_CONTACTS_PER_WEEK
    ):

        reasons.append(
            "weekly_contact_limit"
        )

    if (
        history["unanswered_contact_count"]
        >= MAX_UNANSWERED_CONTACTS
    ):

        reasons.append(
            "unanswered_contact_limit"
        )

    if history["pending_proactive_contact"]:

        reasons.append(
            "proactive_contact_already_pending"
        )

    if history["pending_user_message"]:

        reasons.append(
            "user_conversation_in_progress"
        )

    active_video_feedback = conn.execute(
        """
        SELECT 1
        FROM messages
        WHERE user_id = ?
            AND role = 'assistant'
            AND channel = 'linq'
            AND external_id LIKE 'linq:video:%'
            AND processing_status = 'processing'
        LIMIT 1
        """,
        (user_id,),
    ).fetchone()

    if active_video_feedback is not None:

        reasons.append(
            "video_feedback_in_progress"
        )

    return {
        "allowed": not reasons,

        "blocking_reasons": reasons,

        "category": category,

        "checked_at": format_utc(now),

        "local_time": local_time.isoformat(),

        "history": history,

        "limits": {
            "minimum_interval_hours":
                MIN_CONTACT_INTERVAL_HOURS,

            "maximum_contacts_per_week":
                MAX_CONTACTS_PER_WEEK,

            "maximum_unanswered_contacts":
                MAX_UNANSWERED_CONTACTS,

            "quiet_hours_start":
                QUIET_HOURS_START,

            "quiet_hours_end":
                QUIET_HOURS_END,
        },
    }


def check_contact_permission(
    user_id,
    now=None,
    category="general",
):

    conn = database.get_connection()

    try:

        conn.execute("BEGIN")

        result = evaluate_contact_permission(
            conn,
            user_id,
            now,
            category,
        )

        conn.commit()

        return result

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()