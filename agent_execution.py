import json

import database


def initialise_execution_schema(conn):

    conn.execute("""
        CREATE TABLE IF NOT EXISTS agent_executions (
            message_id INTEGER PRIMARY KEY
                REFERENCES messages(id) ON DELETE CASCADE,

            transcript_json TEXT NOT NULL
                CHECK (json_valid(transcript_json)),

            final_reply TEXT,

            revision INTEGER NOT NULL DEFAULT 0
                CHECK (revision >= 0),

            updated_at TEXT NOT NULL DEFAULT (
                strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
            )
        )
    """)


def serialise(value):

    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )


def verify_message_owner(
    conn,
    user_id: int,
    message_id: int,
):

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
        )
    ).fetchone()

    if row is None:

        raise RuntimeError(
            "Invalid agent execution context"
        )


def load_or_create_execution(
    user_id: int,
    message_id: int,
    initial_transcript: list,
) -> dict:

    conn = database.get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        initialise_execution_schema(conn)

        verify_message_owner(
            conn,
            user_id,
            message_id,
        )

        conn.execute(
            """
            INSERT INTO agent_executions (
                message_id,
                transcript_json
            )
            VALUES (?, ?)
            ON CONFLICT(message_id) DO NOTHING
            """,
            (
                message_id,
                serialise(initial_transcript),
            )
        )

        row = conn.execute(
            """
            SELECT *
            FROM agent_executions
            WHERE message_id = ?
            """,
            (message_id,)
        ).fetchone()

        result = {
            "message_id": message_id,
            "transcript": json.loads(
                row["transcript_json"]
            ),
            "final_reply": row["final_reply"],
            "revision": row["revision"],
        }

        conn.commit()

        return result

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


def save_execution(
    user_id: int,
    message_id: int,
    transcript: list,
    expected_revision: int,
    final_reply: str | None = None,
) -> int:

    conn = database.get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        verify_message_owner(
            conn,
            user_id,
            message_id,
        )

        cursor = conn.execute(
            """
            UPDATE agent_executions
            SET
                transcript_json = ?,
                final_reply = ?,
                revision = revision + 1,
                updated_at = strftime(
                    '%Y-%m-%dT%H:%M:%SZ',
                    'now'
                )
            WHERE message_id = ?
                AND revision = ?
                AND final_reply IS NULL
            """,
            (
                serialise(transcript),
                final_reply,
                message_id,
                expected_revision,
            )
        )

        if cursor.rowcount != 1:

            raise RuntimeError(
                "Agent execution revision conflict"
            )

        conn.commit()

        return expected_revision + 1

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


def get_pending_tool_calls(
    transcript: list
) -> list:

    pending = {}

    seen_ids = set()

    for message in transcript:

        role = message.get("role")

        if role == "assistant":

            if pending:

                raise RuntimeError(
                    "Incomplete previous tool execution"
                )

            for call in message.get("tool_calls") or []:

                call_id = call["id"]

                if call_id in seen_ids:

                    raise RuntimeError(
                        "Duplicate tool call identifier"
                    )

                seen_ids.add(call_id)

                pending[call_id] = call

        elif role == "tool":

            call_id = message["tool_call_id"]

            if call_id not in pending:

                raise RuntimeError(
                    "Unexpected tool execution result"
                )

            del pending[call_id]

        elif pending:

            raise RuntimeError(
                "Invalid tool execution sequence"
            )

    return list(pending.values())


def count_tool_calls(
    transcript: list
) -> int:

    return sum(
        len(message.get("tool_calls") or [])
        for message in transcript
        if message.get("role") == "assistant"
    )


def count_tool_rounds(
    transcript: list
) -> int:

    return sum(
        1
        for message in transcript
        if message.get("role") == "assistant"
        and message.get("tool_calls")
    )