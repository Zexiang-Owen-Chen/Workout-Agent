import pytest

from fastapi.testclient import TestClient

import database
import services

from main import app
from message_worker import MessageWorker


TEST_API_KEY = "test-only-key-abcdefghijklmnopqrstuvwxyz"

HEADERS = {
    "X-API-Key": TEST_API_KEY
}


# ============================================================
# Isolated test environment
# ============================================================

@pytest.fixture
def client(tmp_path, monkeypatch):

    monkeypatch.setattr(
        database,
        "DB_NAME",
        str(tmp_path / "backend_upgrade.db")
    )

    monkeypatch.setenv(
        "WORKOUT_API_KEY",
        TEST_API_KEY
    )

    monkeypatch.setattr(
        MessageWorker,
        "start",
        lambda self: None
    )

    monkeypatch.setattr(
        MessageWorker,
        "stop",
        lambda self: None
    )

    with TestClient(app) as test_client:
        yield test_client


def create_user(client, **fields):

    response = client.post(
        "/api/users",
        headers=HEADERS,
        json={
            "name": "Test User",
            **fields
        }
    )

    assert response.status_code == 201, response.text

    return response.json()


def create_record(client, user_id, resource, data):

    response = client.post(
        f"/api/users/{user_id}/records/{resource}",
        headers=HEADERS,
        json=data
    )

    assert response.status_code == 201, response.text

    return response.json()


def batch_data(key="workout-001", date="2026-12-16"):

    return {
        "operation_key": key,
        "session": {
            "date": date
        },
        "sets": [
            {
                "exercise_name": "Bench Press",
                "weight_kg": 60,
                "reps": 12
            }
            for _ in range(4)
        ]
    }


def create_workout(client, user_id, data=None):

    if data is None:
        data = batch_data()

    response = client.post(
        f"/api/users/{user_id}/workouts",
        headers=HEADERS,
        json=data
    )

    assert response.status_code == 201, response.text

    return response.json()


def get_summary(client, user_id, date="2026-12-16"):

    response = client.get(
        f"/api/users/{user_id}/daily-summary",
        headers=HEADERS,
        params={"date": date}
    )

    assert response.status_code == 200, response.text

    return response.json()


def list_records(client, user_id, resource, **params):

    response = client.get(
        f"/api/users/{user_id}/records/{resource}",
        headers=HEADERS,
        params=params
    )

    assert response.status_code == 200, response.text

    return response.json()


# ============================================================
# 1. Date filtering and ordering
# ============================================================

def test_workout_date_order(client):

    user_id = create_user(client)["id"]

    for index, date in enumerate([
        "2026-12-16",
        "2026-12-14",
        "2026-12-15"
    ]):

        create_workout(
            client,
            user_id,
            batch_data(
                key=f"order-{index}",
                date=date
            )
        )

    records = list_records(
        client,
        user_id,
        "workout_sessions"
    )

    assert [r["date"] for r in records] == [
        "2026-12-16",
        "2026-12-15",
        "2026-12-14"
    ]

    records = list_records(
        client,
        user_id,
        "workout_sessions",
        order="asc"
    )

    assert [r["date"] for r in records] == [
        "2026-12-14",
        "2026-12-15",
        "2026-12-16"
    ]


def test_date_range_and_pagination(client):

    user_id = create_user(client)["id"]

    for index, date in enumerate([
        "2026-12-14",
        "2026-12-15",
        "2026-12-16"
    ]):

        create_workout(
            client,
            user_id,
            batch_data(
                key=f"range-{index}",
                date=date
            )
        )

    records = list_records(
        client,
        user_id,
        "workout_sessions",
        since="2026-12-15",
        until="2026-12-16",
        limit=1,
        offset=1
    )

    assert len(records) == 1

    assert records[0]["date"] == "2026-12-15"


def test_session_and_exercise_filters(client):

    user_id = create_user(client)["id"]

    workout = create_workout(client, user_id)

    session_id = workout["session"]["id"]
    exercise_id = workout["sets"][0]["exercise_id"]

    records = list_records(
        client,
        user_id,
        "workout_sets",
        session_id=session_id,
        exercise_id=exercise_id
    )

    assert len(records) == 4

    assert [
        r["set_number"] for r in records
    ] == [1, 2, 3, 4]


