import sqlite3

from datetime import date as Date

from pydantic import ValidationError

import crud
import database
import workout_operations
import meal_operations

from resources import resolve_resource, validate_fields

from schemas import (
    CREATE_SCHEMAS,
    UPDATE_SCHEMAS,
    RecordFilters,
    normalize_phone,
    validate_date,
)


# ============================================================
# Service exceptions
# ============================================================

class ServiceError(Exception):
    pass


class NotFoundError(ServiceError):
    pass


class PermissionDeniedError(ServiceError):
    pass


class InvalidDataError(ServiceError):
    pass


class ConflictError(ServiceError):
    pass


# ============================================================
# Shared validation
# ============================================================

def check_resource(resource: str) -> None:
    try:
        resolve_resource(resource)
    except ValueError:
        raise NotFoundError("Resource not found") from None


def check_user(user_id: int) -> None:

    if type(user_id) is not int or user_id <= 0:
        raise InvalidDataError("Invalid user ID")

    if crud.get_record("users", user_id) is None:
        raise NotFoundError("User not found")


def format_validation_error(error: ValidationError) -> str:

    details = []

    for item in error.errors():

        field = ".".join(
            str(part) for part in item["loc"]
        )

        message = item["msg"]

        details.append(f"{field}: {message}")

    return "; ".join(details)


def validate_payload(
    resource: str,
    data: dict,
    update: bool = False,
) -> dict:

    check_resource(resource)

    schemas = UPDATE_SCHEMAS if update else CREATE_SCHEMAS

    schema = schemas[resource]

    try:

        model = schema.model_validate(data)

        return model.model_dump(exclude_unset=True)

    except ValidationError as error:

        raise InvalidDataError(
            format_validation_error(error)
        ) from None


def translate_integrity_error(
    error: sqlite3.IntegrityError,
) -> ServiceError:

    message = str(error)

    if "UNIQUE constraint failed" in message:

        return ConflictError(
            "Record already exists"
        )

    if "FOREIGN KEY constraint failed" in message:

        return ConflictError(
            "Invalid or referenced related record"
        )

    return InvalidDataError(
        "Data violates database constraints"
    )


def translate_workout_error(
    error: Exception,
) -> ServiceError:

    if isinstance(
        error,
        workout_operations.WorkoutNotFoundError,
    ):

        return NotFoundError(str(error))

    if isinstance(
        error,
        workout_operations.WorkoutConflictError,
    ):

        return ConflictError(str(error))

    if isinstance(error, ValidationError):

        return InvalidDataError(
            format_validation_error(error)
        )

    if isinstance(
        error,
        workout_operations.WorkoutValidationError,
    ):

        return InvalidDataError(str(error))

    if isinstance(error, sqlite3.IntegrityError):

        return translate_integrity_error(error)

    if isinstance(error, ValueError):

        return InvalidDataError(str(error))

    return ServiceError("Workout operation failed")


# ============================================================
# User registration and profile
# ============================================================

def register_user(data: dict) -> dict:

    payload = validate_payload(
        "users",
        data,
    )

    try:

        return crud.create_record(
            "users",
            payload,
        )

    except sqlite3.IntegrityError as error:

        raise translate_integrity_error(
            error
        ) from None


def get_user_profile(user_id: int) -> dict:

    check_user(user_id)

    record = crud.get_owned_record(
        "users",
        user_id,
        user_id,
    )

    if record is None:

        raise NotFoundError("User not found")

    return record


def update_user_profile(
    user_id: int,
    data: dict,
) -> dict:

    return update_user_record(
        "users",
        user_id,
        user_id,
        data,
    )


# ============================================================
# Read operations
# ============================================================

def get_user_record(
    resource: str,
    record_id: int,
    user_id: int,
) -> dict:

    check_resource(resource)

    check_user(user_id)

    record = crud.get_owned_record(
        resource,
        record_id,
        user_id,
    )

    if record is None:

        raise NotFoundError("Record not found")

    return record


