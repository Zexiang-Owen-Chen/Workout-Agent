import pytest

from fastapi.testclient import TestClient

import database
from main import app


TEST_API_KEY = "test-only-key-abcdefghijklmnopqrstuvwxyz"

HEADERS = {
    "X-API-Key": TEST_API_KEY
}


# ============================================================
# Test environment
# ============================================================

@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "test.db"

    monkeypatch.setattr(database, "DB_NAME", str(db_path))
    monkeypatch.setenv("WORKOUT_API_KEY", TEST_API_KEY)

    with TestClient(app) as test_client:
        yield test_client


def create_user(client, name="Test User", **fields):
    response = client.post(
        "/api/users",
        headers=HEADERS,
        json={
            "name": name,
            **fields
        }
    )

    assert response.status_code == 201, response.text

    return response.json()


def records_url(user_id, resource):
    return f"/api/users/{user_id}/records/{resource}"


def create_record(client, user_id, resource, data):
    response = client.post(
        records_url(user_id, resource),
        headers=HEADERS,
        json=data
    )

    assert response.status_code == 201, response.text

    return response.json()


# ============================================================
# Application and authentication
# ============================================================

def test_home(client):
    response = client.get("/")

    assert response.status_code == 200


def test_health(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_missing_api_key(client):
    response = client.post(
        "/api/users",
        json={"name": "Unauthorized User"}
    )

    assert response.status_code == 401


def test_invalid_api_key(client):
    response = client.post(
        "/api/users",
        headers={"X-API-Key": "wrong-key"},
        json={"name": "Unauthorized User"}
    )

    assert response.status_code == 401


# ============================================================
# Users
# ============================================================

def test_create_user(client):
    user = create_user(
        client,
        name="Owen",
        height_cm=168,
        goal="Build muscle"
    )

    assert user["name"] == "Owen"
    assert user["height_cm"] == 168
    assert user["timezone"] == "Europe/London"


def test_get_user(client):
    user = create_user(client)

    response = client.get(
        f"/api/users/{user['id']}",
        headers=HEADERS
    )

    assert response.status_code == 200
    assert response.json()["id"] == user["id"]


def test_update_user(client):
    user = create_user(client)

    response = client.patch(
        f"/api/users/{user['id']}",
        headers=HEADERS,
        json={
            "height_cm": 180,
            "goal": "Lose fat"
        }
    )

    assert response.status_code == 200
    assert response.json()["height_cm"] == 180
    assert response.json()["goal"] == "Lose fat"


def test_unknown_user(client):
    response = client.get(
        "/api/users/999999",
        headers=HEADERS
    )

    assert response.status_code == 404


def test_duplicate_phone(client):
    create_user(
        client,
        phone="+447700900001"
    )

    response = client.post(
        "/api/users",
        headers=HEADERS,
        json={
            "name": "Another User",
            "phone": "+447700900001"
        }
    )

    assert response.status_code == 409


def test_phone_lookup(client):
    user = create_user(
        client,
        phone="+447700900002"
    )

    response = client.post(
        "/api/identity/phone",
        headers=HEADERS,
        json={"phone": "+447700900002"}
    )

    assert response.status_code == 200
    assert response.json()["id"] == user["id"]


# ============================================================
# Input validation
# ============================================================

@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"name": ""},
        {"name": "   "},
        {"name": "Owen", "height_cm": -10},
        {"name": "Owen", "height_cm": "168"},
        {"name": "Owen", "unknown_field": True},
        {"name": "Owen", "timezone": "Invalid/Timezone"},
        {"name": "Owen", "date_of_birth": "2000-02-30"},
        {"name": "Owen", "phone": "invalid"}
    ]
)
def test_invalid_user_data(client, payload):
    response = client.post(
        "/api/users",
        headers=HEADERS,
        json=payload
    )

    assert response.status_code == 422


def test_empty_update(client):
    user = create_user(client)

    response = client.patch(
        f"/api/users/{user['id']}",
        headers=HEADERS,
        json={}
    )

    assert response.status_code == 422


def test_null_required_field(client):
    user = create_user(client)

    response = client.patch(
        f"/api/users/{user['id']}",
        headers=HEADERS,
        json={"name": None}
    )

    assert response.status_code == 422


# ============================================================
# Body metrics CRUD
# ============================================================