# ============================================================
# 2. Timezone-aware date boundaries
# ============================================================

def test_summer_timezone_filter(client):

    user_id = create_user(
        client,
        timezone="Europe/London"
    )["id"]

    timestamps = [
        "2026-06-30T22:59:59Z",
        "2026-06-30T23:00:00Z",
        "2026-07-01T22:59:59Z",
        "2026-07-01T23:00:00Z"
    ]

    for timestamp in timestamps:

        create_record(
            client,
            user_id,
            "meals",
            {
                "logged_at": timestamp,
                "description": "Test meal",
                "calories": 100
            }
        )

    records = list_records(
        client,
        user_id,
        "meals",
        since="2026-07-01",
        until="2026-07-01"
    )

    assert len(records) == 2

    summary = get_summary(
        client,
        user_id,
        "2026-07-01"
    )

    assert summary["nutrition"]["meal_count"] == 2

    assert summary["nutrition"]["logged_calories"] == 200


# ============================================================
# 3. Daily summary accuracy
# ============================================================

def test_complete_daily_summary(client):

    user_id = create_user(client)["id"]

    create_record(
        client,
        user_id,
        "body_metrics",
        {
            "date": "2026-12-16",
            "weight_kg": 75
        }
    )

    create_record(
        client,
        user_id,
        "daily_status",
        {
            "date": "2026-12-16",
            "sleep_hours": 8,
            "fatigue": 3,
            "recovery": 8
        }
    )

    create_record(
        client,
        user_id,
        "meals",
        {
            "logged_at": "2026-12-16T12:00:00Z",
            "description": "Lunch",
            "calories": 800,
            "protein": 50,
            "carbs": 90,
            "fat": 27
        }
    )

    create_workout(client, user_id)

    summary = get_summary(client, user_id)

    assert summary["body_metrics"]["weight_kg"] == 75

    assert summary["daily_status"]["sleep_hours"] == 8

    assert summary["nutrition"]["logged_calories"] == 800

    assert summary["nutrition"]["logged_protein_g"] == 50

    assert summary["workout"]["set_count"] == 4

    assert summary["workout"]["logged_reps"] == 48

    assert summary["workout"]["logged_volume_kg"] == 2880


def test_missing_data_is_not_zero(client):

    user_id = create_user(client)["id"]

    summary = get_summary(client, user_id)

    assert summary["body_metrics"] is None

    assert summary["daily_status"] is None

    assert summary["nutrition"]["logged_calories"] is None

    assert summary["nutrition"]["logged_protein_g"] is None

    assert summary["workout"]["logged_reps"] is None

    assert summary["workout"]["logged_volume_kg"] is None


def test_partial_nutrition_data(client):

    user_id = create_user(client)["id"]

    create_record(
        client,
        user_id,
        "meals",
        {
            "logged_at": "2026-12-16T12:00:00Z",
            "description": "Lunch",
            "calories": 800
        }
    )

    create_record(
        client,
        user_id,
        "meals",
        {
            "logged_at": "2026-12-16T18:00:00Z",
            "description": "Dinner"
        }
    )

    nutrition = get_summary(
        client,
        user_id
    )["nutrition"]

    assert nutrition["meal_count"] == 2

    assert nutrition["logged_calories"] == 800

    assert nutrition["known_values"]["calories"] == 1

    assert nutrition["logged_protein_g"] is None


# ============================================================
# 4. Atomic workout operations
# ============================================================

def test_batch_idempotency(client):

    user_id = create_user(client)["id"]

    data = batch_data()

    first = create_workout(
        client,
        user_id,
        data
    )

    response = client.post(
        f"/api/users/{user_id}/workouts",
        headers=HEADERS,
        json=data
    )

    assert response.status_code == 200

    second = response.json()

    assert second["replayed"] is True

    assert (
        first["created_set_ids"]
        == second["created_set_ids"]
    )

    summary = get_summary(client, user_id)

    assert summary["workout"]["session_count"] == 1

    assert summary["workout"]["set_count"] == 4


