from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import database

from resources import resolve_resource, validate_fields
from schemas import RecordFilters


DIRECT_USER_RESOURCES = {
    "body_metrics",
    "daily_status",
    "meals",
    "workout_sessions",
    "messages",
}


DATE_COLUMNS = {
    "body_metrics": "r.date",
    "daily_status": "r.date",
    "meals": "r.consumed_date",
    "workout_sessions": "r.date",
    "workout_sets": "s.date",
}


TIMESTAMP_COLUMNS = {
    "messages": "r.created_at",
}


# ============================================================
# Ownership and validation
# ============================================================

def build_scope(
    resource: str,
    user_id: int,
) -> tuple[str, tuple]:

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
            (user_id,),
        )

    if resource == "exercises":

        return "1 = 1", ()

    raise ValueError("Unsupported resource")


def validate_pagination(
    limit: int,
    offset: int,
):

    if type(limit) is not int or not 1 <= limit <= 100:

        raise ValueError(
            "Limit must be between 1 and 100"
        )

    if type(offset) is not int or offset < 0:

        raise ValueError(
            "Offset cannot be negative"
        )


def local_date_boundary(
    value: str,
    user_timezone: str,
    next_day: bool = False,
) -> str:

    day = date.fromisoformat(value)

    if next_day:

        day += timedelta(days=1)

    local_time = datetime.combine(
        day,
        time.min,
        tzinfo=ZoneInfo(user_timezone),
    )

    return local_time.astimezone(
        timezone.utc
    ).strftime("%Y-%m-%dT%H:%M:%SZ")


# ============================================================
# Basic CRUD operations
# ============================================================

def get_record(
    resource: str,
    record_id: int,
) -> dict | None:

    table = resolve_resource(resource)

    conn = database.get_connection()

    try:

        row = conn.execute(
            f"""
            SELECT *
            FROM {table}
            WHERE id = ?
            """,
            (record_id,),
        ).fetchone()

        return (
            dict(row)
            if row is not None
            else None
        )

    finally:

        conn.close()


def create_record(
    resource: str,
    data: dict,
) -> dict:

    table = resolve_resource(resource)

    validate_fields(
        resource,
        data,
    )

    if not data:

        raise ValueError("No data provided")

    columns = ", ".join(data.keys())

    placeholders = ", ".join(
        ["?"] * len(data)
    )

    values = tuple(data.values())

    conn = database.get_connection()

    try:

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
            (cursor.lastrowid,),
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
    offset: int = 0,
) -> list[dict]:

    table = resolve_resource(resource)

    validate_pagination(
        limit,
        offset,
    )

    conn = database.get_connection()

    try:

        rows = conn.execute(
            f"""
            SELECT *
            FROM {table}
            ORDER BY id
            LIMIT ? OFFSET ?
            """,
            (
                limit,
                offset,
            ),
        ).fetchall()

        return [
            dict(row)
            for row in rows
        ]

    finally:

        conn.close()


def update_record(
    resource: str,
    record_id: int,
    data: dict,
) -> dict | None:

    table = resolve_resource(resource)

    validate_fields(
        resource,
        data,
    )

    if not data:

        raise ValueError("No data provided")

    assignments = ", ".join(
        f"{field} = ?"
        for field in data
    )

    values = (
        tuple(data.values())
        + (record_id,)
    )

    conn = database.get_connection()

    try:

        cursor = conn.execute(
            f"""
            UPDATE {table}
            SET {assignments}
            WHERE id = ?
            """,
            values,
        )

        if cursor.rowcount == 0:

            conn.rollback()

            return None

        row = conn.execute(
            f"""
            SELECT *
            FROM {table}
            WHERE id = ?
            """,
            (record_id,),
        ).fetchone()

        result = dict(row)

        conn.commit()

        return result

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


def delete_record(
    resource: str,
    record_id: int,
) -> bool:

    table = resolve_resource(resource)

    conn = database.get_connection()

    try:

        cursor = conn.execute(
            f"""
            DELETE FROM {table}
            WHERE id = ?
            """,
            (record_id,),
        )

        deleted = cursor.rowcount > 0

        conn.commit()

        return deleted

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


