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