def test_idempotency_key_conflict(client):

    user_id = create_user(client)["id"]

    data = batch_data()

    create_workout(client, user_id, data)

    data["sets"][0]["weight_kg"] = 100

    response = client.post(
        f"/api/users/{user_id}/workouts",
        headers=HEADERS,
        json=data
    )

    assert response.status_code == 409

    summary = get_summary(client, user_id)

    assert summary["workout"]["set_count"] == 4


def test_batch_append(client):

    user_id = create_user(client)["id"]

    workout = create_workout(client, user_id)

    session_id = workout["session"]["id"]

    result = create_workout(
        client,
        user_id,
        {
            "operation_key": "append-001",
            "session_id": session_id,
            "sets": [
                {
                    "exercise_name": "Bench Press",
                    "weight_kg": 65,
                    "reps": 10
                }
            ]
        }
    )

    assert result["created_set_count"] == 1

    assert len(result["sets"]) == 5

    assert result["sets"][-1]["set_number"] == 5


def test_batch_creation_rollback(client):

    user_id = create_user(client)["id"]

    data = {
        "operation_key": "rollback-001",
        "session": {
            "date": "2026-12-16"
        },
        "sets": [
            {
                "exercise_name": "Rollback Exercise",
                "weight_kg": 60,
                "reps": 12
            },
            {
                "exercise_id": 999999,
                "weight_kg": 60,
                "reps": 12
            }
        ]
    }

    response = client.post(
        f"/api/users/{user_id}/workouts",
        headers=HEADERS,
        json=data
    )

    assert response.status_code in {404, 409, 422}

    summary = get_summary(client, user_id)

    assert summary["workout"]["session_count"] == 0

    assert summary["workout"]["set_count"] == 0

    conn = database.get_connection()

    try:

        exercise = conn.execute(
            """
            SELECT id FROM exercises
            WHERE name = ?
            """,
            ("Rollback Exercise",)
        ).fetchone()

        operation = conn.execute(
            """
            SELECT id FROM operation_keys
            WHERE user_id = ?
                AND operation_key = ?
            """,
            (user_id, "rollback-001")
        ).fetchone()

        assert exercise is None

        assert operation is None

    finally:
        conn.close()


def test_batch_correction(client):

    user_id = create_user(client)["id"]

    workout = create_workout(client, user_id)

    session_id = workout["session"]["id"]

    set_ids = workout["created_set_ids"]

    data = {
        "operation_key": "correction-001",
        "sets": [
            {
                "set_id": set_ids[2],
                "changes": {"reps": 10}
            },
            {
                "set_id": set_ids[3],
                "changes": {"reps": 10}
            }
        ]
    }

    url = f"/api/users/{user_id}/workouts/{session_id}"

    response = client.patch(
        url,
        headers=HEADERS,
        json=data
    )

    assert response.status_code == 200

    assert response.json()["corrected_set_count"] == 2

    response = client.patch(
        url,
        headers=HEADERS,
        json=data
    )

    assert response.status_code == 200

    assert response.json()["replayed"] is True

    summary = get_summary(client, user_id)

    assert summary["workout"]["logged_reps"] == 44

    assert summary["workout"]["logged_volume_kg"] == 2640


def test_correction_rollback(client):

    user_id = create_user(client)["id"]

    workout = create_workout(client, user_id)

    session_id = workout["session"]["id"]

    first_set = workout["created_set_ids"][0]

    response = client.patch(
        f"/api/users/{user_id}/workouts/{session_id}",
        headers=HEADERS,
        json={
            "operation_key": "correction-rollback",
            "session": {
                "notes": "Should not be saved"
            },
            "sets": [
                {
                    "set_id": first_set,
                    "changes": {"reps": 5}
                },
                {
                    "set_id": 999999,
                    "changes": {"reps": 10}
                }
            ]
        }
    )

    assert response.status_code in {404, 409, 422}

    summary = get_summary(client, user_id)

    assert summary["workout"]["logged_reps"] == 48

    assert (
        summary["workout"]["sessions"][0]["notes"]
        is None
    )