def list_user_records(
    resource: str,
    user_id: int,
    limit: int = 100,
    offset: int = 0,
    filters: RecordFilters | dict | None = None,
) -> list[dict]:

    check_resource(resource)

    check_user(user_id)

    try:

        return crud.list_owned_records(
            resource,
            user_id,
            limit,
            offset,
            filters,
        )

    except ValidationError as error:

        raise InvalidDataError(
            format_validation_error(error)
        ) from None

    except ValueError as error:

        raise InvalidDataError(
            str(error)
        ) from None


# ============================================================
# Create operations
# ============================================================

def create_user_record(
    resource: str,
    user_id: int,
    data: dict,
) -> dict:

    check_resource(resource)

    check_user(user_id)

    if resource in {"users", "exercises"}:

        raise PermissionDeniedError(
            "Resource requires a dedicated creation operation"
        )

    payload = validate_payload(
        resource,
        data,
    )

    if resource in crud.DIRECT_USER_RESOURCES:

        payload["user_id"] = user_id

    validate_fields(
        resource,
        payload,
    )

    table = resolve_resource(resource)

    conn = database.get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        user = conn.execute(
            """
            SELECT id, timezone
            FROM users
            WHERE id = ?
            """,
            (user_id,)
        ).fetchone()

        if user is None:

            raise NotFoundError("User not found")

        if resource == "meals":

            payload = meal_operations.normalize_meal_data(
                payload,
                user["timezone"],
            )

        if resource == "workout_sessions":

            payload = workout_operations.normalize_session_data(
                payload,
                user["timezone"],
            )

        if resource == "workout_sets":

            session = conn.execute(
                """
                SELECT id
                FROM workout_sessions
                WHERE id = ? AND user_id = ?
                """,
                (
                    payload["session_id"],
                    user_id,
                )
            ).fetchone()

            if session is None:

                raise NotFoundError(
                    "Workout session not found"
                )

        validate_fields(
            resource,
            payload,
        )

        columns = ", ".join(
            payload.keys()
        )

        placeholders = ", ".join(
            ["?"] * len(payload)
        )

        values = tuple(
            payload.values()
        )

        cursor = conn.execute(
            f"""
            INSERT INTO {table} ({columns})
            VALUES ({placeholders})
            """,
            values,
        )

        row = conn.execute(
            f"""
            SELECT *
            FROM {table}
            WHERE id = ?
            """,
            (cursor.lastrowid,)
        ).fetchone()

        result = dict(row)

        conn.commit()

        return result

    except sqlite3.IntegrityError as error:

        conn.rollback()

        raise translate_integrity_error(
            error
        ) from None

    except workout_operations.WorkoutOperationError as error:

        conn.rollback()

        raise translate_workout_error(
            error
        ) from None

    except ValueError as error:

        conn.rollback()

        raise InvalidDataError(
            str(error)
        ) from None

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


# ============================================================
# Update operations
# ============================================================

