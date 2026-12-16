import hashlib
import json
import sqlite3

from datetime import datetime
from zoneinfo import ZoneInfo

import database

from schemas import (
    WorkoutBatchCreate,
    WorkoutBatchCorrection,
    WorkoutSessionCreate,
    WorkoutSessionUpdate,
    validate_time_order
)


class WorkoutOperationError(Exception):
    pass


class WorkoutNotFoundError(WorkoutOperationError):
    pass


class WorkoutConflictError(WorkoutOperationError):
    pass


class WorkoutValidationError(WorkoutOperationError):
    pass


# ============================================================
# Transaction helpers
# ============================================================

def get_user(conn, user_id: int) -> dict:
    if type(user_id) is not int or user_id <= 0:
        raise WorkoutValidationError("Invalid user ID")

    row = conn.execute(
        "SELECT * FROM users WHERE id = ?",
        (user_id,)
    ).fetchone()

    if row is None:
        raise WorkoutNotFoundError("User not found")

    return dict(row)


def get_session(conn, user_id: int, session_id: int) -> dict:
    row = conn.execute(
        """
        SELECT *
        FROM workout_sessions
        WHERE id = ? AND user_id = ?
        """,
        (session_id, user_id)
    ).fetchone()

    if row is None:
        raise WorkoutNotFoundError("Workout session not found")

    return dict(row)


def insert_row(conn, table: str, data: dict) -> dict:
    allowed_tables = {
        "workout_sessions",
        "workout_sets"
    }

    if table not in allowed_tables:
        raise WorkoutValidationError("Invalid insertion table")

    from resources import validate_fields

    validate_fields(table, data)

    columns = ", ".join(data.keys())
    placeholders = ", ".join(["?"] * len(data))

    cursor = conn.execute(
        f"""
        INSERT INTO {table} ({columns})
        VALUES ({placeholders})
        """,
        tuple(data.values())
    )

    row = conn.execute(
        f"SELECT * FROM {table} WHERE id = ?",
        (cursor.lastrowid,)
    ).fetchone()

    return dict(row)


# ============================================================
# Workout date and timestamp consistency
# ============================================================

def timestamp_to_local_date(
    timestamp: str,
    user_timezone: str
) -> str:

    parsed = datetime.fromisoformat(
        timestamp.replace("Z", "+00:00")
    )

    return parsed.astimezone(
        ZoneInfo(user_timezone)
    ).date().isoformat()


def normalize_session_data(
    data: dict,
    user_timezone: str,
    existing: dict | None = None
) -> dict:

    payload = dict(data)

    combined = {
        "date": None,
        "started_at": None,
        "ended_at": None
    }

    if existing is not None:
        combined.update(existing)

    combined.update(payload)

    started_at = combined["started_at"]
    ended_at = combined["ended_at"]
    workout_date = combined["date"]

    try:
        validate_time_order(started_at, ended_at)

        reference_timestamp = started_at or ended_at

        inferred_date = None

        if reference_timestamp is not None:
            inferred_date = timestamp_to_local_date(
                reference_timestamp,
                user_timezone
            )

        if workout_date is None:
            workout_date = inferred_date

        elif started_at is not None:
            if workout_date != inferred_date:
                raise WorkoutValidationError(
                    "Workout date does not match "
                    "the local start date"
                )

        elif ended_at is not None:
            if workout_date > inferred_date:
                raise WorkoutValidationError(
                    "Workout date cannot be after "
                    "the local end date"
                )

        if workout_date is None:
            raise WorkoutValidationError(
                "Workout date or timestamp is required"
            )

        payload["date"] = workout_date

        return payload

    except ValueError as error:
        raise WorkoutValidationError(str(error)) from None


# ============================================================
# Idempotency
# ============================================================

def calculate_request_hash(data: dict) -> str:
    serialized = json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False
    )

    return hashlib.sha256(
        serialized.encode("utf-8")
    ).hexdigest()


def get_previous_operation(
    conn,
    user_id: int,
    operation_key: str,
    operation_type: str,
    request_hash: str
) -> dict | None:

    row = conn.execute(
        """
        SELECT operation_type, request_hash, result_json
        FROM operation_keys
        WHERE user_id = ? AND operation_key = ?
        """,
        (user_id, operation_key)
    ).fetchone()

    if row is None:
        return None

    if (
        row["operation_type"] != operation_type
        or row["request_hash"] != request_hash
    ):
        raise WorkoutConflictError(
            "Operation key was already used "
            "for a different request"
        )

    return json.loads(row["result_json"])


