RESOURCES = {
    "users": "users",
    "body_metrics": "body_metrics",
    "daily_status": "daily_status",
    "meals": "meals",
    "exercises": "exercises",
    "workout_sessions": "workout_sessions",
    "workout_sets": "workout_sets",
    "messages": "messages"
}


def resolve_resource(resource: str) -> str:
    if resource not in RESOURCES:
        raise ValueError(f"Unknown resource: {resource}")

    return RESOURCES[resource]


WRITABLE_FIELDS = {
    "users": {
        "name", "date_of_birth", "gender", "height_cm",
        "goal", "phone", "handle", "timezone", "onboarding_step"
    },
    "body_metrics": {
        "user_id", "date", "weight_kg"
    },
    "daily_status": {
        "user_id", "date", "sleep_hours",
        "fatigue", "recovery", "notes"
    },
    "meals": {
    "user_id",
    "logged_at",
    "consumed_date",
    "consumed_at",
    "date_basis",
    "description",
    "calories",
    "protein",
    "carbs",
    "fat",
    "source",
    "image_url",
    "confidence"
    },
    "exercises": {
        "name"
    },
    "workout_sessions": {
        "user_id", "date", "started_at", "ended_at",
        "session_rpe", "notes"
    },
    "workout_sets": {
        "session_id", "exercise_id", "set_number",
        "weight_kg", "reps", "rpe"
    },
    "messages": {
        "user_id", "channel", "role",
        "content", "external_id"
    }
}


def validate_fields(resource: str, data: dict) -> None:
    resolve_resource(resource)

    invalid_fields = set(data) - WRITABLE_FIELDS[resource]

    if invalid_fields:
        raise ValueError(f"Invalid fields: {invalid_fields}")