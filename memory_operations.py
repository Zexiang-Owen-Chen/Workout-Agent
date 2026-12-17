import sqlite3

import database
import services

from agent_operations import run_operation

from memory_schemas import (
    MemoryCreate,
    MemoryRevision,
    MemoryRetraction,
    MemoryQuery,
)


EVIDENCE_STRENGTH = {
    "inferred": 1,
    "observed": 2,
    "user_reported": 3,
}


def verify_source_message(
    conn,
    user_id,
    message_id,
):

    if type(message_id) is not int or message_id <= 0:

        raise ValueError(
            "Invalid source message ID"
        )

    row = conn.execute(
        """
        SELECT id
        FROM messages
        WHERE id = ?
            AND user_id = ?
            AND role = 'user'
        """,
        (
            message_id,
            user_id,
        ),
    ).fetchone()

    if row is None:

        raise services.NotFoundError(
            "Source message not found"
        )


def get_memory_row(
    conn,
    user_id,
    memory_id,
):

    row = conn.execute(
        """
        SELECT *
        FROM user_memories
        WHERE id = ?
            AND user_id = ?
        """,
        (
            memory_id,
            user_id,
        ),
    ).fetchone()

    if row is None:

        raise services.NotFoundError(
            "Memory not found"
        )

    return dict(row)


def find_active_memory(
    conn,
    user_id,
    category,
    memory_key,
):

    row = conn.execute(
        """
        SELECT *
        FROM user_memories
        WHERE user_id = ?
            AND category = ?
            AND memory_key = ?
            AND status = 'active'
        """,
        (
            user_id,
            category,
            memory_key,
        ),
    ).fetchone()

    return dict(row) if row is not None else None


def find_latest_memory(
    conn,
    user_id,
    category,
    memory_key,
):

    row = conn.execute(
        """
        SELECT *
        FROM user_memories
        WHERE user_id = ?
            AND category = ?
            AND memory_key = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (
            user_id,
            category,
            memory_key,
        ),
    ).fetchone()

    return dict(row) if row is not None else None


def insert_memory(
    conn,
    user_id,
    message_id,
    payload,
    supersedes_id=None,
):

    cursor = conn.execute(
        """
        INSERT INTO user_memories (
            user_id,
            category,
            memory_key,
            content,
            evidence_type,
            confidence,
            source_message_id,
            supersedes_id
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            payload["category"],
            payload["memory_key"],
            payload["content"],
            payload["evidence_type"],
            payload.get("confidence"),
            message_id,
            supersedes_id,
        ),
    )

    return get_memory_row(
        conn,
        user_id,
        cursor.lastrowid,
    )


def same_memory(existing, payload):

    return all(
        existing[field] == payload.get(field)
        for field in (
            "category",
            "memory_key",
            "content",
            "evidence_type",
            "confidence",
        )
    )


def verify_evidence_revision(
    existing,
    payload,
):

    previous_strength = EVIDENCE_STRENGTH[
        existing["evidence_type"]
    ]

    proposed_strength = EVIDENCE_STRENGTH[
        payload["evidence_type"]
    ]

    if proposed_strength < previous_strength:

        raise services.ConflictError(
            "Weaker evidence cannot replace "
            "a stronger active memory"
        )


def change_memory_status(
    conn,
    user_id,
    memory_id,
    new_status,
):

    cursor = conn.execute(
        """
        UPDATE user_memories
        SET
            status = ?,
            updated_at = strftime(
                '%Y-%m-%dT%H:%M:%SZ',
                'now'
            )
        WHERE id = ?
            AND user_id = ?
            AND status = 'active'
        """,
        (
            new_status,
            memory_id,
            user_id,
        ),
    )

    if cursor.rowcount != 1:

        raise services.ConflictError(
            "Memory is no longer active"
        )


def remember(
    user_id,
    message_id,
    operation_key,
    data,
):

    payload = MemoryCreate.model_validate(
        data
    ).model_dump()

    request = {
        "source_message_id": message_id,
        "memory": payload,
    }

    def action(conn, user):

        verify_source_message(
            conn,
            user_id,
            message_id,
        )

        existing = find_active_memory(
            conn,
            user_id,
            payload["category"],
            payload["memory_key"],
        )

        if existing is not None:

            if same_memory(existing, payload):

                return {
                    "memory": existing,
                    "changed": False,
                    "action": "unchanged",
                }

            raise services.ConflictError(
                "An active memory already exists. "
                "Retrieve it and use the revision operation."
            )

        latest = find_latest_memory(
            conn,
            user_id,
            payload["category"],
            payload["memory_key"],
        )

        if latest is not None:

            if latest["status"] == "retracted":

                raise services.ConflictError(
                    "This memory was previously retracted. "
                    "Use an explicit revision to restore it."
                )

        memory = insert_memory(
            conn,
            user_id,
            message_id,
            payload,
        )

        return {
            "memory": memory,
            "changed": True,
            "action": "created",
        }

    return run_operation(
        user_id,
        operation_key,
        "agent_memory_create",
        request,
        action,
    )