def test_body_metrics_crud(client):
    user = create_user(client)
    user_id = user["id"]

    record = create_record(
        client,
        user_id,
        "body_metrics",
        {
            "date": "2026-12-14",
            "weight_kg": 75
        }
    )

    assert record["user_id"] == user_id
    assert record["weight_kg"] == 75

    url = records_url(user_id, "body_metrics")
    record_url = f"{url}/{record['id']}"

    response = client.get(
        record_url,
        headers=HEADERS
    )

    assert response.status_code == 200

    response = client.patch(
        record_url,
        headers=HEADERS,
        json={"weight_kg": 74.5}
    )

    assert response.status_code == 200
    assert response.json()["weight_kg"] == 74.5

    response = client.get(
        url,
        headers=HEADERS
    )

    assert response.status_code == 200
    assert len(response.json()) == 1

    response = client.delete(
        record_url,
        headers=HEADERS
    )

    assert response.status_code == 200

    response = client.get(
        record_url,
        headers=HEADERS
    )

    assert response.status_code == 404


def test_duplicate_body_metric(client):
    user = create_user(client)

    data = {
        "date": "2026-12-14",
        "weight_kg": 75
    }

    create_record(
        client,
        user["id"],
        "body_metrics",
        data
    )

    response = client.post(
        records_url(user["id"], "body_metrics"),
        headers=HEADERS,
        json=data
    )

    assert response.status_code == 409


# ============================================================
# Daily status
# ============================================================

def test_daily_status(client):
    user = create_user(client)

    record = create_record(
        client,
        user["id"],
        "daily_status",
        {
            "date": "2026-12-14",
            "sleep_hours": 8,
            "fatigue": 3,
            "recovery": 8
        }
    )

    assert record["sleep_hours"] == 8
    assert record["fatigue"] == 3
    assert record["recovery"] == 8


def test_invalid_daily_status(client):
    user = create_user(client)

    response = client.post(
        records_url(user["id"], "daily_status"),
        headers=HEADERS,
        json={
            "date": "2026-12-14",
            "sleep_hours": 25,
            "fatigue": 11
        }
    )

    assert response.status_code == 422


# ============================================================
# Meals
# ============================================================

def test_create_meal(client):
    user = create_user(client)

    meal = create_record(
        client,
        user["id"],
        "meals",
        {
            "logged_at": "2026-12-14T12:00:00Z",
            "description": "Chicken and rice",
            "calories": 650,
            "protein": 55,
            "carbs": 70,
            "fat": 15
        }
    )

    assert meal["calories"] == 650
    assert meal["protein"] == 55
    assert meal["source"] == "text"


def test_invalid_meal(client):
    user = create_user(client)

    response = client.post(
        records_url(user["id"], "meals"),
        headers=HEADERS,
        json={
            "logged_at": "2026-12-14T12:00:00Z",
            "calories": -100
        }
    )

    assert response.status_code == 422


# ============================================================
# Exercise catalogue
# ============================================================

def test_exercise_catalogue(client):
    first = client.post(
        "/api/exercises",
        headers=HEADERS,
        json={"name": "Bench Press"}
    )

    second = client.post(
        "/api/exercises",
        headers=HEADERS,
        json={"name": "bench press"}
    )

    assert first.status_code == 200
    assert second.status_code == 200

    assert first.json()["id"] == second.json()["id"]


# ============================================================
# Workout sessions and sets
# ============================================================

def create_workout(client, user_id):
    exercise_response = client.post(
        "/api/exercises",
        headers=HEADERS,
        json={"name": "Bench Press"}
    )

    assert exercise_response.status_code == 200

    exercise = exercise_response.json()

    session = create_record(
        client,
        user_id,
        "workout_sessions",
        {
            "started_at": "2026-12-14T07:00:00Z"
        }
    )

    workout_set = create_record(
        client,
        user_id,
        "workout_sets",
        {
            "session_id": session["id"],
            "exercise_id": exercise["id"],
            "set_number": 1,
            "weight_kg": 60,
            "reps": 12,
            "rpe": 8
        }
    )

    return session, workout_set


def test_workout_creation(client):
    user = create_user(client)

    session, workout_set = create_workout(
        client,
        user["id"]
    )

    assert workout_set["session_id"] == session["id"]
    assert workout_set["weight_kg"] == 60
    assert workout_set["reps"] == 12


def test_invalid_session_time(client):
    user = create_user(client)

    response = client.post(
        records_url(user["id"], "workout_sessions"),
        headers=HEADERS,
        json={
            "started_at": "2026-12-14T08:00:00Z",
            "ended_at": "2026-12-14T07:00:00Z"
        }
    )

    assert response.status_code == 422


def test_invalid_session_time_update(client):
    user = create_user(client)

    session = create_record(
        client,
        user["id"],
        "workout_sessions",
        {
            "started_at": "2026-12-14T08:00:00Z"
        }
    )

    url = records_url(user["id"], "workout_sessions")

    response = client.patch(
        f"{url}/{session['id']}",
        headers=HEADERS,
        json={
            "ended_at": "2026-12-14T07:00:00Z"
        }
    )

    assert response.status_code == 422