def update_user_record(
    resource: str,
    record_id: int,
    user_id: int,
    data: dict,
) -> dict:

    check_resource(resource)

    check_user(user_id)

    if resource in {"exercises", "messages"}:

        raise PermissionDeniedError(
            "Resource cannot be updated through this operation"
        )

    payload = validate_payload(
        resource,
        data,
        update=True,
    )

    if not payload:

        raise InvalidDataError(
            "No changes provided"
        )

    if {"user_id", "session_id"} & set(payload):

        raise InvalidDataError(
            "Record ownership cannot be changed"
        )

    table = resolve_resource(resource)

    validate_fields(
        resource,
        payload,
    )

    scope, params = crud.build_scope(
        resource,
        user_id,
    )

    conn = database.get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        existing = conn.execute(
            f"""
            SELECT *
            FROM {table}
            WHERE id = ? AND ({scope})
            """,
            (record_id,) + params,
        ).fetchone()

        if existing is None:

            raise NotFoundError(
                "Record not found"
            )

        if resource in {
            "workout_sessions",
            "meals",
        }:

            user = conn.execute(
                """
                SELECT timezone
                FROM users
                WHERE id = ?
                """,
                (user_id,)
            ).fetchone()

            if user is None:

                raise NotFoundError(
                    "User not found"
                )

            if resource == "workout_sessions":

                payload = (
                    workout_operations.normalize_session_data(
                        payload,
                        user["timezone"],
                        existing=dict(existing),
                    )
                )

            elif resource == "meals":

                payload = (
                    meal_operations.normalize_meal_data(
                        payload,
                        user["timezone"],
                        existing=dict(existing),
                    )
                )

        validate_fields(
            resource,
            payload,
        )

        assignments = ", ".join(
            f"{field} = ?"
            for field in payload
        )

        conn.execute(
            f"""
            UPDATE {table}
            SET {assignments}
            WHERE id = ? AND ({scope})
            """,
            tuple(payload.values())
            + (record_id,)
            + params,
        )

        row = conn.execute(
            f"""
            SELECT *
            FROM {table}
            WHERE id = ? AND ({scope})
            """,
            (record_id,) + params,
        ).fetchone()

        result = dict(row)

        conn.commit()

        return result

    except sqlite3.IntegrityError as error:

        conn.rollback()

        raise translate_integrity_error(
            error
        ) from None

    except workout_operations.WorkoutOperationError as error:

        conn.rollback()

        raise translate_workout_error(
            error
        ) from None

    except ValueError as error:

        conn.rollback()

        raise InvalidDataError(
            str(error)
        ) from None

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


# ============================================================
# Delete operations
# ============================================================

def delete_user_record(
    resource: str,
    record_id: int,
    user_id: int,
) -> dict:

    check_resource(resource)

    check_user(user_id)

    if resource in {
        "users",
        "exercises",
        "messages",
    }:

        raise PermissionDeniedError(
            "Resource cannot be deleted through this operation"
        )

    try:

        deleted = crud.delete_owned_record(
            resource,
            record_id,
            user_id,
        )

        if not deleted:

            raise NotFoundError(
                "Record not found"
            )

        return {
            "deleted": True,
            "resource": resource,
            "id": record_id,
        }

    except sqlite3.IntegrityError as error:

        raise translate_integrity_error(
            error
        ) from None


# ============================================================
# Shared exercise catalogue
# ============================================================

def get_or_create_exercise(name: str) -> dict:

    payload = validate_payload(
        "exercises",
        {"name": name},
    )

    conn = database.get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        conn.execute(
            """
            INSERT INTO exercises (name)
            VALUES (?)
            ON CONFLICT(name) DO NOTHING
            """,
            (payload["name"],)
        )

        row = conn.execute(
            """
            SELECT *
            FROM exercises
            WHERE name = ? COLLATE NOCASE
            """,
            (payload["name"],)
        ).fetchone()

        result = dict(row)

        conn.commit()

        return result

    except sqlite3.IntegrityError as error:

        conn.rollback()

        raise translate_integrity_error(
            error
        ) from None

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


# ============================================================
# User identity lookup
# ============================================================

def find_user_by_phone(
    phone: str,
) -> dict | None:

    if not isinstance(phone, str) or not phone.strip():

        raise InvalidDataError(
            "Invalid phone number"
        )

    try:

        phone = normalize_phone(phone)

    except ValueError as error:

        raise InvalidDataError(
            str(error)
        ) from None

    conn = database.get_connection()

    try:

        row = conn.execute(
            """
            SELECT *
            FROM users
            WHERE phone = ?
            """,
            (phone,)
        ).fetchone()

        return (
            dict(row)
            if row is not None
            else None
        )

    finally:

        conn.close()


# ============================================================
# Conversation history
# ============================================================

