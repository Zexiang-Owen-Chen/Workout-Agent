import json

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from uuid import uuid4

import database
import services

from video_database import initialise_video_schema

from video_runner import (
    SUPPORTED_EXERCISES,
    validate_result,
    failed_result,
)


from video_failures import failure_message


MAX_ATTACHMENTS_PER_MESSAGE = 3

MAX_OUTSTANDING_VIDEOS = 5

VIDEO_EXPIRY_HOURS = 0.5

PROCESSING_TIMEOUT_MINUTES = 10

MAX_VIDEO_ATTEMPTS = 2

SUPPORTED_CONTENT_TYPES = {
    "video/mp4",
    "video/quicktime",
    "video/x-m4v",
}

TERMINAL_STATUSES = {
    "completed",
    "failed",
    "expired",
    "cancelled",
}


def utc_now():

    return datetime.now(timezone.utc)


def format_time(value):

    return value.strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


@contextmanager
def transaction():

    conn = database.get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        initialise_video_schema(conn)

        yield conn

        conn.commit()

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


def verify_message(conn, user_id, message_id):

    row = conn.execute(
        """
        SELECT id
        FROM messages
        WHERE id = ?
            AND user_id = ?
            AND role = 'user'
        """,
        (message_id, user_id),
    ).fetchone()

    if row is None:

        raise services.NotFoundError(
            "Message not found"
        )


def get_attachment(conn, user_id, attachment_id):

    row = conn.execute(
        """
        SELECT *
        FROM video_attachments
        WHERE id = ?
            AND user_id = ?
        """,
        (attachment_id, user_id),
    ).fetchone()

    if row is None:

        raise services.NotFoundError(
            "Video attachment not found"
        )

    return dict(row)


def public_attachment(row):

    allowed_fields = {
        "id",
        "message_id",
        "attachment_index",
        "content_type",
        "status",
        "exercise_name",
        "analysis_id",
        "created_at",
        "updated_at",
        "expires_at",
    }

    result = {
        key: row[key]
        for key in allowed_fields
        if key in row
    }

    result["analysis"] = (
        json.loads(row["result_json"])
        if row.get("result_json")
        else None
    )

    return result


def validate_media_url(media_url):

    if (
        not isinstance(media_url, str)
        or not media_url
        or len(media_url) > 8192
        or any(
            ord(character) <= 32
            for character in media_url
        )
    ):

        raise services.InvalidDataError(
            "Invalid video URL"
        )

    try:

        parsed = urlsplit(media_url)

        valid = (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
            and not parsed.fragment
        )

    except ValueError:

        valid = False

    if not valid:

        raise services.InvalidDataError(
            "Invalid video URL"
        )


