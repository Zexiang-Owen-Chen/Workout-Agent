"""
Workout Agent - database layer.
Schema, migrations, constraints and connection management.
"""

import os
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

DB_NAME = os.environ.get("WORKOUT_DB_PATH", "workout.db")
SCHEMA_VERSION = 6

_NOW_UTC = "(strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))"


def get_connection():
    conn = sqlite3.connect(DB_NAME, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


SESSION_COLUMNS = """
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    date TEXT,
    started_at TEXT,
    ended_at TEXT,
    session_rpe REAL CHECK (session_rpe BETWEEN 1 AND 10),
    notes TEXT,
    CHECK (
        started_at IS NULL
        OR ended_at IS NULL
        OR ended_at >= started_at
    )
"""


SCHEMA = f"""
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    date_of_birth TEXT,
    gender TEXT,
    height_cm REAL CHECK (height_cm > 0),
    goal TEXT,
    phone TEXT UNIQUE,
    handle TEXT,
    timezone TEXT NOT NULL DEFAULT 'Europe/London',
    onboarding_step TEXT NOT NULL DEFAULT 'new',
    created_at TEXT NOT NULL DEFAULT {_NOW_UTC}
);

CREATE TABLE IF NOT EXISTS body_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    weight_kg REAL NOT NULL CHECK (weight_kg > 0),
    UNIQUE (user_id, date)
);

CREATE TABLE IF NOT EXISTS daily_status (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    sleep_hours REAL CHECK (sleep_hours BETWEEN 0 AND 24),
    fatigue INTEGER CHECK (fatigue BETWEEN 1 AND 10),
    recovery INTEGER CHECK (recovery BETWEEN 1 AND 10),
    notes TEXT,
    UNIQUE (user_id, date)
);

CREATE TABLE IF NOT EXISTS meals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    logged_at TEXT NOT NULL,
    description TEXT,
    calories REAL CHECK (calories >= 0),
    protein REAL CHECK (protein >= 0),
    carbs REAL CHECK (carbs >= 0),
    fat REAL CHECK (fat >= 0),
    source TEXT NOT NULL DEFAULT 'text'
        CHECK (source IN ('text', 'photo', 'manual')),
    image_url TEXT,
    confidence REAL CHECK (confidence BETWEEN 0 AND 1)
);

CREATE TABLE IF NOT EXISTS exercises (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE
);

CREATE TABLE IF NOT EXISTS workout_sessions (
    {SESSION_COLUMNS}
);

CREATE TABLE IF NOT EXISTS workout_sets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL
        REFERENCES workout_sessions(id) ON DELETE CASCADE,
    exercise_id INTEGER NOT NULL
        REFERENCES exercises(id) ON DELETE RESTRICT,
    set_number INTEGER NOT NULL CHECK (set_number >= 1),
    weight_kg REAL CHECK (weight_kg >= 0),
    reps INTEGER CHECK (reps >= 0),
    rpe REAL CHECK (rpe BETWEEN 1 AND 10),
    UNIQUE (session_id, set_number)
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    channel TEXT,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    external_id TEXT UNIQUE,
    created_at TEXT NOT NULL DEFAULT {_NOW_UTC},

    processing_status TEXT NOT NULL DEFAULT 'completed'
        CHECK (
            processing_status IN (
                'pending', 'processing', 'completed', 'failed'
            )
        ),

    retry_count INTEGER NOT NULL DEFAULT 0
        CHECK (retry_count >= 0),

    processing_started_at TEXT,
    processed_at TEXT,
    next_retry_at TEXT,
    last_error TEXT
);

CREATE TABLE IF NOT EXISTS operation_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    operation_key TEXT NOT NULL,
    operation_type TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    result_json TEXT NOT NULL CHECK (json_valid(result_json)),
    created_at TEXT NOT NULL DEFAULT {_NOW_UTC},
    UNIQUE (user_id, operation_key)
);

CREATE TABLE IF NOT EXISTS form_analyses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    set_id INTEGER REFERENCES workout_sets(id) ON DELETE SET NULL,
    exercise_id INTEGER NOT NULL
        REFERENCES exercises(id) ON DELETE RESTRICT,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'done', 'failed')),
    rep_count INTEGER CHECK (rep_count >= 0),
    overall_score REAL CHECK (overall_score BETWEEN 0 AND 100),
    summary TEXT,
    created_at TEXT NOT NULL DEFAULT {_NOW_UTC}
);

CREATE TABLE IF NOT EXISTS form_reps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    analysis_id INTEGER NOT NULL
        REFERENCES form_analyses(id) ON DELETE CASCADE,
    rep_number INTEGER NOT NULL CHECK (rep_number >= 1),
    score REAL CHECK (score BETWEEN 0 AND 100),
    metrics TEXT CHECK (metrics IS NULL OR json_valid(metrics)),
    issues TEXT CHECK (issues IS NULL OR json_valid(issues)),
    UNIQUE (analysis_id, rep_number)
);
"""


INDEXES = """
CREATE INDEX IF NOT EXISTS idx_workout_sessions_user_started
    ON workout_sessions (user_id, started_at);

CREATE INDEX IF NOT EXISTS idx_workout_sessions_user_date
    ON workout_sessions (user_id, date DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_meals_user_logged
    ON meals (user_id, logged_at);

CREATE INDEX IF NOT EXISTS idx_messages_user_created
    ON messages (user_id, created_at);

CREATE INDEX IF NOT EXISTS idx_messages_processing
    ON messages (processing_status, next_retry_at, id);

CREATE INDEX IF NOT EXISTS idx_workout_sets_exercise
    ON workout_sets (exercise_id);

CREATE INDEX IF NOT EXISTS idx_workout_sets_session_exercise
    ON workout_sets (session_id, exercise_id);

CREATE INDEX IF NOT EXISTS idx_form_analyses_user_created
    ON form_analyses (user_id, created_at);

CREATE INDEX IF NOT EXISTS idx_form_analyses_set
    ON form_analyses (set_id);
"""


VALIDATION_RULES = {
    "users": """
        NEW.onboarding_step NOT IN (
            'new', 'introduced', 'established'
        )
    """,

    "body_metrics": """
        NEW.weight_kg > 1000
    """,

    "workout_sets": """
        NEW.weight_kg > 1000
        OR NEW.reps > 10000
        OR NEW.set_number > 10000
    """,

    "meals": """
        NEW.calories > 50000
        OR NEW.protein > 5000
        OR NEW.carbs > 5000
        OR NEW.fat > 5000
    """
}


def _install_validation_triggers(conn):
    for table, condition in VALIDATION_RULES.items():
        for event in ("INSERT", "UPDATE"):
            trigger_name = f"validate_{table}_{event.lower()}"

            conn.execute(f"""
                CREATE TRIGGER IF NOT EXISTS {trigger_name}
                BEFORE {event} ON {table}
                FOR EACH ROW
                WHEN {condition}
                BEGIN
                    SELECT RAISE(
                        ABORT,
                        'Invalid data in {table}'
                    );
                END
            """)


def _execute_statements(conn, script):
    for statement in script.split(";"):
        statement = statement.strip()

        if statement:
            conn.execute(statement)


def _table_columns(conn, table):
    return {
        row["name"]: dict(row)
        for row in conn.execute(f"PRAGMA table_info({table})")
    }


def _check_not_legacy(conn):
    columns = _table_columns(conn, "users")

    if columns and "id" not in columns:
        raise RuntimeError(
            "Unsupported legacy database schema. "
            "Existing data has not been deleted."
        )


def _local_date(timestamp, timezone):
    if not timestamp:
        return None

    try:
        value = datetime.fromisoformat(
            timestamp.replace("Z", "+00:00")
        )

        if value.tzinfo is None:
            return None

        return value.astimezone(
            ZoneInfo(timezone)
        ).date().isoformat()

    except (ValueError, KeyError, TypeError):
        return None


def _migrate_workout_sessions(conn):
    columns = _table_columns(conn, "workout_sessions")

    if not columns:
        return

    needs_rebuild = (
        "date" not in columns
        or columns["started_at"]["notnull"] == 1
    )

    if not needs_rebuild:
        return

    conn.execute(f"""
        CREATE TABLE workout_sessions_v2 (
            {SESSION_COLUMNS}
        )
    """)

    existing_date = (
        "s.date AS existing_date"
        if "date" in columns
        else "NULL AS existing_date"
    )

    rows = conn.execute(f"""
        SELECT
            s.*,
            u.timezone AS user_timezone,
            {existing_date}
        FROM workout_sessions AS s
        JOIN users AS u ON u.id = s.user_id
    """).fetchall()

    for row in rows:
        date = row["existing_date"]

        if not date:
            date = _local_date(
                row["started_at"] or row["ended_at"],
                row["user_timezone"]
            )

        conn.execute("""
            INSERT INTO workout_sessions_v2 (
                id,
                user_id,
                date,
                started_at,
                ended_at,
                session_rpe,
                notes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            row["id"],
            row["user_id"],
            date,
            row["started_at"],
            row["ended_at"],
            row["session_rpe"],
            row["notes"]
        ))

    conn.execute("DROP TABLE workout_sessions")

    conn.execute("""
        ALTER TABLE workout_sessions_v2
        RENAME TO workout_sessions
    """)


def _migrate_messages(conn):
    columns = _table_columns(conn, "messages")

    if not columns:
        return

    additions = {
        "processing_status": """
            TEXT NOT NULL DEFAULT 'completed'
            CHECK (
                processing_status IN (
                    'pending', 'processing',
                    'completed', 'failed'
                )
            )
        """,

        "retry_count": """
            INTEGER NOT NULL DEFAULT 0
            CHECK (retry_count >= 0)
        """,

        "processing_started_at": "TEXT",
        "processed_at": "TEXT",
        "next_retry_at": "TEXT",
        "last_error": "TEXT"
    }

    for name, definition in additions.items():
        if name not in columns:
            conn.execute(f"""
                ALTER TABLE messages
                ADD COLUMN {name} {definition}
            """)

SCHEMA_V3 = f"""
CREATE TABLE IF NOT EXISTS agent_executions (
    message_id INTEGER PRIMARY KEY
        REFERENCES messages(id) ON DELETE CASCADE,

    transcript_json TEXT NOT NULL
        CHECK (json_valid(transcript_json)),

    final_reply TEXT,

    revision INTEGER NOT NULL DEFAULT 0
        CHECK (revision >= 0),

    updated_at TEXT NOT NULL DEFAULT {_NOW_UTC}
);

CREATE TABLE IF NOT EXISTS user_memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    user_id INTEGER NOT NULL
        REFERENCES users(id) ON DELETE CASCADE,

    category TEXT NOT NULL CHECK (
        category IN (
            'training',
            'nutrition',
            'recovery',
            'lifestyle',
            'goals',
            'preferences',
            'communication',
            'individual_response'
        )
    ),

    memory_key TEXT NOT NULL,

    content TEXT NOT NULL,

    evidence_type TEXT NOT NULL CHECK (
        evidence_type IN (
            'user_reported',
            'observed',
            'inferred'
        )
    ),

    confidence REAL CHECK (
        confidence BETWEEN 0 AND 1
    ),

    status TEXT NOT NULL DEFAULT 'active'
        CHECK (
            status IN (
                'active',
                'superseded',
                'retracted'
            )
        ),

    source_message_id INTEGER
        REFERENCES messages(id) ON DELETE SET NULL,

    supersedes_id INTEGER
        REFERENCES user_memories(id) ON DELETE SET NULL,

    created_at TEXT NOT NULL DEFAULT {_NOW_UTC},

    updated_at TEXT NOT NULL DEFAULT {_NOW_UTC},

    CHECK (
        evidence_type != 'inferred'
        OR confidence IS NOT NULL
    )
);

CREATE TABLE IF NOT EXISTS user_goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    user_id INTEGER NOT NULL
        REFERENCES users(id) ON DELETE CASCADE,

    description TEXT NOT NULL,

    priority INTEGER CHECK (
        priority BETWEEN 1 AND 10
    ),

    status TEXT NOT NULL DEFAULT 'active'
        CHECK (
            status IN (
                'active',
                'paused',
                'achieved',
                'abandoned'
            )
        ),

    target_json TEXT CHECK (
        target_json IS NULL
        OR json_valid(target_json)
    ),

    source_message_id INTEGER
        REFERENCES messages(id) ON DELETE SET NULL,

    created_at TEXT NOT NULL DEFAULT {_NOW_UTC},

    updated_at TEXT NOT NULL DEFAULT {_NOW_UTC}
);

