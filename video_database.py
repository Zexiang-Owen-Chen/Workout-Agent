VIDEO_SCHEMA = (

    """
    CREATE TABLE IF NOT EXISTS video_attachments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,

        user_id INTEGER NOT NULL
            REFERENCES users(id) ON DELETE CASCADE,

        message_id INTEGER NOT NULL
            REFERENCES messages(id) ON DELETE CASCADE,

        attachment_index INTEGER NOT NULL
            CHECK (attachment_index >= 0),

        media_url TEXT,

        content_type TEXT NOT NULL,

        status TEXT NOT NULL DEFAULT 'awaiting_intent'
            CHECK (
                status IN (
                    'awaiting_intent',
                    'pending',
                    'processing',
                    'completed',
                    'failed',
                    'expired',
                    'cancelled'
                )
            ),

        exercise_name TEXT
            CHECK (
                exercise_name IS NULL
                OR exercise_name IN ('squat', 'pushup')
            ),

        analysis_id INTEGER UNIQUE
            REFERENCES form_analyses(id)
            ON DELETE SET NULL,

        attempt_count INTEGER NOT NULL DEFAULT 0
            CHECK (attempt_count >= 0),

        claim_token TEXT,

        processing_started_at TEXT,

        expires_at TEXT NOT NULL,

        last_error TEXT,

        result_json TEXT
            CHECK (
                result_json IS NULL
                OR json_valid(result_json)
            ),

        created_at TEXT NOT NULL DEFAULT (
            strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
        ),

        updated_at TEXT NOT NULL DEFAULT (
            strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
        ),

        UNIQUE(message_id, attachment_index)
    )
    """,

    """
    CREATE INDEX IF NOT EXISTS
        idx_video_attachments_queue
    ON video_attachments(status, id)
    """,

    """
    CREATE INDEX IF NOT EXISTS
        idx_video_attachments_user
    ON video_attachments(user_id, created_at)
    """,

    """
    CREATE INDEX IF NOT EXISTS
        idx_video_attachments_expiry
    ON video_attachments(status, expires_at)
    """,

    """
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
    """,
)


def initialise_video_schema(conn):

    for statement in VIDEO_SCHEMA:

        conn.execute(statement)