# ============================================================
# User-owned records
# ============================================================

def get_owned_record(
    resource: str,
    record_id: int,
    user_id: int,
) -> dict | None:

    table = resolve_resource(resource)

    scope, params = build_scope(
        resource,
        user_id,
    )

    conn = database.get_connection()

    try:

        row = conn.execute(
            f"""
            SELECT *
            FROM {table}
            WHERE id = ? AND ({scope})
            """,
            (record_id,) + params,
        ).fetchone()

        return (
            dict(row)
            if row is not None
            else None
        )

    finally:

        conn.close()


# ============================================================
# Filtered and ordered queries
# ============================================================

def build_order(
    resource: str,
    order: str,
) -> str:

    if order not in {"asc", "desc"}:

        raise ValueError("Invalid sort order")

    direction = order.upper()

    if resource in {
        "body_metrics",
        "daily_status",
    }:

        return (
            f"r.date {direction}, "
            f"r.id {direction}"
        )

    if resource == "meals":

        return (
            "r.consumed_date IS NULL ASC, "
            f"r.consumed_date {direction}, "
            "r.consumed_at IS NULL ASC, "
            f"r.consumed_at {direction}, "
            f"r.logged_at {direction}, "
            f"r.id {direction}"
        )

    if resource == "messages":

        return (
            f"r.created_at {direction}, "
            f"r.id {direction}"
        )

    if resource == "workout_sessions":

        return (
            "r.date IS NULL ASC, "
            f"r.date {direction}, "
            f"COALESCE(r.started_at, r.ended_at) {direction}, "
            f"r.id {direction}"
        )

    if resource == "workout_sets":

        return (
            "s.date IS NULL ASC, "
            f"s.date {direction}, "
            f"COALESCE(s.started_at, s.ended_at) {direction}, "
            f"s.id {direction}, "
            "r.set_number ASC, "
            "r.id ASC"
        )

    return "r.id ASC"