CREATE TABLE IF NOT EXISTS user_agent_preferences (
    user_id INTEGER PRIMARY KEY
        REFERENCES users(id) ON DELETE CASCADE,

    proactive_enabled INTEGER NOT NULL DEFAULT 0
        CHECK (proactive_enabled IN (0, 1)),

    nutrition_reminders_enabled INTEGER NOT NULL DEFAULT 0
        CHECK (nutrition_reminders_enabled IN (0, 1)),

    preferred_contact_time TEXT,

    last_proactive_at TEXT,

    session_time_prompt_count INTEGER NOT NULL DEFAULT 0
        CHECK (
            session_time_prompt_count BETWEEN 0 AND 2
        ),

    updated_at TEXT NOT NULL DEFAULT {_NOW_UTC}
);
"""


INDEXES_V3 = """
CREATE INDEX IF NOT EXISTS idx_meals_user_consumed_date
    ON meals (user_id, consumed_date DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_user_memories_category
    ON user_memories (
        user_id,
        status,
        category,
        updated_at DESC
    );

CREATE UNIQUE INDEX IF NOT EXISTS idx_user_memories_active_key
    ON user_memories (
        user_id,
        category,
        memory_key
    )
    WHERE status = 'active';

CREATE INDEX IF NOT EXISTS idx_user_goals_status
    ON user_goals (
        user_id,
        status,
        priority
    );
"""


def _migrate_meals_v3(conn):

    columns = _table_columns(conn, "meals")

    additions = {
        "consumed_date": "TEXT",

        "consumed_at": "TEXT",

        "date_basis": """
            TEXT NOT NULL DEFAULT 'legacy_unknown'
            CHECK (
                date_basis IN (
                    'user_reported',
                    'context_resolved',
                    'legacy_inferred',
                    'legacy_unknown'
                )
            )
        """,
    }

    for name, definition in additions.items():

        if name not in columns:

            conn.execute(f"""
                ALTER TABLE meals
                ADD COLUMN {name} {definition}
            """)

    rows = conn.execute("""
        SELECT
            m.id,
            m.logged_at,
            u.timezone
        FROM meals AS m
        JOIN users AS u
            ON u.id = m.user_id
        WHERE m.consumed_date IS NULL
            AND m.date_basis = 'legacy_unknown'
    """).fetchall()

    for row in rows:

        consumed_date = _local_date(
            row["logged_at"],
            row["timezone"],
        )

        if consumed_date is not None:

            conn.execute("""
                UPDATE meals
                SET
                    consumed_date = ?,
                    date_basis = 'legacy_inferred'
                WHERE id = ?
            """, (
                consumed_date,
                row["id"],
            ))


def _migrate_v3(conn):

    _migrate_meals_v3(conn)

    _execute_statements(
        conn,
        SCHEMA_V3,
    )

    _execute_statements(
        conn,
        INDEXES_V3,
    )


SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS proactive_schedule (
    user_id INTEGER PRIMARY KEY
        REFERENCES users(id) ON DELETE CASCADE,

    evaluation_token TEXT,

    next_evaluation_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS proactive_deliveries (
    message_id INTEGER PRIMARY KEY
        REFERENCES messages(id) ON DELETE CASCADE,

    user_id INTEGER NOT NULL
        REFERENCES users(id) ON DELETE CASCADE,

    category TEXT NOT NULL CHECK (
        category IN (
            'general',
            'training',
            'recovery',
            'nutrition',
            'goal_progress',
            'check_in'
        )
    ),

    source_message_id INTEGER
        REFERENCES messages(id) ON DELETE SET NULL,

    recipient TEXT NOT NULL,

    expires_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_proactive_schedule_due
    ON proactive_schedule(next_evaluation_at);

CREATE INDEX IF NOT EXISTS idx_proactive_deliveries_user
    ON proactive_deliveries(user_id, message_id);
"""


# Email handles are authenticated by the signed Linq webhook, not by
# user-editable profile fields. Keep them separate from legacy phone accounts.
SCHEMA_V6 = """
CREATE TABLE IF NOT EXISTS linq_email_identities (
    user_id INTEGER PRIMARY KEY
        REFERENCES users(id) ON DELETE CASCADE,
    email TEXT NOT NULL COLLATE NOCASE UNIQUE
        CHECK (length(email) BETWEEN 3 AND 254)
);

CREATE VIEW IF NOT EXISTS linq_recipients AS
SELECT u.id, COALESCE(e.email, u.phone) AS recipient
FROM users AS u
LEFT JOIN linq_email_identities AS e ON e.user_id = u.id;
"""


def _migrate_v6(conn):
    _execute_statements(conn, SCHEMA_V6)

    # Do not allow unverified linking of a phone to an email-only account,
    # or attaching an email identity to a pre-existing phone account.
    for event in ("INSERT", "UPDATE"):
        conn.execute(f"""
            CREATE TRIGGER IF NOT EXISTS linq_email_no_phone_{event.lower()}
            BEFORE {event} ON linq_email_identities
            FOR EACH ROW
            WHEN EXISTS (
                SELECT 1 FROM users
                WHERE id = NEW.user_id AND phone IS NOT NULL
            )
            BEGIN
                SELECT RAISE(ABORT, 'Contact linking requires verification');
            END
        """)

    conn.execute("""
        CREATE TRIGGER IF NOT EXISTS linq_phone_no_email_update
        BEFORE UPDATE OF phone ON users
        FOR EACH ROW
        WHEN NEW.phone IS NOT NULL AND EXISTS (
            SELECT 1 FROM linq_email_identities
            WHERE user_id = NEW.id
        )
        BEGIN
            SELECT RAISE(ABORT, 'Contact linking requires verification');
        END
    """)


def init_db():

    from video_database import initialise_video_schema
    from video_feedback import initialise_feedback_schema

    conn = get_connection()

    try:

        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN IMMEDIATE")

        _check_not_legacy(conn)

        version = conn.execute(
            "PRAGMA user_version"
        ).fetchone()[0]

        if version > SCHEMA_VERSION:

            raise RuntimeError(
                "Database schema is newer than this application."
            )

        _execute_statements(
            conn,
            SCHEMA,
        )

        if version < 2:

            _migrate_workout_sessions(conn)
            _migrate_messages(conn)

        if version < 3:

            _migrate_v3(conn)

        _execute_statements(
            conn,
            INDEXES,
        )

        _execute_statements(
            conn,
            SCHEMA_V3,
        )

        _execute_statements(
            conn,
            INDEXES_V3,
        )

        _execute_statements(
            conn,
            SCHEMA_V4,
        )

        _migrate_v6(conn)

        initialise_video_schema(conn)

        initialise_feedback_schema(conn)

        _install_validation_triggers(conn)

        violations = conn.execute(
            "PRAGMA foreign_key_check"
        ).fetchall()

        if violations:

            raise RuntimeError(
                f"Migration failed: {len(violations)} "
                "foreign key violations."
            )

        conn.execute(
            f"PRAGMA user_version = {SCHEMA_VERSION}"
        )

        conn.commit()

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.execute("PRAGMA foreign_keys = ON")

        conn.close()