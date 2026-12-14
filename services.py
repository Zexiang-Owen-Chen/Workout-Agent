import sqlite3

from pydantic import ValidationError

import crud
import database

from resources import resolve_resource, validate_fields
from schemas import CREATE_SCHEMAS, UPDATE_SCHEMAS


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


def validate_payload(
    resource: str,
    data: dict,
    update: bool = False
) -> dict:

    check_resource(resource)

    schemas = UPDATE_SCHEMAS if update else CREATE_SCHEMAS
    schema = schemas[resource]

    try:
        model = schema.model_validate(data)

        return model.model_dump(exclude_unset=True)

    except ValidationError as error:
        details = []

        for item in error.errors():
            field = ".".join(str(part) for part in item["loc"])
            message = item["msg"]
            details.append(f"{field}: {message}")

        raise InvalidDataError("; ".join(details)) from None


def translate_integrity_error(
    error: sqlite3.IntegrityError
) -> ServiceError:

    message = str(error)

    if "UNIQUE constraint failed" in message:
        return ConflictError("Record already exists")

    if "FOREIGN KEY constraint failed" in message:
        return ConflictError("Invalid or referenced related record")

    return InvalidDataError("Data violates database constraints")


# ============================================================
# User registration
# ============================================================

def register_user(data: dict) -> dict:
    payload = validate_payload("users", data)

    try:
        return crud.create_record("users", payload)

    except sqlite3.IntegrityError as error:
        raise translate_integrity_error(error) from None


# ============================================================
# User profile
# ============================================================

def get_user_profile(user_id: int) -> dict:
    check_user(user_id)

    record = crud.get_owned_record(
        "users",
        user_id,
        user_id
    )

    if record is None:
        raise NotFoundError("User not found")

    return record


def update_user_profile(user_id: int, data: dict) -> dict:
    return update_user_record(
        "users",
        user_id,
        user_id,
        data
    )


# ============================================================
# Read operations
# ============================================================

def get_user_record(
    resource: str,
    record_id: int,
    user_id: int
) -> dict:

    check_resource(resource)
    check_user(user_id)

    record = crud.get_owned_record(
        resource,
        record_id,
        user_id
    )

    if record is None:
        raise NotFoundError("Record not found")

    return record


def list_user_records(
    resource: str,
    user_id: int,
    limit: int = 100,
    offset: int = 0
) -> list[dict]:

    check_resource(resource)
    check_user(user_id)

    try:
        return crud.list_owned_records(
            resource,
            user_id,
            limit,
            offset
        )

    except ValueError as error:
        raise InvalidDataError(str(error)) from None


# ============================================================
# Create operations
# ============================================================

def create_user_record(
    resource: str,
    user_id: int,
    data: dict
) -> dict:

    check_resource(resource)
    check_user(user_id)

    if resource in {"users", "exercises"}:
        raise PermissionDeniedError(
            "Resource requires a dedicated creation operation"
        )

    payload = validate_payload(resource, data)

    if resource in crud.DIRECT_USER_RESOURCES:
        payload["user_id"] = user_id

    validate_fields(resource, payload)

    table = resolve_resource(resource)
    conn = database.get_connection()

    try:
        conn.execute("BEGIN IMMEDIATE")

        user = conn.execute(
            "SELECT id FROM users WHERE id = ?",
            (user_id,)
        ).fetchone()

        if user is None:
            raise NotFoundError("User not found")

        if resource == "workout_sets":
            session = conn.execute(
                """
                SELECT id FROM workout_sessions
                WHERE id = ? AND user_id = ?
                """,
                (payload["session_id"], user_id)
            ).fetchone()

            if session is None:
                raise NotFoundError("Workout session not found")

        columns = ", ".join(payload.keys())
        placeholders = ", ".join(["?"] * len(payload))
        values = tuple(payload.values())

        cursor = conn.execute(
            f"""
            INSERT INTO {table} ({columns})
            VALUES ({placeholders})
            """,
            values
        )

        row = conn.execute(
            f"SELECT * FROM {table} WHERE id = ?",
            (cursor.lastrowid,)
        ).fetchone()

        result = dict(row)

        conn.commit()
        return result

    except sqlite3.IntegrityError as error:
        conn.rollback()
        raise translate_integrity_error(error) from None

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
    data: dict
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
        update=True
    )

    try:
        record = crud.update_owned_record(
            resource,
            record_id,
            user_id,
            payload
        )

        if record is None:
            raise NotFoundError("Record not found")

        return record

    except sqlite3.IntegrityError as error:
        raise translate_integrity_error(error) from None

    except ValueError as error:
        raise InvalidDataError(str(error)) from None


# ============================================================
# Delete operations
# ============================================================

def delete_user_record(
    resource: str,
    record_id: int,
    user_id: int
) -> dict:

    check_resource(resource)
    check_user(user_id)

    if resource in {"users", "exercises", "messages"}:
        raise PermissionDeniedError(
            "Resource cannot be deleted through this operation"
        )

    try:
        deleted = crud.delete_owned_record(
            resource,
            record_id,
            user_id
        )

        if not deleted:
            raise NotFoundError("Record not found")

        return {
            "deleted": True,
            "resource": resource,
            "id": record_id
        }

    except sqlite3.IntegrityError as error:
        raise translate_integrity_error(error) from None


# ============================================================
# Shared exercise catalogue
# ============================================================

def get_or_create_exercise(name: str) -> dict:
    payload = validate_payload(
        "exercises",
        {"name": name}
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
            SELECT * FROM exercises
            WHERE name = ? COLLATE NOCASE
            """,
            (payload["name"],)
        ).fetchone()

        result = dict(row)

        conn.commit()
        return result

    except sqlite3.IntegrityError as error:
        conn.rollback()
        raise translate_integrity_error(error) from None

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# ============================================================
# User identity lookup
# ============================================================

def find_user_by_phone(phone: str) -> dict | None:
    if not isinstance(phone, str) or not phone.strip():
        raise InvalidDataError("Invalid phone number")

    conn = database.get_connection()

    try:
        row = conn.execute(
            "SELECT * FROM users WHERE phone = ?",
            (phone.strip(),)
        ).fetchone()

        return dict(row) if row is not None else None

    finally:
        conn.close()


# ============================================================
# Conversation history
# ============================================================

def get_conversation_history(
    user_id: int,
    limit: int = 50
) -> list[dict]:

    check_user(user_id)

    if not 1 <= limit <= 100:
        raise InvalidDataError("Limit must be between 1 and 100")

    conn = database.get_connection()

    try:
        rows = conn.execute(
            """
            SELECT * FROM messages
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (user_id, limit)
        ).fetchall()

        return [dict(row) for row in reversed(rows)]

    finally:
        conn.close()