def revise_memory(
    user_id,
    message_id,
    operation_key,
    data,
):

    payload = MemoryRevision.model_validate(
        data
    ).model_dump()

    expected_memory_id = payload.pop(
        "expected_memory_id"
    )

    request = {
        "source_message_id": message_id,
        "expected_memory_id": expected_memory_id,
        "memory": payload,
    }

    def action(conn, user):

        verify_source_message(
            conn,
            user_id,
            message_id,
        )

        existing = get_memory_row(
            conn,
            user_id,
            expected_memory_id,
        )

        if (
            existing["category"] != payload["category"]
            or existing["memory_key"] != payload["memory_key"]
        ):

            raise services.ConflictError(
                "A revision must preserve the memory identity"
            )

        latest = find_latest_memory(
            conn,
            user_id,
            payload["category"],
            payload["memory_key"],
        )

        if (
            latest is None
            or latest["id"] != expected_memory_id
        ):

            raise services.ConflictError(
                "Memory has changed. Retrieve its latest version."
            )

        if existing["status"] == "superseded":

            raise services.ConflictError(
                "Cannot revise a superseded memory"
            )

        if (
            existing["source_message_id"] is not None
            and message_id < existing["source_message_id"]
        ):

            raise services.ConflictError(
                "Older evidence cannot replace newer evidence"
            )

        if existing["status"] == "retracted":

            if payload["evidence_type"] != "user_reported":

                raise services.ConflictError(
                    "Restoring a retracted memory requires "
                    "explicit user-reported evidence"
                )

            if (
                existing["source_message_id"] is not None
                and message_id <= existing["source_message_id"]
            ):

                raise services.ConflictError(
                    "Restoration requires a newer user message"
                )

            action_name = "restored"

        else:

            verify_evidence_revision(
                existing,
                payload,
            )

            if same_memory(existing, payload):

                return {
                    "memory": existing,
                    "changed": False,
                    "action": "unchanged",
                }

            change_memory_status(
                conn,
                user_id,
                expected_memory_id,
                "superseded",
            )

            action_name = "revised"

        memory = insert_memory(
            conn,
            user_id,
            message_id,
            payload,
            supersedes_id=expected_memory_id,
        )

        return {
            "memory": memory,
            "changed": True,
            "action": action_name,
            "previous_memory_id": expected_memory_id,
        }

    return run_operation(
        user_id,
        operation_key,
        "agent_memory_revision",
        request,
        action,
    )


def retract_memory(
    user_id,
    message_id,
    operation_key,
    data,
):

    payload = MemoryRetraction.model_validate(
        data
    ).model_dump()

    memory_id = payload["memory_id"]

    request = {
        "source_message_id": message_id,
        "memory_id": memory_id,
    }

    def action(conn, user):

        verify_source_message(
            conn,
            user_id,
            message_id,
        )

        existing = get_memory_row(
            conn,
            user_id,
            memory_id,
        )

        latest = find_latest_memory(
            conn,
            user_id,
            existing["category"],
            existing["memory_key"],
        )

        if (
            latest is None
            or latest["id"] != memory_id
        ):

            raise services.ConflictError(
                "Retrieve the latest memory before retracting it"
            )

        if existing["status"] == "retracted":

            return {
                "memory": existing,
                "changed": False,
                "action": "unchanged",
            }

        if existing["status"] != "active":

            raise services.ConflictError(
                "Only active memories can be retracted"
            )

        if (
            existing["source_message_id"] is not None
            and message_id < existing["source_message_id"]
        ):

            raise services.ConflictError(
                "Older messages cannot retract newer memories"
            )

        change_memory_status(
            conn,
            user_id,
            memory_id,
            "retracted",
        )

        conn.execute(
            """
            UPDATE user_memories
            SET source_message_id = ?
            WHERE id = ?
                AND user_id = ?
            """,
            (
                message_id,
                memory_id,
                user_id,
            ),
        )

        memory = get_memory_row(
            conn,
            user_id,
            memory_id,
        )

        return {
            "memory": memory,
            "changed": True,
            "action": "retracted",
        }

    return run_operation(
        user_id,
        operation_key,
        "agent_memory_retraction",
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


def query_memories(
    user_id,
    data=None,
):

    if type(user_id) is not int or user_id <= 0:

        raise ValueError(
            "Invalid user ID"
        )

    query = MemoryQuery.model_validate(
        data if data is not None else {}
    )

    conn = database.get_connection()

    try:

        user = conn.execute(
            """
            SELECT id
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
            "user_id = ?",
            "status = ?",
        ]

        parameters = [
            user_id,
            query.status,
        ]

        if query.category is not None:

            conditions.append(
                "category = ?"
            )

            parameters.append(
                query.category
            )

        if query.memory_key is not None:

            conditions.append(
                "memory_key = ?"
            )

            parameters.append(
                query.memory_key
            )

        if query.search is not None:

            conditions.append(
                """
                (
                    content LIKE ? ESCAPE '\\'
                    OR memory_key LIKE ? ESCAPE '\\'
                )
                """
            )

            search_pattern = (
                "%" + escape_like(query.search) + "%"
            )

            parameters.extend([
                search_pattern,
                search_pattern,
            ])

        parameters.extend([
            query.limit + 1,
            query.offset,
        ])

        rows = conn.execute(
            f"""
            SELECT *
            FROM user_memories
            WHERE {" AND ".join(conditions)}
            ORDER BY updated_at DESC, id DESC
            LIMIT ?
            OFFSET ?
            """,
            parameters,
        ).fetchall()

        has_more = len(rows) > query.limit

        records = [
            dict(row)
            for row in rows[:query.limit]
        ]

        return {
            "count": len(records),
            "limit": query.limit,
            "offset": query.offset,
            "has_more": has_more,
            "memories": records,
        }

    finally:

        conn.close()