# ============================================================
# 5. User isolation
# ============================================================

def test_cross_user_workout_access(client):

    owner_id = create_user(client)["id"]

    other_id = create_user(client)["id"]

    workout = create_workout(client, owner_id)

    session_id = workout["session"]["id"]

    set_id = workout["created_set_ids"][0]

    response = client.post(
        f"/api/users/{other_id}/workouts",
        headers=HEADERS,
        json={
            "operation_key": "unauthorized-append",
            "session_id": session_id,
            "sets": [
                {
                    "exercise_name": "Bench Press",
                    "weight_kg": 100,
                    "reps": 10
                }
            ]
        }
    )

    assert response.status_code == 404

    response = client.patch(
        f"/api/users/{other_id}/workouts/{session_id}",
        headers=HEADERS,
        json={
            "operation_key": "unauthorized-correction",
            "sets": [
                {
                    "set_id": set_id,
                    "changes": {"reps": 1}
                }
            ]
        }
    )

    assert response.status_code == 404

    records = list_records(
        client,
        other_id,
        "workout_sets",
        session_id=session_id
    )

    assert records == []

    assert (
        get_summary(client, owner_id)
        ["workout"]["logged_reps"]
        == 48
    )


# ============================================================
# 6. Onboarding and validation
# ============================================================

def test_onboarding_state(client):

    user = create_user(client)

    assert user["onboarding_step"] == "new"

    response = client.patch(
        f"/api/users/{user['id']}",
        headers=HEADERS,
        json={
            "onboarding_step": "established"
        }
    )

    assert response.status_code == 200

    assert (
        response.json()["onboarding_step"]
        == "established"
    )

    response = client.patch(
        f"/api/users/{user['id']}",
        headers=HEADERS,
        json={
            "onboarding_step": "invalid"
        }
    )

    assert response.status_code == 422


def test_phone_normalization(client):

    user = create_user(
        client,
        phone="+44 7700 900123"
    )

    assert user["phone"] == "+447700900123"

    response = client.post(
        "/api/identity/phone",
        headers=HEADERS,
        json={
            "phone": "0044 7700 900123"
        }
    )

    assert response.status_code == 200

    assert response.json()["id"] == user["id"]


@pytest.mark.parametrize(
    "changes",
    [
        {"weight_kg": 1001},
        {"weight_kg": -1},
        {"reps": 10001},
        {"reps": -1},
        {"rpe": 11}
    ]
)
def test_invalid_workout_values(client, changes):

    user_id = create_user(client)["id"]

    data = batch_data()

    data["sets"][0].update(changes)

    response = client.post(
        f"/api/users/{user_id}/workouts",
        headers=HEADERS,
        json=data
    )

    assert response.status_code == 422

    assert (
        get_summary(client, user_id)
        ["workout"]["session_count"]
        == 0
    )


def test_invalid_nutrition_values(client):

    user_id = create_user(client)["id"]

    response = client.post(
        f"/api/users/{user_id}/records/meals",
        headers=HEADERS,
        json={
            "logged_at": "2026-12-16T12:00:00Z",
            "calories": 50001
        }
    )

    assert response.status_code == 422


def test_session_date_inference(client):

    user_id = create_user(
        client,
        timezone="Europe/London"
    )["id"]

    session = create_record(
        client,
        user_id,
        "workout_sessions",
        {
            "started_at": "2026-06-30T23:30:00Z"
        }
    )

    assert session["date"] == "2026-07-01"


def test_session_time_order_on_update(client):

    user_id = create_user(client)["id"]

    session = create_record(
        client,
        user_id,
        "workout_sessions",
        {
            "started_at": "2026-12-16T10:00:00Z"
        }
    )

    response = client.patch(
        f"/api/users/{user_id}/records/"
        f"workout_sessions/{session['id']}",
        headers=HEADERS,
        json={
            "ended_at": "2026-12-16T09:00:00Z"
        }
    )

    assert response.status_code == 422