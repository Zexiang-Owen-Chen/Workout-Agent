import sqlite3

import database
import services
import meal_operations

from nutrition_validation import (
    NUTRITION_FIELDS,
    assess_nutrition,
    validate_nutrition_estimate,
)

from resources import validate_fields

from workout_operations import (
    calculate_request_hash,
    get_previous_operation,
    save_operation,
    WorkoutConflictError,
)


# ============================================================
# Allowed fields
# ============================================================

PROFILE_FIELDS = {
    "name",
    "date_of_birth",
    "gender",
    "height_cm",
    "goal",
    "timezone",
    "onboarding_step",
}


DAILY_STATUS_FIELDS = {
    "sleep_hours",
    "fatigue",
    "recovery",
    "notes",
}


MEAL_FIELDS = {
    "logged_at",
    "consumed_date",
    "consumed_at",
    "date_basis",
    "description",
    "calories",
    "protein",
    "carbs",
    "fat",
    "confidence",
}


# ============================================================
# Shared transaction management
# ============================================================

def run_operation(
    user_id: int,
    operation_key: str,
    operation_type: str,
    request: dict,
    action,
) -> dict:

    if type(user_id) is not int or user_id <= 0:
        raise services.InvalidDataError("Invalid user ID")

    if (
        not isinstance(operation_key, str)
        or not operation_key
        or len(operation_key) > 255
    ):
        raise services.InvalidDataError(
            "Invalid operation key"
        )

    request_hash = calculate_request_hash(request)

    conn = database.get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        user = conn.execute(
            "SELECT * FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()

        if user is None:

            raise services.NotFoundError(
                "User not found"
            )

        previous = get_previous_operation(
            conn,
            user_id,
            operation_key,
            operation_type,
            request_hash,
        )

        if previous is not None:

            conn.commit()

            return {
                **previous,
                "replayed": True,
            }

        result = action(
            conn,
            dict(user),
        )

        result["replayed"] = False

        save_operation(
            conn,
            user_id,
            operation_key,
            operation_type,
            request_hash,
            result,
        )

        conn.commit()

        return result

    except WorkoutConflictError as error:

        conn.rollback()

        raise services.ConflictError(
            str(error)
        ) from None

    except sqlite3.IntegrityError as error:

        conn.rollback()

        raise services.translate_integrity_error(
            error
        ) from None

    except ValueError as error:

        conn.rollback()

        raise services.InvalidDataError(
            str(error)
        ) from None

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


# ============================================================
# Shared field validation
# ============================================================

def check_allowed_fields(
    data: dict,
    allowed_fields: set,
) -> None:

    if not isinstance(data, dict) or not data:

        raise services.InvalidDataError(
            "No data provided"
        )

    invalid_fields = set(data) - allowed_fields

    if invalid_fields:

        raise services.InvalidDataError(
            f"Unsupported fields: {sorted(invalid_fields)}"
        )


# ============================================================
# User profile
# ============================================================

def update_profile(
    user_id: int,
    operation_key: str,
    data: dict,
) -> dict:

    check_allowed_fields(
        data,
        PROFILE_FIELDS,
    )

    payload = services.validate_payload(
        "users",
        data,
        update=True,
    )

    validate_fields(
        "users",
        payload,
    )

    def action(conn, user):

        assignments = ", ".join(
            f"{field} = ?"
            for field in payload
        )

        conn.execute(
            f"""
            UPDATE users
            SET {assignments}
            WHERE id = ?
            """,
            tuple(payload.values()) + (
                user_id,
            ),
        )

        updated = conn.execute(
            """
            SELECT *
            FROM users
            WHERE id = ?
            """,
            (user_id,),
        ).fetchone()

        return {
            "profile": {
                field: updated[field]
                for field in PROFILE_FIELDS
            }
        }

    return run_operation(
        user_id,
        operation_key,
        "agent_profile_update",
        payload,
        action,
    )


# ============================================================
# Body weight
# ============================================================

def record_body_weight(
    user_id: int,
    operation_key: str,
    data: dict,
) -> dict:

    payload = services.validate_payload(
        "body_metrics",
        data,
    )

    def action(conn, user):

        conn.execute(
            """
            INSERT INTO body_metrics (
                user_id,
                date,
                weight_kg
            )
            VALUES (?, ?, ?)

            ON CONFLICT(user_id, date)
            DO UPDATE SET
                weight_kg = excluded.weight_kg
            """,
            (
                user_id,
                payload["date"],
                payload["weight_kg"],
            ),
        )

        record = conn.execute(
            """
            SELECT *
            FROM body_metrics
            WHERE user_id = ? AND date = ?
            """,
            (
                user_id,
                payload["date"],
            ),
        ).fetchone()

        return {
            "record": dict(record)
        }

    return run_operation(
        user_id,
        operation_key,
        "agent_body_weight",
        payload,
        action,
    )


# ============================================================
# Sleep, fatigue and recovery
# ============================================================

def record_daily_status(
    user_id: int,
    operation_key: str,
    data: dict,
) -> dict:

    payload = services.validate_payload(
        "daily_status",
        data,
    )

    changes = {
        field: value
        for field, value in payload.items()
        if field != "date"
    }

    check_allowed_fields(
        changes,
        DAILY_STATUS_FIELDS,
    )

    def action(conn, user):

        existing = conn.execute(
            """
            SELECT *
            FROM daily_status
            WHERE user_id = ? AND date = ?
            """,
            (
                user_id,
                payload["date"],
            ),
        ).fetchone()

        if existing is None:

            insertion = {
                "user_id": user_id,
                "date": payload["date"],
                **changes,
            }

            validate_fields(
                "daily_status",
                insertion,
            )

            columns = ", ".join(
                insertion.keys()
            )

            placeholders = ", ".join(
                ["?"] * len(insertion)
            )

            conn.execute(
                f"""
                INSERT INTO daily_status (
                    {columns}
                )
                VALUES ({placeholders})
                """,
                tuple(insertion.values()),
            )

        else:

            assignments = ", ".join(
                f"{field} = ?"
                for field in changes
            )

            conn.execute(
                f"""
                UPDATE daily_status
                SET {assignments}
                WHERE user_id = ? AND date = ?
                """,
                tuple(changes.values()) + (
                    user_id,
                    payload["date"],
                ),
            )

        record = conn.execute(
            """
            SELECT *
            FROM daily_status
            WHERE user_id = ? AND date = ?
            """,
            (
                user_id,
                payload["date"],
            ),
        ).fetchone()

        return {
            "record": dict(record)
        }

    return run_operation(
        user_id,
        operation_key,
        "agent_daily_status",
        payload,
        action,
    )


# ============================================================
# Meal recording
# ============================================================

def record_meal(
    user_id: int,
    operation_key: str,
    data: dict,
) -> dict:

    check_allowed_fields(
        data,
        MEAL_FIELDS,
    )

    payload = services.validate_payload(
        "meals",
        data,
    )

    if not payload.get("description"):

        raise services.InvalidDataError(
            "A meal description is required"
        )

    payload["source"] = "text"

    def action(conn, user):

        normalized = meal_operations.normalize_meal_data(
            payload,
            user["timezone"],
        )

        nutrition = assess_nutrition(normalized)

        insertion = {
            "user_id": user_id,
            **normalized,
        }

        validate_fields(
            "meals",
            insertion,
        )

        columns = ", ".join(
            insertion.keys()
        )

        placeholders = ", ".join(
            ["?"] * len(insertion)
        )

        cursor = conn.execute(
            f"""
            INSERT INTO meals (
                {columns}
            )
            VALUES ({placeholders})
            """,
            tuple(insertion.values()),
        )

        record = conn.execute(
            """
            SELECT *
            FROM meals
            WHERE id = ? AND user_id = ?
            """,
            (
                cursor.lastrowid,
                user_id,
            ),
        ).fetchone()

        return {
            "record": dict(record),
            "nutrition_consistency": nutrition,
        }

    return run_operation(
        user_id,
        operation_key,
        "agent_meal_create",
        payload,
        action,
    )


# ============================================================
# Meal correction
# ============================================================

def correct_meal(
    user_id: int,
    operation_key: str,
    meal_id: int,
    data: dict,
) -> dict:

    if type(meal_id) is not int or meal_id <= 0:

        raise services.InvalidDataError(
            "Invalid meal ID"
        )

    check_allowed_fields(
        data,
        MEAL_FIELDS,
    )

    payload = services.validate_payload(
        "meals",
        data,
        update=True,
    )

    validate_fields(
        "meals",
        payload,
    )

    def action(conn, user):

        existing = conn.execute(
            """
            SELECT *
            FROM meals
            WHERE id = ? AND user_id = ?
            """,
            (
                meal_id,
                user_id,
            ),
        ).fetchone()

        if existing is None:

            raise services.NotFoundError(
                "Meal not found"
            )

        normalized = meal_operations.normalize_meal_data(
            payload,
            user["timezone"],
            existing=dict(existing),
        )

        nutrition = assess_nutrition({
            **dict(existing),
            **normalized,
        })

        validate_fields(
            "meals",
            normalized,
        )

        assignments = ", ".join(
            f"{field} = ?"
            for field in normalized
        )

        conn.execute(
            f"""
            UPDATE meals
            SET {assignments}
            WHERE id = ? AND user_id = ?
            """,
            tuple(normalized.values()) + (
                meal_id,
                user_id,
            ),
        )

        record = conn.execute(
            """
            SELECT *
            FROM meals
            WHERE id = ? AND user_id = ?
            """,
            (
                meal_id,
                user_id,
            ),
        ).fetchone()

        return {
            "record": dict(record),
            "nutrition_consistency": nutrition,
        }

    return run_operation(
        user_id,
        operation_key,
        "agent_meal_correction",
        {
            "meal_id": meal_id,
            "changes": payload,
        },
        action,
    )