def register_video_in_transaction(
    conn,
    user_id,
    message_id,
    attachment_index,
    media_url,
    content_type,
):

    if (
        type(attachment_index) is not int
        or not 0 <= attachment_index
        < MAX_ATTACHMENTS_PER_MESSAGE
    ):

        raise services.InvalidDataError(
            "Invalid attachment index"
        )

    validate_media_url(media_url)

    if content_type not in SUPPORTED_CONTENT_TYPES:

        raise services.InvalidDataError(
            "Unsupported video format"
        )

    now = utc_now()

    expires_at = format_time(
        now + timedelta(hours=VIDEO_EXPIRY_HOURS)
    )


    verify_message(
        conn,
        user_id,
        message_id,
    )

    existing = conn.execute(
        """
        SELECT *
        FROM video_attachments
        WHERE message_id = ?
            AND attachment_index = ?
        """,
        (
            message_id,
            attachment_index,
        ),
    ).fetchone()

    if existing is not None:

        if existing["content_type"] != content_type:

            raise services.ConflictError(
                "Video attachment identity conflict"
            )

        return public_attachment(
            dict(existing)
        )

    count = conn.execute(
        """
        SELECT COUNT(*)
        FROM video_attachments
        WHERE user_id = ?
            AND status IN (
                'awaiting_intent',
                'pending',
                'processing'
            )
            AND expires_at > ?
        """,
        (
            user_id,
            format_time(now),
        ),
    ).fetchone()[0]

    if count >= MAX_OUTSTANDING_VIDEOS:

        raise services.ConflictError(
            "Too many outstanding videos"
        )

    cursor = conn.execute(
        """
        INSERT INTO video_attachments (
            user_id,
            message_id,
            attachment_index,
            media_url,
            content_type,
            expires_at
        )
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            message_id,
            attachment_index,
            media_url,
            content_type,
            expires_at,
        ),
    )

    return public_attachment(
        get_attachment(
            conn,
            user_id,
            cursor.lastrowid,
        )
    )



def register_video(
    user_id,
    message_id,
    attachment_index,
    media_url,
    content_type,
):

    with transaction() as conn:

        return register_video_in_transaction(
            conn,
            user_id,
            message_id,
            attachment_index,
            media_url,
            content_type,
        )


def request_analysis(
    user_id,
    attachment_id,
    exercise_name,
):

    if exercise_name not in SUPPORTED_EXERCISES:

        raise services.InvalidDataError(
            "Unsupported exercise"
        )

    now = format_time(utc_now())

    with transaction() as conn:

        row = get_attachment(
            conn,
            user_id,
            attachment_id,
        )

        if row["status"] in (
            "pending",
            "processing",
            "completed",
        ):

            if row["exercise_name"] != exercise_name:

                raise services.ConflictError(
                    "Video already assigned to another exercise"
                )

            return public_attachment(row)

        if row["status"] != "awaiting_intent":

            raise services.ConflictError(
                "Video is no longer available"
            )

        if row["expires_at"] <= now:

            raise services.ConflictError(
                "Video has expired"
            )

        conn.execute(
            """
            UPDATE video_attachments
            SET status = 'pending',
                exercise_name = ?,
                updated_at = ?
            WHERE id = ?
                AND user_id = ?
            """,
            (
                exercise_name,
                now,
                attachment_id,
                user_id,
            ),
        )

        return public_attachment(
            get_attachment(
                conn,
                user_id,
                attachment_id,
            )
        )


def expire_videos():

    now = format_time(utc_now())

    with transaction() as conn:

        cursor = conn.execute(
            """
            UPDATE video_attachments
            SET status = 'expired',
                media_url = NULL,
                claim_token = NULL,
                result_json = CASE
                    WHEN status = 'pending' THEN ?
                    ELSE NULL
                END,
                last_error = CASE
                    WHEN status = 'pending' THEN 'Expired'
                    ELSE NULL
                END,
                updated_at = ?
            WHERE status IN (
                'awaiting_intent',
                'pending'
            )
                AND expires_at <= ?
            """,
            (
                json.dumps(
                    failed_result(
                        failure_message("expired")
                    ),
                    ensure_ascii=False,
                ),
                now,
                now,
            ),
        )

        return cursor.rowcount


def claim_next_video():

    now = format_time(utc_now())

    token = uuid4().hex

    with transaction() as conn:

        row = conn.execute(
            """
            SELECT *
            FROM video_attachments AS candidate
            WHERE candidate.status = 'pending'
                AND candidate.expires_at > ?
                AND candidate.attempt_count < ?
                AND NOT EXISTS (
                    SELECT 1
                    FROM video_attachments AS active
                    WHERE active.user_id = candidate.user_id
                        AND active.status = 'processing'
                )
            ORDER BY candidate.id
            LIMIT 1
            """,
            (
                now,
                MAX_VIDEO_ATTEMPTS,
            ),
        ).fetchone()

        if row is None:

            return None

        conn.execute(
            """
            UPDATE video_attachments
            SET status = 'processing',
                claim_token = ?,
                attempt_count = attempt_count + 1,
                processing_started_at = ?,
                updated_at = ?
            WHERE id = ?
                AND status = 'pending'
            """,
            (
                token,
                now,
                now,
                row["id"],
            ),
        )

        return get_attachment(
            conn,
            row["user_id"],
            row["id"],
        )


def verify_claim(conn, task):

    row = get_attachment(
        conn,
        task["user_id"],
        task["id"],
    )

    if (
        row["status"] != "processing"
        or not row["claim_token"]
        or row["claim_token"] != task["claim_token"]
    ):

        raise services.ConflictError(
            "Video processing claim is no longer valid"
        )

    return row


def complete_analysis(task, result):

    result = validate_result(result)

    # Preserve useful analysis information, but not
    # internal debugging data or arbitrary engine fields.

    result = {
        key: result[key]
        for key in (
            "status",
            "quality",
            "confidence",
            "view",
            "rep_count",
            "partial_reps",
            "overall_score",
            "summary",
            "reps",
            "warnings",
            "fatigue",
            "duration_s",
        )
        if key in result
    }

    now = format_time(utc_now())

    with transaction() as conn:

        row = verify_claim(conn, task)

        conn.execute(
            """
            INSERT INTO exercises(name)
            VALUES (?)
            ON CONFLICT(name) DO NOTHING
            """,
            (row["exercise_name"],),
        )

        exercise = conn.execute(
            """
            SELECT id
            FROM exercises
            WHERE name = ? COLLATE NOCASE
            """,
            (row["exercise_name"],),
        ).fetchone()

        cursor = conn.execute(
            """
            INSERT INTO form_analyses (
                user_id,
                exercise_id,
                status,
                rep_count,
                overall_score,
                summary
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                row["user_id"],
                exercise["id"],
                result["status"],
                result["rep_count"],
                result["overall_score"],
                result["summary"],
            ),
        )

        analysis_id = cursor.lastrowid

        for rep in result["reps"]:

            conn.execute(
                """
                INSERT INTO form_reps (
                    analysis_id,
                    rep_number,
                    score,
                    metrics,
                    issues
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    analysis_id,
                    rep["rep_number"],
                    rep["score"],
                    json.dumps(
                        rep["metrics"],
                        allow_nan=False,
                    ),
                    json.dumps(
                        rep["issues"],
                        allow_nan=False,
                    ),
                ),
            )

        status = (
            "completed"
            if result["status"] == "done"
            else "failed"
        )

        conn.execute(
            """
            UPDATE video_attachments
            SET status = ?,
                analysis_id = ?,
                result_json = ?,
                media_url = NULL,
                claim_token = NULL,
                processing_started_at = NULL,
                last_error = NULL,
                updated_at = ?
            WHERE id = ?
                AND claim_token = ?
            """,
            (
                status,
                analysis_id,
                json.dumps(
                    result,
                    ensure_ascii=False,
                    allow_nan=False,
                ),
                now,
                row["id"],
                row["claim_token"],
            ),
        )

        return public_attachment(
            get_attachment(
                conn,
                row["user_id"],
                row["id"],
            )
        )


def cancel_video(user_id, attachment_id):

    now = format_time(utc_now())

    with transaction() as conn:

        row = get_attachment(
            conn,
            user_id,
            attachment_id,
        )

        if row["status"] in TERMINAL_STATUSES:

            return public_attachment(row)

        conn.execute(
            """
            UPDATE video_attachments
            SET status = 'cancelled',
                media_url = NULL,
                claim_token = NULL,
                processing_started_at = NULL,
                updated_at = ?
            WHERE id = ?
                AND user_id = ?
            """,
            (
                now,
                attachment_id,
                user_id,
            ),
        )

        return public_attachment(
            get_attachment(
                conn,
                user_id,
                attachment_id,
            )
        )


def recover_interrupted_videos(
    active_video_ids=None,
):

    active_video_ids = set(
        active_video_ids or []
    )

    now = utc_now()

    cutoff = format_time(
        now - timedelta(
            minutes=PROCESSING_TIMEOUT_MINUTES
        )
    )

    recovered = 0

    with transaction() as conn:

        rows = conn.execute(
            """
            SELECT *
            FROM video_attachments
            WHERE status = 'processing'
                AND processing_started_at <= ?
            """,
            (cutoff,),
        ).fetchall()

        for row in rows:

            if row["id"] in active_video_ids:

                continue

            retry = (
                row["attempt_count"]
                < MAX_VIDEO_ATTEMPTS
                and row["expires_at"]
                > format_time(now)
            )

            conn.execute(
                """
                UPDATE video_attachments
                SET status = ?,
                    media_url = ?,
                    claim_token = NULL,
                    processing_started_at = NULL,
                    last_error = 'InterruptedAnalysis',
                    result_json = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    "pending" if retry else "failed",
                    row["media_url"] if retry else None,
                    None if retry else json.dumps(
                        failed_result(
                            failure_message("interrupted")
                        ),
                        ensure_ascii=False,
                    ),
                    format_time(now),
                    row["id"],
                ),
            )

            recovered += 1

    return recovered


def list_videos(
    user_id,
    limit=10,
    offset=0,
    status=None,
):

    if (
        type(limit) is not int
        or not 1 <= limit <= 50
        or type(offset) is not int
        or offset < 0
    ):

        raise services.InvalidDataError(
            "Invalid pagination"
        )

    allowed_statuses = (
        TERMINAL_STATUSES
        | {
            "awaiting_intent",
            "pending",
            "processing",
        }
    )

    if (
        status is not None
        and status not in allowed_statuses
    ):

        raise services.InvalidDataError(
            "Invalid video status"
        )

    with transaction() as conn:

        rows = conn.execute(
            """
            SELECT *
            FROM video_attachments
            WHERE user_id = ?
                AND (? IS NULL OR status = ?)
            ORDER BY id DESC
            LIMIT ? OFFSET ?
            """,
            (
                user_id,
                status,
                status,
                limit,
                offset,
            ),
        ).fetchall()

        return {
            "count": len(rows),
            "limit": limit,
            "offset": offset,
            "videos": [
                public_attachment(dict(row))
                for row in rows
            ],
        }
