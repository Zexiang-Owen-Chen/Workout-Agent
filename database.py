"""
Workout Agent - database layer (schema v2.0)

Scope of this module: connection, schema, constraints, indexes, initialisation.
CRUD / business-specific queries live elsewhere and are added later.

Conventions
- Primary keys are named `id`.
- Timestamps are UTC ISO-8601 strings (e.g. 2026-12-15T09:30:00Z).
- Dates (`date`, `date_of_birth`) are YYYY-MM-DD strings.
- The user's `timezone` is only used to decide which calendar day an entry
  belongs to; it never changes how timestamps are stored.
- Units are in column names (height_cm, weight_kg).
"""

import os
import sqlite3

# Override with WORKOUT_DB_PATH in deployment so the file sits on a persistent disk.
DB_NAME = os.environ.get("WORKOUT_DB_PATH", "workout.db")

SCHEMA_VERSION = 1

_NOW_UTC = "(strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))"


def get_connection():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")   # must be set per connection
    conn.execute("PRAGMA journal_mode = WAL")  # readers don't block the writer
    conn.execute("PRAGMA busy_timeout = 5000")  # wait up to 5s instead of 'database is locked'
    return conn


SCHEMA = f"""
-- ---------------------------------------------------------------- MVP ----

CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL,
    date_of_birth   TEXT,
    gender          TEXT,
    height_cm       REAL    CHECK (height_cm > 0),
    goal            TEXT,
    phone           TEXT    UNIQUE,
    handle          TEXT,
    timezone        TEXT    NOT NULL DEFAULT 'Europe/London',
    onboarding_step TEXT    NOT NULL DEFAULT 'new',
    created_at      TEXT    NOT NULL DEFAULT {_NOW_UTC}
);

CREATE TABLE IF NOT EXISTS body_metrics (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    date      TEXT    NOT NULL,
    weight_kg REAL    NOT NULL CHECK (weight_kg > 0),
    UNIQUE (user_id, date)
);

CREATE TABLE IF NOT EXISTS daily_status (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    date        TEXT    NOT NULL,
    sleep_hours REAL    CHECK (sleep_hours BETWEEN 0 AND 24),
    fatigue     INTEGER CHECK (fatigue  BETWEEN 1 AND 10),
    recovery    INTEGER CHECK (recovery BETWEEN 1 AND 10),
    notes       TEXT,
    UNIQUE (user_id, date)
);

CREATE TABLE IF NOT EXISTS meals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    logged_at   TEXT    NOT NULL,
    description TEXT,
    calories    REAL    CHECK (calories >= 0),
    protein     REAL    CHECK (protein  >= 0),
    carbs       REAL    CHECK (carbs    >= 0),
    fat         REAL    CHECK (fat      >= 0),
    source      TEXT    NOT NULL DEFAULT 'text'
                        CHECK (source IN ('text', 'photo', 'manual')),
    image_url   TEXT,
    confidence  REAL    CHECK (confidence BETWEEN 0 AND 1)
);

CREATE TABLE IF NOT EXISTS exercises (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE
);

CREATE TABLE IF NOT EXISTS workout_sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    started_at  TEXT    NOT NULL,
    ended_at    TEXT,
    session_rpe REAL    CHECK (session_rpe BETWEEN 1 AND 10),
    notes       TEXT,
    CHECK (ended_at IS NULL OR ended_at >= started_at)
);

CREATE TABLE IF NOT EXISTS workout_sets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL REFERENCES workout_sessions(id) ON DELETE CASCADE,
    exercise_id INTEGER NOT NULL REFERENCES exercises(id) ON DELETE RESTRICT,
    set_number  INTEGER NOT NULL CHECK (set_number >= 1),
    weight_kg   REAL    CHECK (weight_kg >= 0),
    reps        INTEGER CHECK (reps >= 0),
    rpe         REAL    CHECK (rpe BETWEEN 1 AND 10),
    UNIQUE (session_id, set_number)
);

CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    channel     TEXT,
    role        TEXT    NOT NULL CHECK (role IN ('user', 'assistant')),
    content     TEXT    NOT NULL,
    external_id TEXT    UNIQUE,   -- provider message id; dedupes webhook retries
    created_at  TEXT    NOT NULL DEFAULT {_NOW_UTC}
);

-- ------------------------------------------------------------ PHASE 2 ----

CREATE TABLE IF NOT EXISTS form_analyses (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    set_id        INTEGER REFERENCES workout_sets(id) ON DELETE SET NULL,  -- nullable
    exercise_id   INTEGER NOT NULL REFERENCES exercises(id) ON DELETE RESTRICT,
    status        TEXT    NOT NULL DEFAULT 'pending'
                          CHECK (status IN ('pending', 'done', 'failed')),
    rep_count     INTEGER CHECK (rep_count >= 0),
    overall_score REAL    CHECK (overall_score BETWEEN 0 AND 100),
    summary       TEXT,
    created_at    TEXT    NOT NULL DEFAULT {_NOW_UTC}
);

CREATE TABLE IF NOT EXISTS form_reps (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    analysis_id INTEGER NOT NULL REFERENCES form_analyses(id) ON DELETE CASCADE,
    rep_number  INTEGER NOT NULL CHECK (rep_number >= 1),
    score       REAL    CHECK (score BETWEEN 0 AND 100),
    metrics     TEXT    CHECK (metrics IS NULL OR json_valid(metrics)),  -- JSON
    issues      TEXT    CHECK (issues  IS NULL OR json_valid(issues)),   -- JSON
    UNIQUE (analysis_id, rep_number)
);

-- ------------------------------------------------------------- INDEXES ----
-- (user_id, date) on body_metrics / daily_status is already covered by UNIQUE.

CREATE INDEX IF NOT EXISTS idx_workout_sessions_user_started
    ON workout_sessions (user_id, started_at);
CREATE INDEX IF NOT EXISTS idx_meals_user_logged
    ON meals (user_id, logged_at);
CREATE INDEX IF NOT EXISTS idx_messages_user_created
    ON messages (user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_workout_sets_exercise
    ON workout_sets (exercise_id);
CREATE INDEX IF NOT EXISTS idx_form_analyses_user_created
    ON form_analyses (user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_form_analyses_set
    ON form_analyses (set_id);
"""


def _check_not_legacy(conn):
    """The old v1 schema used users.user_id; CREATE IF NOT EXISTS would silently keep it."""
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)")]
    if cols and "id" not in cols:
        raise RuntimeError(
            f"{DB_NAME} has the old schema (v1). Delete it and run init_db() again."
        )


def init_db():
    conn = get_connection()
    try:
        _check_not_legacy(conn)
        conn.executescript(SCHEMA)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    init_db()
    print(f"Initialised {DB_NAME} (schema v{SCHEMA_VERSION})")