def save_operation(
    conn,
    user_id: int,
    operation_key: str,
    operation_type: str,
    request_hash: str,
    result: dict
) -> None:

    conn.execute(
        """
        INSERT INTO operation_keys (
            user_id,
            operation_key,
            operation_type,
            request_hash,
            result_json
        )
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            user_id,
            operation_key,
            operation_type,
            request_hash,
            json.dumps(
                result,
                ensure_ascii=False,
                allow_nan=False
            )
        )
    )


# ============================================================
# Exercise catalogue
# ============================================================

def resolve_exercise(
    conn,
    exercise_id: int | None,
    exercise_name: str | None
) -> int:

    if exercise_id is not None:
        row = conn.execute(
            """
            SELECT id
            FROM exercises
            WHERE id = ?
            """,
            (exercise_id,)
        ).fetchone()

        if row is None:
            raise WorkoutNotFoundError("Exercise not found")

        return row["id"]

    if not exercise_name:
        raise WorkoutValidationError(
            "Exercise name is required"
        )

    conn.execute(
        """
        INSERT INTO exercises (name)
        VALUES (?)
        ON CONFLICT(name) DO NOTHING
        """,
        (exercise_name,)
    )

    row = conn.execute(
        """
        SELECT id
        FROM exercises
        WHERE name = ? COLLATE NOCASE
        """,
        (exercise_name,)
    ).fetchone()

    if row is None:
        raise WorkoutOperationError(
            "Unable to resolve exercise"
        )

    return row["id"]


# ============================================================
# Workout result
# ============================================================

def get_workout_result(
    conn,
    user_id: int,
    session_id: int
) -> dict:

    session = get_session(
        conn,
        user_id,
        session_id
    )

    rows = conn.execute(
        """
        SELECT
            ws.*,
            e.name AS exercise_name
        FROM workout_sets AS ws
        JOIN exercises AS e
            ON e.id = ws.exercise_id
        WHERE ws.session_id = ?
        ORDER BY ws.set_number ASC, ws.id ASC
        """,
        (session_id,)
    ).fetchall()

    return {
        "session": session,
        "sets": [dict(row) for row in rows]
    }


# ============================================================
# Atomic workout creation and append
# ============================================================

def create_workout_batch(
    user_id: int,
    data: dict
) -> dict:

    request = WorkoutBatchCreate.model_validate(data)

    operation_type = "workout_batch_create"

    request_hash = calculate_request_hash(
        request.model_dump(mode="json")
    )

    conn = database.get_connection()

    try:
        conn.execute("BEGIN IMMEDIATE")

        user = get_user(conn, user_id)

        previous = get_previous_operation(
            conn,
            user_id,
            request.operation_key,
            operation_type,
            request_hash
        )

        if previous is not None:
            conn.commit()

            return {
                **previous,
                "replayed": True
            }

        if request.session_id is not None:
            session = get_session(
                conn,
                user_id,
                request.session_id
            )

        else:
            session_data = request.session.model_dump(
                exclude_unset=True
            )

            session_data = normalize_session_data(
                session_data,
                user["timezone"]
            )

            session_data["user_id"] = user_id

            session = insert_row(
                conn,
                "workout_sessions",
                session_data
            )

        session_id = session["id"]

        row = conn.execute(
            """
            SELECT COALESCE(MAX(set_number), 0)
                AS last_set_number
            FROM workout_sets
            WHERE session_id = ?
            """,
            (session_id,)
        ).fetchone()

        last_set_number = row["last_set_number"]

        if last_set_number + len(request.sets) > 10000:
            raise WorkoutValidationError(
                "Maximum set number exceeded"
            )

        created_set_ids = []

        for index, item in enumerate(
            request.sets,
            start=1
        ):
            exercise_id = resolve_exercise(
                conn,
                item.exercise_id,
                item.exercise_name
            )

            set_data = {
                "session_id": session_id,
                "exercise_id": exercise_id,
                "set_number": last_set_number + index,
                "weight_kg": item.weight_kg,
                "reps": item.reps,
                "rpe": item.rpe
            }

            record = insert_row(
                conn,
                "workout_sets",
                set_data
            )

            created_set_ids.append(record["id"])

        result = get_workout_result(
            conn,
            user_id,
            session_id
        )

        result["created_set_ids"] = created_set_ids
        result["created_set_count"] = len(created_set_ids)
        result["replayed"] = False

        save_operation(
            conn,
            user_id,
            request.operation_key,
            operation_type,
            request_hash,
            result
        )

        conn.commit()

        return result

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# ============================================================
# Atomic workout correction
# ============================================================

def correct_workout_batch(
    user_id: int,
    session_id: int,
    data: dict
) -> dict:

    request = WorkoutBatchCorrection.model_validate(data)

    operation_type = "workout_batch_correction"

    request_hash = calculate_request_hash({
        "session_id": session_id,
        "request": request.model_dump(
            mode="json",
            exclude_unset=True
        )
    })

    conn = database.get_connection()

    try:
        conn.execute("BEGIN IMMEDIATE")

        user = get_user(conn, user_id)

        previous = get_previous_operation(
            conn,
            user_id,
            request.operation_key,
            operation_type,
            request_hash
        )

        if previous is not None:
            conn.commit()

            return {
                **previous,
                "replayed": True
            }

        session = get_session(
            conn,
            user_id,
            session_id
        )

        if request.session is not None:
            changes = request.session.model_dump(
                exclude_unset=True
            )

            changes = normalize_session_data(
                changes,
                user["timezone"],
                existing=session
            )

            from resources import validate_fields

            validate_fields(
                "workout_sessions",
                changes
            )

            assignments = ", ".join(
                f"{field} = ?"
                for field in changes
            )

            conn.execute(
                f"""
                UPDATE workout_sessions
                SET {assignments}
                WHERE id = ? AND user_id = ?
                """,
                tuple(changes.values()) + (
                    session_id,
                    user_id
                )
            )

        corrected_set_ids = []

        # Validate the entire correction batch first.

        existing_rows = conn.execute(
            """
            SELECT *
            FROM workout_sets
            WHERE session_id = ?
            """,
            (session_id,)
        ).fetchall()

        existing_sets = {
            row["id"]: dict(row)
            for row in existing_rows
        }

        final_sets = {
            key: dict(value)
            for key, value in existing_sets.items()
        }

        pending_changes = {}

        for correction in request.sets:
            set_id = correction.set_id

            if set_id not in existing_sets:
                raise WorkoutNotFoundError(
                    "Workout set not found in this session"
                )

            changes = correction.changes.model_dump(
                exclude_unset=True
            )

            if "exercise_id" in changes:
                resolve_exercise(
                    conn,
                    changes["exercise_id"],
                    None
                )

            final_sets[set_id].update(changes)
            pending_changes[set_id] = changes

        final_numbers = [
            item["set_number"]
            for item in final_sets.values()
        ]

        if len(final_numbers) != len(set(final_numbers)):
            raise WorkoutConflictError(
                "Duplicate set numbers in corrected workout"
            )

        # Apply renumbering without temporary invalid values.

        moving = {
            set_id: changes["set_number"]
            for set_id, changes in pending_changes.items()
            if "set_number" in changes
            and changes["set_number"]
                != existing_sets[set_id]["set_number"]
        }

        occupied = {
            item["set_number"]: set_id
            for set_id, item in existing_sets.items()
        }

        current_numbers = {
            set_id: item["set_number"]
            for set_id, item in existing_sets.items()
        }

        while moving:
            progressed = False

            for set_id, target in list(moving.items()):
                if target not in occupied:
                    conn.execute(
                        """
                        UPDATE workout_sets
                        SET set_number = ?
                        WHERE id = ? AND session_id = ?
                        """,
                        (target, set_id, session_id)
                    )

                    occupied.pop(current_numbers[set_id])
                    occupied[target] = set_id
                    current_numbers[set_id] = target

                    del moving[set_id]

                    progressed = True

            if progressed:
                continue

            temporary = next(
                (
                    number
                    for number in range(1, 10001)
                    if number not in occupied
                    and number not in final_numbers
                ),
                None
            )

            if temporary is None:
                raise WorkoutConflictError(
                    "No temporary set number available"
                )

            set_id = next(iter(moving))

            conn.execute(
                """
                UPDATE workout_sets
                SET set_number = ?
                WHERE id = ? AND session_id = ?
                """,
                (temporary, set_id, session_id)
            )

            occupied.pop(current_numbers[set_id])
            occupied[temporary] = set_id
            current_numbers[set_id] = temporary

        # Apply all remaining field corrections.

        for set_id, changes in pending_changes.items():
            changes = dict(changes)

            changes.pop("set_number", None)

            if changes:
                from resources import validate_fields

                validate_fields(
                    "workout_sets",
                    changes
                )

                assignments = ", ".join(
                    f"{field} = ?"
                    for field in changes
                )

                conn.execute(
                    f"""
                    UPDATE workout_sets
                    SET {assignments}
                    WHERE id = ? AND session_id = ?
                    """,
                    tuple(changes.values()) + (
                        set_id,
                        session_id
                    )
                )

            corrected_set_ids.append(set_id)

        result = get_workout_result(
            conn,
            user_id,
            session_id
        )

        result["corrected_set_ids"] = corrected_set_ids
        result["corrected_set_count"] = len(
            corrected_set_ids
        )
        result["replayed"] = False

        save_operation(
            conn,
            user_id,
            request.operation_key,
            operation_type,
            request_hash,
            result
        )

        conn.commit()

        return result

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()