def list_owned_records(
    resource: str,
    user_id: int,
    limit: int = 100,
    offset: int = 0,
    filters: RecordFilters | dict | None = None,
) -> list[dict]:

    table = resolve_resource(resource)

    build_scope(
        resource,
        user_id,
    )

    validate_pagination(
        limit,
        offset,
    )

    if filters is None:

        filters = RecordFilters()

    elif isinstance(filters, dict):

        filters = RecordFilters.model_validate(
            filters
        )

    elif not isinstance(filters, RecordFilters):

        raise ValueError("Invalid record filters")

    conditions = []

    params = []

    from_clause = f"{table} AS r"

    # --------------------------------------------------------
    # Ownership restrictions
    # --------------------------------------------------------

    if resource == "users":

        conditions.append("r.id = ?")

        params.append(user_id)

    elif resource in DIRECT_USER_RESOURCES:

        conditions.append("r.user_id = ?")

        params.append(user_id)

    elif resource == "workout_sets":

        from_clause += """
            JOIN workout_sessions AS s
                ON s.id = r.session_id
        """

        conditions.append("s.user_id = ?")

        params.append(user_id)

    elif resource == "exercises":

        conditions.append("1 = 1")

    else:

        raise ValueError("Unsupported resource")

    conn = database.get_connection()

    try:

        user = conn.execute(
            """
            SELECT timezone
            FROM users
            WHERE id = ?
            """,
            (user_id,),
        ).fetchone()

        if user is None:

            raise ValueError("User not found")

        user_timezone = user["timezone"]

        # ----------------------------------------------------
        # Date-range filters
        # ----------------------------------------------------

        if (
            filters.since is not None
            or filters.until is not None
        ):

            if resource in DATE_COLUMNS:

                column = DATE_COLUMNS[resource]

                if filters.since is not None:

                    conditions.append(
                        f"{column} >= ?"
                    )

                    params.append(
                        filters.since
                    )

                if filters.until is not None:

                    conditions.append(
                        f"{column} <= ?"
                    )

                    params.append(
                        filters.until
                    )

            elif resource in TIMESTAMP_COLUMNS:

                column = TIMESTAMP_COLUMNS[
                    resource
                ]

                if filters.since is not None:

                    conditions.append(
                        f"{column} >= ?"
                    )

                    params.append(
                        local_date_boundary(
                            filters.since,
                            user_timezone,
                        )
                    )

                if filters.until is not None:

                    conditions.append(
                        f"{column} < ?"
                    )

                    params.append(
                        local_date_boundary(
                            filters.until,
                            user_timezone,
                            next_day=True,
                        )
                    )

            else:

                raise ValueError(
                    "Date filters are not supported "
                    "for this resource"
                )

        # ----------------------------------------------------
        # Session filter
        # ----------------------------------------------------

        if filters.session_id is not None:

            if resource == "workout_sets":

                conditions.append(
                    "r.session_id = ?"
                )

            elif resource == "workout_sessions":

                conditions.append(
                    "r.id = ?"
                )

            else:

                raise ValueError(
                    "Session filter is not supported "
                    "for this resource"
                )

            params.append(
                filters.session_id
            )

        # ----------------------------------------------------
        # Exercise filter
        # ----------------------------------------------------

        if filters.exercise_id is not None:

            if resource == "workout_sets":

                conditions.append(
                    "r.exercise_id = ?"
                )

            elif resource == "workout_sessions":

                conditions.append("""
                    EXISTS (
                        SELECT 1
                        FROM workout_sets AS ws
                        WHERE ws.session_id = r.id
                            AND ws.exercise_id = ?
                    )
                """)

            else:

                raise ValueError(
                    "Exercise filter is not supported "
                    "for this resource"
                )

            params.append(
                filters.exercise_id
            )

        # ----------------------------------------------------
        # Execute final query
        # ----------------------------------------------------

        where_clause = " AND ".join(
            conditions
        )

        order_clause = build_order(
            resource,
            filters.order,
        )

        rows = conn.execute(
            f"""
            SELECT r.*
            FROM {from_clause}
            WHERE {where_clause}
            ORDER BY {order_clause}
            LIMIT ? OFFSET ?
            """,
            tuple(params) + (
                limit,
                offset,
            ),
        ).fetchall()

        return [
            dict(row)
            for row in rows
        ]

    finally:

        conn.close()


# ============================================================
# Owned update and delete operations
# ============================================================

def update_owned_record(
    resource: str,
    record_id: int,
    user_id: int,
    data: dict,
) -> dict | None:

    table = resolve_resource(resource)

    validate_fields(
        resource,
        data,
    )

    if not data:

        raise ValueError("No data provided")

    if resource in {
        "exercises",
        "messages",
    }:

        raise ValueError(
            "Resource cannot be updated by users"
        )

    if {"user_id", "session_id"} & set(data):

        raise ValueError(
            "Record ownership cannot be changed"
        )

    scope, params = build_scope(
        resource,
        user_id,
    )

    assignments = ", ".join(
        f"{field} = ?"
        for field in data
    )

    values = (
        tuple(data.values())
        + (record_id,)
        + params
    )

    conn = database.get_connection()

    try:

        cursor = conn.execute(
            f"""
            UPDATE {table}
            SET {assignments}
            WHERE id = ? AND ({scope})
            """,
            values,
        )

        if cursor.rowcount == 0:

            conn.rollback()

            return None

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

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()


def delete_owned_record(
    resource: str,
    record_id: int,
    user_id: int,
) -> bool:

    table = resolve_resource(resource)

    if resource in {
        "exercises",
        "messages",
        "users",
    }:

        raise ValueError(
            "Resource cannot be deleted "
            "through this operation"
        )

    scope, params = build_scope(
        resource,
        user_id,
    )

    conn = database.get_connection()

    try:

        cursor = conn.execute(
            f"""
            DELETE FROM {table}
            WHERE id = ? AND ({scope})
            """,
            (record_id,) + params,
        )

        deleted = cursor.rowcount > 0

        conn.commit()

        return deleted

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()