def test_workout_cascade_delete(client):
    user = create_user(client)
    user_id = user["id"]

    session, workout_set = create_workout(
        client,
        user_id
    )

    sessions_url = records_url(
        user_id,
        "workout_sessions"
    )

    response = client.delete(
        f"{sessions_url}/{session['id']}",
        headers=HEADERS
    )

    assert response.status_code == 200

    sets_url = records_url(
        user_id,
        "workout_sets"
    )

    response = client.get(
        f"{sets_url}/{workout_set['id']}",
        headers=HEADERS
    )

    assert response.status_code == 404

    conn = database.get_connection()

    try:
        row = conn.execute(
            "SELECT id FROM workout_sets WHERE id = ?",
            (workout_set["id"],)
        ).fetchone()

        assert row is None

    finally:
        conn.close()


# ============================================================
# Data isolation
# ============================================================

def test_cross_user_access(client):
    first = create_user(client, "User A")
    second = create_user(client, "User B")

    meal = create_record(
        client,
        first["id"],
        "meals",
        {
            "logged_at": "2026-12-14T12:00:00Z",
            "description": "Private meal"
        }
    )

    url = records_url(second["id"], "meals")
    record_url = f"{url}/{meal['id']}"

    response = client.get(
        record_url,
        headers=HEADERS
    )

    assert response.status_code == 404

    response = client.patch(
        record_url,
        headers=HEADERS,
        json={"calories": 999}
    )

    assert response.status_code == 404

    response = client.delete(
        record_url,
        headers=HEADERS
    )

    assert response.status_code == 404

    response = client.get(
        url,
        headers=HEADERS
    )

    assert response.status_code == 200
    assert response.json() == []


def test_cross_user_workout_set(client):
    first = create_user(client, "User A")
    second = create_user(client, "User B")

    session, workout_set = create_workout(
        client,
        first["id"]
    )

    url = records_url(second["id"], "workout_sets")

    response = client.get(
        f"{url}/{workout_set['id']}",
        headers=HEADERS
    )

    assert response.status_code == 404

    response = client.post(
        url,
        headers=HEADERS,
        json={
            "session_id": session["id"],
            "exercise_id": workout_set["exercise_id"],
            "set_number": 2,
            "weight_kg": 100,
            "reps": 10
        }
    )

    assert response.status_code == 404


def test_ownership_injection(client):
    first = create_user(client, "User A")
    second = create_user(client, "User B")

    response = client.post(
        records_url(first["id"], "meals"),
        headers=HEADERS,
        json={
            "user_id": second["id"],
            "logged_at": "2026-12-14T12:00:00Z"
        }
    )

    assert response.status_code == 422


# ============================================================
# Conversation history
# ============================================================

def test_conversation_history(client):
    user = create_user(client)
    user_id = user["id"]

    create_record(
        client,
        user_id,
        "messages",
        {
            "role": "user",
            "content": "I trained chest today."
        }
    )

    create_record(
        client,
        user_id,
        "messages",
        {
            "role": "assistant",
            "content": "How many sets did you complete?"
        }
    )

    response = client.get(
        f"/api/users/{user_id}/conversation-history",
        headers=HEADERS
    )

    assert response.status_code == 200

    messages = response.json()

    assert len(messages) == 2
    assert messages[0]["role"] == "user"
    assert messages[1]["role"] == "assistant"


def test_duplicate_message(client):
    user = create_user(client)

    data = {
        "role": "user",
        "content": "Hello",
        "external_id": "message-001"
    }

    create_record(
        client,
        user["id"],
        "messages",
        data
    )

    response = client.post(
        records_url(user["id"], "messages"),
        headers=HEADERS,
        json=data
    )

    assert response.status_code == 409


# ============================================================
# Resource permissions and pagination
# ============================================================

def test_unknown_resource(client):
    user = create_user(client)

    response = client.get(
        records_url(user["id"], "unknown"),
        headers=HEADERS
    )

    assert response.status_code == 404


def test_forbidden_user_delete(client):
    user = create_user(client)

    url = records_url(user["id"], "users")

    response = client.delete(
        f"{url}/{user['id']}",
        headers=HEADERS
    )

    assert response.status_code == 403


def test_pagination(client):
    user = create_user(client)
    user_id = user["id"]

    for day in range(1, 6):
        create_record(
            client,
            user_id,
            "body_metrics",
            {
                "date": f"2026-12-{day:02d}",
                "weight_kg": 75
            }
        )

    url = records_url(user_id, "body_metrics")

    response = client.get(
        url,
        headers=HEADERS,
        params={
            "limit": 2,
            "offset": 1
        }
    )

    assert response.status_code == 200

    records = response.json()

    assert len(records) == 2
    assert records[0]["date"] == "2026-12-02"
    assert records[1]["date"] == "2026-12-03"