def get_conversation_history(
    user_id: int,
    limit: int = 50,
) -> list[dict]:

    check_user(user_id)

    if type(limit) is not int or not 1 <= limit <= 100:

        raise InvalidDataError(
            "Limit must be between 1 and 100"
        )

    conn = database.get_connection()

    try:

        rows = conn.execute(
            """
            SELECT *
            FROM messages
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (
                user_id,
                limit,
            )
        ).fetchall()

        return [
            dict(row)
            for row in reversed(rows)
        ]

    finally:

        conn.close()


# ============================================================
# Atomic workout operations
# ============================================================

def create_workout_batch(
    user_id: int,
    data: dict,
) -> dict:

    check_user(user_id)

    try:

        return workout_operations.create_workout_batch(
            user_id,
            data,
        )

    except (
        ValidationError,
        sqlite3.IntegrityError,
        workout_operations.WorkoutOperationError,
        ValueError,
    ) as error:

        raise translate_workout_error(
            error
        ) from None


def correct_workout_batch(
    user_id: int,
    session_id: int,
    data: dict,
) -> dict:

    check_user(user_id)

    if type(session_id) is not int or session_id <= 0:

        raise InvalidDataError(
            "Invalid session ID"
        )

    try:

        return workout_operations.correct_workout_batch(
            user_id,
            session_id,
            data,
        )

    except (
        ValidationError,
        sqlite3.IntegrityError,
        workout_operations.WorkoutOperationError,
        ValueError,
    ) as error:

        raise translate_workout_error(
            error
        ) from None


# ============================================================
# Daily summary
# ============================================================

def get_daily_summary(
    user_id: int,
    date: str,
) -> dict:

    check_user(user_id)

    try:

        if not isinstance(date, str):

            raise ValueError(
                "Invalid date"
            )

        if Date.fromisoformat(date).isoformat() != date:

            raise ValueError(
                "Date must use YYYY-MM-DD"
            )

        validate_date(date)

    except ValueError as error:

        raise InvalidDataError(
            str(error)
        ) from None

    conn = database.get_connection()

    try:

        # Read all records from one consistent snapshot.

        conn.execute("BEGIN")

        user = conn.execute(
            """
            SELECT
                id,
                timezone,
                goal,
                onboarding_step
            FROM users
            WHERE id = ?
            """,
            (user_id,)
        ).fetchone()

        if user is None:

            raise NotFoundError(
                "User not found"
            )

        # ----------------------------------------------------
        # Body metrics
        # ----------------------------------------------------

        body_metrics = conn.execute(
            """
            SELECT *
            FROM body_metrics
            WHERE user_id = ? AND date = ?
            """,
            (
                user_id,
                date,
            )
        ).fetchone()

        # ----------------------------------------------------
        # Sleep, fatigue and recovery
        # ----------------------------------------------------

        daily_status = conn.execute(
            """
            SELECT *
            FROM daily_status
            WHERE user_id = ? AND date = ?
            """,
            (
                user_id,
                date,
            )
        ).fetchone()

        # ----------------------------------------------------
        # Nutrition by actual consumption date
        # ----------------------------------------------------

        nutrition = conn.execute(
            """
            SELECT
                COUNT(*) AS meal_count,

                SUM(calories) AS calories,
                SUM(protein) AS protein,
                SUM(carbs) AS carbs,
                SUM(fat) AS fat,

                COUNT(calories) AS calories_count,
                COUNT(protein) AS protein_count,
                COUNT(carbs) AS carbs_count,
                COUNT(fat) AS fat_count,

                AVG(confidence) AS average_confidence

            FROM meals

            WHERE user_id = ?
                AND consumed_date = ?
            """,
            (
                user_id,
                date,
            )
        ).fetchone()

        meals = conn.execute(
            """
            SELECT *
            FROM meals
            WHERE user_id = ?
                AND consumed_date = ?
            ORDER BY
                consumed_at IS NULL ASC,
                consumed_at ASC,
                id ASC
            """,
            (
                user_id,
                date,
            )
        ).fetchall()

        # ----------------------------------------------------
        # Workout sessions
        # ----------------------------------------------------

        session_rows = conn.execute(
            """
            SELECT *
            FROM workout_sessions
            WHERE user_id = ? AND date = ?
            ORDER BY started_at ASC, id ASC
            """,
            (
                user_id,
                date,
            )
        ).fetchall()

        sessions = []

        total_sets = 0

        total_logged_reps = 0

        known_rep_sets = 0

        total_logged_volume = 0.0

        known_volume_sets = 0

        exercise_summaries = {}

        for session_row in session_rows:

            session = dict(session_row)

            set_rows = conn.execute(
                """
                SELECT
                    ws.*,
                    e.name AS exercise_name
                FROM workout_sets AS ws
                JOIN exercises AS e
                    ON e.id = ws.exercise_id
                WHERE ws.session_id = ?
                ORDER BY
                    ws.set_number ASC,
                    ws.id ASC
                """,
                (session["id"],)
            ).fetchall()

            sets = [
                dict(row)
                for row in set_rows
            ]

            session["sets"] = sets

            sessions.append(session)

            for item in sets:

                total_sets += 1

                exercise_id = item["exercise_id"]

                if exercise_id not in exercise_summaries:

                    exercise_summaries[exercise_id] = {
                        "exercise_id": exercise_id,
                        "exercise_name": item["exercise_name"],
                        "set_count": 0,
                        "logged_reps": 0,
                        "known_rep_sets": 0,
                        "logged_volume_kg": 0.0,
                        "known_volume_sets": 0,
                        "max_weight_kg": None,
                    }

                exercise = exercise_summaries[
                    exercise_id
                ]

                exercise["set_count"] += 1

                reps = item["reps"]

                weight = item["weight_kg"]

                if reps is not None:

                    total_logged_reps += reps

                    known_rep_sets += 1

                    exercise["logged_reps"] += reps

                    exercise["known_rep_sets"] += 1

                if weight is not None:

                    previous_max = exercise[
                        "max_weight_kg"
                    ]

                    if (
                        previous_max is None
                        or weight > previous_max
                    ):

                        exercise["max_weight_kg"] = weight

                if weight is not None and reps is not None:

                    volume = weight * reps

                    total_logged_volume += volume

                    known_volume_sets += 1

                    exercise["logged_volume_kg"] += volume

                    exercise["known_volume_sets"] += 1

        for exercise in exercise_summaries.values():

            if exercise["known_rep_sets"] == 0:

                exercise["logged_reps"] = None

            if exercise["known_volume_sets"] == 0:

                exercise["logged_volume_kg"] = None

            else:

                exercise["logged_volume_kg"] = round(
                    exercise["logged_volume_kg"],
                    2,
                )

        # ----------------------------------------------------
        # Final response
        # ----------------------------------------------------

        result = {
            "user_id": user_id,

            "date": date,

            "timezone": user["timezone"],

            "goal": user["goal"],

            "onboarding_step": user["onboarding_step"],

            "body_metrics": (
                dict(body_metrics)
                if body_metrics is not None
                else None
            ),

            "daily_status": (
                dict(daily_status)
                if daily_status is not None
                else None
            ),

            "nutrition": {

                "meal_count": nutrition["meal_count"],

                "logged_calories": nutrition["calories"],

                "logged_protein_g": nutrition["protein"],

                "logged_carbs_g": nutrition["carbs"],

                "logged_fat_g": nutrition["fat"],

                "known_values": {
                    "calories": nutrition["calories_count"],
                    "protein": nutrition["protein_count"],
                    "carbs": nutrition["carbs_count"],
                    "fat": nutrition["fat_count"],
                },

                "average_confidence": (
                    nutrition["average_confidence"]
                ),

                "meals": [
                    dict(row)
                    for row in meals
                ],
            },

            "workout": {

                "session_count": len(sessions),

                "set_count": total_sets,

                "logged_reps": (
                    total_logged_reps
                    if known_rep_sets > 0
                    else None
                ),

                "known_rep_sets": known_rep_sets,

                "logged_volume_kg": (
                    round(total_logged_volume, 2)
                    if known_volume_sets > 0
                    else None
                ),

                "known_volume_sets": known_volume_sets,

                "exercises": list(
                    exercise_summaries.values()
                ),

                "sessions": sessions,
            },
        }

        conn.commit()

        return result

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()