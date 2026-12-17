import hashlib
import json

import database
import services

from agent_operations import run_operation

from memory_operations import verify_source_message

from goal_schemas import (
    GoalCreate,
    GoalQuery,
    GoalRevision,
    GoalTarget,
)


ALLOWED_STATUS_TRANSITIONS = {
    "active": {
        "paused",
        "achieved",
        "abandoned",
    },
    "paused": {
        "active",
        "achieved",
        "abandoned",
    },
    "achieved": {
        "active",
    },
    "abandoned": {
        "active",
    },
}


def serialise_json(value):

    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def calculate_goal_revision(row):

    payload = dict(row)

    return hashlib.sha256(
        serialise_json(payload).encode("utf-8")
    ).hexdigest()


def format_goal(row):

    result = dict(row)

    result["revision"] = calculate_goal_revision(
        result
    )

    target_json = result.pop("target_json")

    result["target"] = (
        json.loads(target_json)
        if target_json is not None
        else None
    )

    return result


def encode_target(target):

    if target is None:
        return None

    validated = GoalTarget.model_validate(
        target
    )

    return serialise_json(
        validated.model_dump(
            mode="json",
            exclude_none=True,
        )
    )


def get_goal_row(conn, user_id, goal_id):

    row = conn.execute(
        """
        SELECT *
        FROM user_goals
        WHERE id = ?
          AND user_id = ?
        """,
        (goal_id, user_id),
    ).fetchone()

    if row is None:

        raise services.NotFoundError(
            "Goal not found"
        )

    return dict(row)


def find_equivalent_active_goal(
    conn,
    user_id,
    description,
    target_json,
):

    rows = conn.execute(
        """
        SELECT *
        FROM user_goals
        WHERE user_id = ?
          AND status IN ('active', 'paused')
        ORDER BY id DESC
        """,
        (user_id,),
    ).fetchall()

    normalized_description = " ".join(
        description.casefold().split()
    )

    for row in rows:

        existing_description = " ".join(
            row["description"].casefold().split()
        )

        if (
            existing_description
            == normalized_description
            and row["target_json"] == target_json
        ):

            return dict(row)

    return None


def create_goal(
    user_id,
    message_id,
    operation_key,
    data,
):

    validated = GoalCreate.model_validate(
        data
    )

    payload = validated.model_dump(
        mode="json"
    )

    request = {
        "source_message_id": message_id,
        "goal": payload,
    }

    def action(conn, user):

        verify_source_message(
            conn,
            user_id,
            message_id,
        )

        target_json = encode_target(
            payload["target"]
        )

        existing = find_equivalent_active_goal(
            conn,
            user_id,
            payload["description"],
            target_json,
        )

        if existing is not None:

            return {
                "goal": format_goal(existing),
                "changed": False,
                "action": "already_exists",
            }

        cursor = conn.execute(
            """
            INSERT INTO user_goals (
                user_id,
                description,
                priority,
                status,
                target_json,
                source_message_id
            )
            VALUES (?, ?, ?, 'active', ?, ?)
            """,
            (
                user_id,
                payload["description"],
                payload["priority"],
                target_json,
                message_id,
            ),
        )

        row = get_goal_row(
            conn,
            user_id,
            cursor.lastrowid,
        )

        return {
            "goal": format_goal(row),
            "changed": True,
            "action": "created",
        }

    return run_operation(
        user_id,
        operation_key,
        "agent_goal_create",
        request,
        action,
    )


def validate_status_transition(
    previous_status,
    new_status,
):

    if previous_status == new_status:
        return

    allowed = ALLOWED_STATUS_TRANSITIONS.get(
        previous_status,
        set(),
    )

    if new_status not in allowed:

        raise services.ConflictError(
            "Invalid goal status transition"
        )


