import database
from resources import resolve_resource, validate_fields

DIRECT_USER_RESOURCES = {
    "body_metrics",
    "daily_status",
    "meals",
    "workout_sessions",
    "messages"
}


def build_scope(resource: str, user_id: int) -> tuple[str, tuple]:
    resolve_resource(resource)

    if type(user_id) is not int or user_id <= 0:
        raise ValueError("Invalid user ID")

    if resource == "users":
        return "id = ?", (user_id,)

    if resource in DIRECT_USER_RESOURCES:
        return "user_id = ?", (user_id,)

    if resource == "workout_sets":
        return (
            "session_id IN ("
            "SELECT id FROM workout_sessions WHERE user_id = ?"
            ")",
            (user_id,)
        )

    if resource == "exercises":
        return "1 = 1", ()

    raise ValueError("Unsupported resource")

def get_record(resource: str, record_id: int) -> dict | None:
    table = resolve_resource(resource)
    conn = database.get_connection()

    try:
        row = conn.execute(
            f"SELECT * FROM {table} WHERE id = ?",
            (record_id,)
        ).fetchone()

        return dict(row) if row is not None else None

    finally:
        conn.close()

def create_record(resource: str, data: dict) -> dict:
    table = resolve_resource(resource)
    validate_fields(resource, data)

    if not data:
        raise ValueError("No data provided")

    columns = ", ".join(data.keys())
    placeholders = ", ".join(["?"] * len(data))
    values = tuple(data.values())

    conn = database.get_connection()

    try:
        cursor = conn.execute(
            f"INSERT INTO {table} ({columns}) VALUES ({placeholders})",
            values
        )

        row = conn.execute(
            f"SELECT * FROM {table} WHERE id = ?",
            (cursor.lastrowid,)
        ).fetchone()

        result = dict(row)
        conn.commit()
        return result

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()

def list_records(
    resource: str,
    limit: int = 100,
    offset: int = 0
) -> list[dict]:

    table = resolve_resource(resource)

    if not 1 <= limit <= 100:
        raise ValueError("Limit must be between 1 and 100")

    if offset < 0:
        raise ValueError("Offset cannot be negative")

    conn = database.get_connection()

    try:
        rows = conn.execute(
            f"SELECT * FROM {table} ORDER BY id LIMIT ? OFFSET ?",
            (limit, offset)
        ).fetchall()

        return [dict(row) for row in rows]

    finally:
        conn.close()

def update_record(
    resource: str,
    record_id: int,
    data: dict
) -> dict | None:

    table = resolve_resource(resource)
    validate_fields(resource, data)

    if not data:
        raise ValueError("No data provided")

    assignments = ", ".join(
        f"{field} = ?" for field in data
    )

    values = tuple(data.values()) + (record_id,)

    conn = database.get_connection()

    try:
        cursor = conn.execute(
            f"UPDATE {table} SET {assignments} WHERE id = ?",
            values
        )

        if cursor.rowcount == 0:
            return None

        row = conn.execute(
            f"SELECT * FROM {table} WHERE id = ?",
            (record_id,)
        ).fetchone()

        result = dict(row)
        conn.commit()
        return result

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()

def delete_record(resource: str, record_id: int) -> bool:
    table = resolve_resource(resource)
    conn = database.get_connection()

    try:
        cursor = conn.execute(
            f"DELETE FROM {table} WHERE id = ?",
            (record_id,)
        )

        deleted = cursor.rowcount > 0

        conn.commit()
        return deleted

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()

def get_owned_record(
    resource: str,
    record_id: int,
    user_id: int
) -> dict | None:

    table = resolve_resource(resource)
    scope, params = build_scope(resource, user_id)

    conn = database.get_connection()

    try:
        row = conn.execute(
            f"""
            SELECT * FROM {table}
            WHERE id = ? AND ({scope})
            """,
            (record_id,) + params
        ).fetchone()

        return dict(row) if row is not None else None

    finally:
        conn.close()


def list_owned_records(
    resource: str,
    user_id: int,
    limit: int = 100,
    offset: int = 0
) -> list[dict]:

    table = resolve_resource(resource)
    scope, params = build_scope(resource, user_id)

    if not 1 <= limit <= 100:
        raise ValueError("Limit must be between 1 and 100")

    if offset < 0:
        raise ValueError("Offset cannot be negative")

    conn = database.get_connection()

    try:
        rows = conn.execute(
            f"""
            SELECT * FROM {table}
            WHERE {scope}
            ORDER BY id
            LIMIT ? OFFSET ?
            """,
            params + (limit, offset)
        ).fetchall()

        return [dict(row) for row in rows]

    finally:
        conn.close()

def update_owned_record(
    resource: str,
    record_id: int,
    user_id: int,
    data: dict
) -> dict | None:

    table = resolve_resource(resource)
    validate_fields(resource, data)

    if not data:
        raise ValueError("No data provided")

    if resource in {"exercises", "messages"}:
        raise ValueError("Resource cannot be updated by users")

    if {"user_id", "session_id"} & set(data):
        raise ValueError("Record ownership cannot be changed")

    scope, params = build_scope(resource, user_id)

    assignments = ", ".join(
        f"{field} = ?" for field in data
    )

    values = tuple(data.values()) + (record_id,) + params

    conn = database.get_connection()

    try:
        cursor = conn.execute(
            f"""
            UPDATE {table}
            SET {assignments}
            WHERE id = ? AND ({scope})
            """,
            values
        )

        if cursor.rowcount == 0:
            conn.rollback()
            return None

        row = conn.execute(
            f"""
            SELECT * FROM {table}
            WHERE id = ? AND ({scope})
            """,
            (record_id,) + params
        ).fetchone()

        result = dict(row)

        conn.commit()
        return result

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()

def delete_owned_record(
    resource: str,
    record_id: int,
    user_id: int
) -> bool:

    table = resolve_resource(resource)

    if resource in {"exercises", "messages", "users"}:
        raise ValueError("Resource cannot be deleted through this operation")

    scope, params = build_scope(resource, user_id)

    conn = database.get_connection()

    try:
        cursor = conn.execute(
            f"""
            DELETE FROM {table}
            WHERE id = ? AND ({scope})
            """,
            (record_id,) + params
        )

        deleted = cursor.rowcount > 0

        conn.commit()
        return deleted

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()