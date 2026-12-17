from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from schemas import (
    validate_date,
    validate_timestamp,
)


CONFIRMED_DATE_BASES = {
    "user_reported",
    "context_resolved",
}


def utc_now() -> str:
    return datetime.now(
        timezone.utc
    ).strftime("%Y-%m-%dT%H:%M:%SZ")


def timestamp_to_local_date(
    timestamp: str,
    user_timezone: str,
) -> str:

    validate_timestamp(timestamp)

    value = datetime.strptime(
        timestamp,
        "%Y-%m-%dT%H:%M:%SZ",
    ).replace(
        tzinfo=timezone.utc
    )

    return value.astimezone(
        ZoneInfo(user_timezone)
    ).date().isoformat()


def validate_consumption_time(
    consumed_date: str,
    consumed_at: str | None,
    user_timezone: str,
    reference_time: str,
) -> None:

    validate_date(consumed_date)
    validate_timestamp(reference_time)

    local_today = timestamp_to_local_date(
        reference_time,
        user_timezone,
    )

    if consumed_date > local_today:
        raise ValueError(
            "Future meals cannot be recorded as consumed"
        )

    if consumed_at is not None:

        validate_timestamp(consumed_at)

        if consumed_at > reference_time:
            raise ValueError(
                "Consumption time cannot be in the future"
            )

        resolved_date = timestamp_to_local_date(
            consumed_at,
            user_timezone,
        )

        if resolved_date != consumed_date:
            raise ValueError(
                "Consumption date and timestamp disagree"
            )


def normalize_new_meal(
    data: dict,
    user_timezone: str,
    reference_time: str,
) -> dict:

    payload = dict(data)

    supplied_logged_at = payload.get("logged_at")
    consumed_date = payload.get("consumed_date")
    consumed_at = payload.get("consumed_at")
    date_basis = payload.get("date_basis")

    if consumed_at is not None:

        resolved_date = timestamp_to_local_date(
            consumed_at,
            user_timezone,
        )

        if (
            consumed_date is not None
            and consumed_date != resolved_date
        ):
            raise ValueError(
                "Consumption date and timestamp disagree"
            )

        consumed_date = resolved_date

    if consumed_date is not None:

        validate_date(consumed_date)

        if date_basis is None:
            date_basis = "user_reported"

        if date_basis not in CONFIRMED_DATE_BASES:
            raise ValueError(
                "Invalid date basis for a new meal"
            )

    elif supplied_logged_at is not None:

        # Compatibility with existing API clients.

        consumed_date = timestamp_to_local_date(
            supplied_logged_at,
            user_timezone,
        )

        date_basis = "legacy_inferred"

    else:

        raise ValueError(
            "Unable to determine consumption date"
        )

    validate_consumption_time(
        consumed_date,
        consumed_at,
        user_timezone,
        reference_time,
    )

    payload["logged_at"] = (
        supplied_logged_at or reference_time
    )

    payload["consumed_date"] = consumed_date
    payload["consumed_at"] = consumed_at
    payload["date_basis"] = date_basis

    return payload


def normalize_meal_correction(
    data: dict,
    user_timezone: str,
    existing: dict,
    reference_time: str,
) -> dict:

    payload = dict(data)

    if "logged_at" in payload:

        if payload["logged_at"] != existing["logged_at"]:
            raise ValueError(
                "Original recording time cannot be changed"
            )

    temporal_fields = {
        "consumed_date",
        "consumed_at",
    }

    temporal_change = bool(
        temporal_fields & set(payload)
    )

    if not temporal_change:

        if "date_basis" in payload:
            raise ValueError(
                "Date basis cannot be changed independently"
            )

        return payload

    consumed_date = payload.get(
        "consumed_date",
        existing.get("consumed_date"),
    )

    consumed_at = payload.get(
        "consumed_at",
        existing.get("consumed_at"),
    )

    if consumed_at is not None:

        resolved_date = timestamp_to_local_date(
            consumed_at,
            user_timezone,
        )

        if "consumed_date" in payload:

            if consumed_date != resolved_date:

                if "consumed_at" in payload:
                    raise ValueError(
                        "Consumption date and timestamp disagree"
                    )

                # A corrected date invalidates the old
                # timestamp unless a new time is supplied.

                consumed_at = None

        elif "consumed_at" in payload:

            consumed_date = resolved_date

    if consumed_date is None:
        raise ValueError(
            "Consumption date is required"
        )

    date_basis = payload.get(
        "date_basis",
        "user_reported",
    )

    if date_basis not in CONFIRMED_DATE_BASES:
        raise ValueError(
            "Invalid date basis for meal correction"
        )

    validate_consumption_time(
        consumed_date,
        consumed_at,
        user_timezone,
        reference_time,
    )

    payload["consumed_date"] = consumed_date
    payload["consumed_at"] = consumed_at
    payload["date_basis"] = date_basis

    return payload


def normalize_meal_data(
    data: dict,
    user_timezone: str,
    existing: dict | None = None,
    reference_time: str | None = None,
) -> dict:

    reference_time = reference_time or utc_now()

    validate_timestamp(reference_time)

    if existing is None:

        return normalize_new_meal(
            data,
            user_timezone,
            reference_time,
        )

    return normalize_meal_correction(
        data,
        user_timezone,
        existing,
        reference_time,
    )