def revise_goal(
    user_id,
    message_id,
    operation_key,
    data,
):

    validated = GoalRevision.model_validate(
        data
    )

    goal_id = validated.goal_id

    expected_revision = (
        validated.expected_revision
    )

    changes = validated.changes.model_dump(
        mode="json",
        exclude_unset=True,
    )

    request = {
        "source_message_id": message_id,
        "goal_id": goal_id,
        "expected_revision": expected_revision,
        "changes": changes,
    }

    def action(conn, user):

        verify_source_message(
            conn,
            user_id,
            message_id,
        )

        existing = get_goal_row(
            conn,
            user_id,
            goal_id,
        )

        current_revision = (
            calculate_goal_revision(existing)
        )

        if current_revision != expected_revision:

            raise services.ConflictError(
                "Goal has changed. "
                "Query the latest goal before revising it."
            )

        previous_message_id = existing[
            "source_message_id"
        ]

        if (
            previous_message_id is not None
            and message_id < previous_message_id
        ):

            raise services.ConflictError(
                "An older message cannot override "
                "a newer goal decision"
            )

        updates = dict(changes)

        if "status" in updates:

            validate_status_transition(
                existing["status"],
                updates["status"],
            )

        if "target" in updates:

            target = updates.pop("target")

            updates["target_json"] = (
                encode_target(target)
            )

        updates = {
            field: value
            for field, value in updates.items()
            if existing[field] != value
        }

        if not updates:

            return {
                "goal": format_goal(existing),
                "changed": False,
                "action": "unchanged",
            }

        allowed_fields = {
            "description",
            "priority",
            "status",
            "target_json",
        }

        if set(updates) - allowed_fields:

            raise services.InvalidDataError(
                "Invalid goal update fields"
            )

        assignments = [
            f"{field} = ?"
            for field in updates
        ]

        assignments.extend([
            "source_message_id = ?",
            (
                "updated_at = "
                "strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
            ),
        ])

        values = [
            *updates.values(),
            message_id,
            goal_id,
            user_id,
        ]

        cursor = conn.execute(
            f"""
            UPDATE user_goals
            SET {", ".join(assignments)}
            WHERE id = ?
              AND user_id = ?
            """,
            values,
        )

        if cursor.rowcount != 1:

            raise services.ConflictError(
                "Goal could not be updated"
            )

        updated = get_goal_row(
            conn,
            user_id,
            goal_id,
        )

        return {
            "goal": format_goal(updated),
            "changed": True,
            "action": "revised",
            "previous_goal": format_goal(existing),
        }

    return run_operation(
        user_id,
        operation_key,
        "agent_goal_revision",
        request,
        action,
    )


def escape_like(value):

    return (
        value
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


def query_goals(user_id, data=None):

    if type(user_id) is not int or user_id <= 0:

        raise services.InvalidDataError(
            "Invalid user ID"
        )

    query = GoalQuery.model_validate(
        {} if data is None else data
    )

    conn = database.get_connection()

    try:

        conn.execute("BEGIN")

        user = conn.execute(
            """
            SELECT id, goal
            FROM users
            WHERE id = ?
            """,
            (user_id,),
        ).fetchone()

        if user is None:

            raise services.NotFoundError(
                "User not found"
            )

        conditions = [
            "user_id = ?"
        ]

        parameters = [
            user_id
        ]

        if query.status is not None:

            conditions.append(
                "status = ?"
            )

            parameters.append(
                query.status
            )

        if query.category is not None:

            conditions.append(
                """
                COALESCE(
                    json_extract(
                        target_json,
                        '$.category'
                    ),
                    'other'
                ) = ?
                """
            )

            parameters.append(
                query.category
            )

        if query.search is not None:

            pattern = (
                "%"
                + escape_like(query.search)
                + "%"
            )

            conditions.append(
                """
                (
                    description LIKE ? ESCAPE '\\'
                    OR
                    COALESCE(
                        target_json,
                        ''
                    ) LIKE ? ESCAPE '\\'
                )
                """
            )

            parameters.extend([
                pattern,
                pattern,
            ])

        rows = conn.execute(
            f"""
            SELECT *
            FROM user_goals
            WHERE {" AND ".join(conditions)}
            ORDER BY
                CASE status
                    WHEN 'active' THEN 0
                    WHEN 'paused' THEN 1
                    WHEN 'achieved' THEN 2
                    ELSE 3
                END,
                priority IS NULL ASC,
                priority DESC,
                updated_at DESC,
                id DESC
            LIMIT ?
            OFFSET ?
            """,
            (
                *parameters,
                query.limit + 1,
                query.offset,
            ),
        ).fetchall()

        has_more = len(rows) > query.limit

        goals = [
            format_goal(row)
            for row in rows[:query.limit]
        ]

        active_count = conn.execute(
            """
            SELECT COUNT(*)
            FROM user_goals
            WHERE user_id = ?
              AND status = 'active'
            """,
            (user_id,),
        ).fetchone()[0]

        result = {
            "goals": goals,
            "count": len(goals),
            "active_goal_count": active_count,
            "limit": query.limit,
            "offset": query.offset,
            "has_more": has_more,
            "legacy_profile_goal": user["goal"],
            "legacy_goal_requires_confirmation": (
                bool(user["goal"])
                and active_count == 0
            ),
        }

        conn.commit()

        return result

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()