import database
import services

from agent_operations import run_operation

from memory_operations import verify_source_message

from preference_schemas import PreferenceUpdate


DEFAULT_PREFERENCES = {
    "proactive_enabled": False,
    "nutrition_reminders_enabled": False,
    "preferred_contact_time": None,
    "last_proactive_at": None,
    "session_time_prompt_count": 0,
    "updated_at": None,
}


def read_preferences(conn, user_id):

    user = conn.execute(
        """
        SELECT id, timezone
        FROM users
        WHERE id = ?
        """,
        (user_id,),
    ).fetchone()

    if user is None:

        raise services.NotFoundError(
            "User not found"
        )

    row = conn.execute(
        """
        SELECT *
        FROM user_agent_preferences
        WHERE user_id = ?
        """,
        (user_id,),
    ).fetchone()

    result = dict(DEFAULT_PREFERENCES)

    if row is not None:

        result.update(dict(row))

    result["user_id"] = user_id

    result["timezone"] = user["timezone"]

    result["proactive_enabled"] = bool(
        result["proactive_enabled"]
    )

    result["nutrition_reminders_enabled"] = bool(
        result["nutrition_reminders_enabled"]
    )

    result["nutrition_proactive_available"] = (
        result["proactive_enabled"]
        and result["nutrition_reminders_enabled"]
    )

    return result


def get_preferences(user_id):

    conn = database.get_connection()

    try:

        return read_preferences(
            conn,
            user_id,
        )

    finally:

        conn.close()


def update_preferences(
    user_id,
    message_id,
    operation_key,
    data,
):

    update = PreferenceUpdate.model_validate(data)

    changes = update.model_dump(
        exclude_unset=True
    )

    request = {
        "message_id": message_id,
        "changes": changes,
    }

    def action(conn, user):

        verify_source_message(
            conn,
            user_id,
            message_id,
        )

        previous = read_preferences(
            conn,
            user_id,
        )

        latest_change = conn.execute(
            """
            SELECT MAX(
                CAST(
                    json_extract(
                        result_json,
                        '$.source_message_id'
                    ) AS INTEGER
                )
            ) AS message_id

            FROM operation_keys

            WHERE user_id = ?
                AND operation_type =
                    'agent_preferences_update'
            """,
            (user_id,),
        ).fetchone()

        latest_message_id = latest_change["message_id"]

        if (
            latest_message_id is not None
            and message_id < latest_message_id
        ):

            raise services.ConflictError(
                "A newer preference decision exists"
            )

        effective_changes = {
            key: value

            for key, value in changes.items()

            if previous[key] != value
        }

        if effective_changes:

            conn.execute(
                """
                INSERT INTO user_agent_preferences (
                    user_id
                )
                VALUES (?)

                ON CONFLICT(user_id)
                DO NOTHING
                """,
                (user_id,),
            )

            allowed_fields = {
                "proactive_enabled",
                "nutrition_reminders_enabled",
                "preferred_contact_time",
            }

            if not set(
                effective_changes
            ).issubset(allowed_fields):

                raise services.InvalidDataError(
                    "Invalid preference fields"
                )

            assignments = ", ".join(
                f"{key} = ?"
                for key in effective_changes
            )

            values = list(
                effective_changes.values()
            )

            conn.execute(
                f"""
                UPDATE user_agent_preferences

                SET {assignments},

                    updated_at = strftime(
                        '%Y-%m-%dT%H:%M:%SZ',
                        'now'
                    )

                WHERE user_id = ?
                """,
                (*values, user_id),
            )

        current = read_preferences(
            conn,
            user_id,
        )

        return {
            "preferences": current,
            "changed": bool(effective_changes),
            "previous_preferences": previous,
            "source_message_id": message_id,
        }

    return run_operation(
        user_id,
        operation_key,
        "agent_preferences_update",
        request,
        action,
    )