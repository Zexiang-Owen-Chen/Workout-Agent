import database


MAX_SEARCHES_PER_MESSAGE = 2


def initialise_scientific_budget(conn):

    conn.execute("""
        CREATE TABLE IF NOT EXISTS scientific_search_attempts (
            message_id INTEGER NOT NULL
                REFERENCES messages(id) ON DELETE CASCADE,

            tool_call_id TEXT NOT NULL,

            created_at TEXT NOT NULL DEFAULT (
                strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
            ),

            PRIMARY KEY (
                message_id,
                tool_call_id
            )
        )
    """)


def reserve_search(
    user_id,
    message_id,
    tool_call_id,
):

    if (
        type(user_id) is not int
        or user_id <= 0
        or type(message_id) is not int
        or message_id <= 0
    ):

        raise ValueError(
            "Invalid scientific search context"
        )

    if (
        not isinstance(tool_call_id, str)
        or not tool_call_id.strip()
        or len(tool_call_id) > 255
    ):

        raise ValueError(
            "Scientific search requires a valid tool call ID"
        )

    conn = database.get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        initialise_scientific_budget(conn)

        owner = conn.execute(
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

        if owner is None:

            raise RuntimeError(
                "Invalid scientific search ownership"
            )

        previous = conn.execute(
            """
            SELECT 1
            FROM scientific_search_attempts
            WHERE message_id = ?
                AND tool_call_id = ?
            """,
            (
                message_id,
                tool_call_id,
            ),
        ).fetchone()

        count = conn.execute(
            """
            SELECT COUNT(*)
            FROM scientific_search_attempts
            WHERE message_id = ?
            """,
            (message_id,),
        ).fetchone()[0]

        if previous is not None:

            conn.commit()

            return {
                "allowed": False,
                "reason": "previous_attempt_reserved",
                "remaining": max(
                    0,
                    MAX_SEARCHES_PER_MESSAGE - count,
                ),
            }

        if count >= MAX_SEARCHES_PER_MESSAGE:

            conn.commit()

            return {
                "allowed": False,
                "reason": "search_budget_exhausted",
                "remaining": 0,
            }

        conn.execute(
            """
            INSERT INTO scientific_search_attempts (
                message_id,
                tool_call_id
            )
            VALUES (?, ?)
            """,
            (
                message_id,
                tool_call_id,
            ),
        )

        conn.commit()

        return {
            "allowed": True,
            "reason": None,
            "remaining": (
                MAX_SEARCHES_PER_MESSAGE - count - 1
            ),
        }

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()