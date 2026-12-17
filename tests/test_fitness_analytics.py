import json
from datetime import date, timedelta

import pytest

import database
import services

import training_analytics as training
import nutrition_analytics as nutrition
import recovery_analytics as recovery
import integrated_analytics as integrated

from agent_tools import ToolContext, execute_tool


END_DATE = "2026-12-16"


@pytest.fixture
def environment(tmp_path, monkeypatch):

    monkeypatch.setattr(
        database,
        "DB_NAME",
        str(tmp_path / "fitness_analytics.db"),
    )

    database.init_db()

    user_a = services.register_user({
        "name": "Analytics User A",
        "date_of_birth": "2000-01-01",
        "height_cm": 168,
        "timezone": "Europe/London",
    })

    user_b = services.register_user({
        "name": "Analytics User B",
        "timezone": "Europe/London",
    })

    return {
        "a": user_a["id"],
        "b": user_b["id"],
    }


def days_before(days):

    return (
        date.fromisoformat(END_DATE)
        - timedelta(days=days)
    ).isoformat()


def new_context(user_id):

    conn = database.get_connection()

    try:

        cursor = conn.execute(
            """
            INSERT INTO messages (
                user_id,
                channel,
                role,
                content
            )
            VALUES (?, 'test', 'user', ?)
            """,
            (user_id, "Fitness analytics test"),
        )

        message_id = cursor.lastrowid

        conn.commit()

        return ToolContext(
            user_id,
            message_id,
            f"analytics-{message_id}",
        )

    finally:

        conn.close()


def invoke(user_id, name, arguments=None):

    response = execute_tool(
        new_context(user_id),
        name,
        json.dumps(arguments or {}),
    )

    assert response["ok"], response

    return response["result"]


def snapshot():

    conn = database.get_connection()

    try:

        tables = conn.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
              AND name NOT LIKE 'sqlite_%'
            ORDER BY name
            """
        ).fetchall()

        result = {}

        for table in tables:

            name = table["name"]

            quoted = '"' + name.replace('"', '""') + '"'

            rows = conn.execute(
                f"SELECT * FROM {quoted}"
            ).fetchall()

            result[name] = sorted(
                json.dumps(
                    dict(row),
                    sort_keys=True,
                    ensure_ascii=False,
                )
                for row in rows
            )

        return result

    finally:

        conn.close()


def record_workout(
    user_id,
    workout_date,
    weight,
    reps,
    sets=4,
    rpe=8,
    exercise="Bench Press",
):

    return invoke(
        user_id,
        "record_workout",
        {
            "session": {
                "date": workout_date,
                "session_rpe": rpe,
            },
            "sets": [
                {
                    "exercise_name": exercise,
                    "weight_kg": weight,
                    "reps": reps,
                    "rpe": rpe,
                }
                for _ in range(sets)
            ],
        },
    )


def insert_weight(user_id, record_date, weight):

    conn = database.get_connection()

    try:

        conn.execute(
            """
            INSERT INTO body_metrics (
                user_id,
                date,
                weight_kg
            )
            VALUES (?, ?, ?)
            """,
            (user_id, record_date, weight),
        )

        conn.commit()

    finally:

        conn.close()


def insert_status(
    user_id,
    record_date,
    sleep=None,
    fatigue=None,
    recovery_score=None,
):

    conn = database.get_connection()

    try:

        conn.execute(
            """
            INSERT INTO daily_status (
                user_id,
                date,
                sleep_hours,
                fatigue,
                recovery
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                user_id,
                record_date,
                sleep,
                fatigue,
                recovery_score,
            ),
        )

        conn.commit()

    finally:

        conn.close()


def record_meal(
    user_id,
    meal_date,
    calories=None,
    protein=None,
    carbs=None,
    fat=None,
):

    payload = {
        "description": "Test meal",
        "consumed_date": meal_date,
        "date_basis": "user_reported",
    }

    for key, value in {
        "calories": calories,
        "protein": protein,
        "carbs": carbs,
        "fat": fat,
    }.items():

        if value is not None:
            payload[key] = value

    return invoke(
        user_id,
        "record_meal",
        {"meal": payload},
    )


def create_goal(user_id, category):

    return invoke(
        user_id,
        "create_goal",
        {
            "description": f"Confirmed {category} goal",
            "target": {
                "category": category,
            },
        },
    )


# ============================================================
# 1. Mathematical accuracy
# ============================================================


@pytest.mark.parametrize(
    "weight,reps,expected",
    [
        (100, 1, 100),
        (60, 5, 70),
        (60, 10, 80),
        (90, 6, 108),
        (75, 8, 95),
    ],
)
def test_estimated_one_rep_max(
    weight,
    reps,
    expected,
):

    assert training.estimate_one_rep_max(
        weight,
        reps,
    ) == pytest.approx(expected)


@pytest.mark.parametrize(
    "weight,reps",
    [
        (0, 5),
        (-10, 5),
        (60, 0),
        (60, 11),
        (60, 30),
        (None, 5),
        (60, None),
    ],
)
def test_unsupported_strength_estimates(
    weight,
    reps,
):

    assert training.estimate_one_rep_max(
        weight,
        reps,
    ) is None


def test_missing_values_not_zero():

    assert training.average(
        [None, 10, 20]
    ) == 15

    assert training.sum_known(
        [None, 10, 20]
    ) == 30

    assert training.average(
        [None, None]
    ) is None

    assert training.sum_known(
        [None, None]
    ) is None

    assert training.sum_known(
        [None, 0]
    ) == 0


@pytest.mark.parametrize(
    "sex,expected",
    [
        ("male", 1705),
        ("female", 1539),
    ],
)
def test_mifflin_st_jeor_equation(
    sex,
    expected,
):

    result = nutrition.calculate_bmr(
        75,
        168,
        20,
        sex,
    )

    encoded = json.dumps(result)

    assert str(expected) in encoded


def test_unknown_equation_sex_returns_range():

    result = nutrition.calculate_bmr(
        75,
        168,
        20,
        None,
    )

    encoded = json.dumps(result)

    assert "1539" in encoded

    assert "1705" in encoded


def test_age_before_birthday():

    assert nutrition.calculate_age(
        "2000-12-17",
        "2026-12-16",
    ) == 25


def test_age_on_birthday():

    assert nutrition.calculate_age(
        "2000-12-16",
        "2026-12-16",
    ) == 26


# ============================================================
# 2. Training analytics
# ============================================================


def test_training_volume(environment):

    user_id = environment["a"]

    record_workout(
        user_id,
        END_DATE,
        60,
        12,
    )

    result = training.get_training_analysis(
        user_id,
        end_date=END_DATE,
    )

    assert result["data_available"] is True

    assert result["exercise_count"] == 1

    exercise = result["exercises"][0]

    session = exercise["recent_sessions"][0]

    assert session["recorded_sets"] == 4

    assert session["logged_total_reps"] == 48

    assert session["logged_volume_kg"] == 2880

    assert session["max_completed_weight_kg"] == 60

    assert session["estimated_1rm_kg"] is None

    assert session["average_set_rpe"] == 8


def test_training_strength_estimate(environment):

    user_id = environment["a"]

    record_workout(
        user_id,
        END_DATE,
        90,
        6,
    )

    result = training.get_training_analysis(
        user_id,
        end_date=END_DATE,
    )

    session = result["exercises"][0][
        "recent_sessions"
    ][0]

    assert session["estimated_1rm_kg"] == 108


def test_training_exercise_filter(environment):

    user_id = environment["a"]

    record_workout(
        user_id,
        END_DATE,
        60,
        8,
    )

    record_workout(
        user_id,
        END_DATE,
        100,
        8,
        exercise="Squat",
    )

    result = training.get_training_analysis(
        user_id,
        exercise_name="bench press",
        end_date=END_DATE,
    )

    assert result["exercise_count"] == 1

    assert (
        result["exercises"][0]["exercise_name"]
        == "Bench Press"
    )


def test_training_window_excludes_old_records(
    environment,
):

    user_id = environment["a"]

    record_workout(
        user_id,
        days_before(30),
        100,
        5,
    )

    record_workout(
        user_id,
        END_DATE,
        60,
        8,
    )

    result = training.get_training_analysis(
        user_id,
        days=7,
        end_date=END_DATE,
    )

    sessions = result["exercises"][0][
        "recent_sessions"
    ]

    assert len(sessions) == 1

    assert sessions[0][
        "max_completed_weight_kg"
    ] == 60


@pytest.mark.parametrize(
    "weights,direction",
    [
        (
            [60, 60, 60, 70, 70, 70],
            "increasing",
        ),
        (
            [70, 70, 70, 60, 60, 60],
            "decreasing",
        ),
    ],
)
def test_training_performance_trend(
    environment,
    weights,
    direction,
):

    user_id = environment["a"]

    for offset, weight in enumerate(weights):

        record_workout(
            user_id,
            days_before(25 - offset * 5),
            weight,
            8,
        )

    result = training.get_training_analysis(
        user_id,
        days=42,
        end_date=END_DATE,
    )

    trends = result["exercises"][0]["trends"]

    assert trends[
        "max_completed_weight_kg"
    ]["direction"] == direction

    assert trends[
        "estimated_1rm_kg"
    ]["direction"] == direction


def test_single_session_not_sustained_progress(
    environment,
):

    user_id = environment["a"]

    record_workout(
        user_id,
        END_DATE,
        100,
        8,
    )

    result = training.get_training_analysis(
        user_id,
        end_date=END_DATE,
    )

    trends = result["exercises"][0]["trends"]

    for trend in trends.values():

        assert trend["direction"] not in {
            "increasing",
            "decreasing",
        }


def test_training_user_isolation(environment):

    record_workout(
        environment["a"],
        END_DATE,
        60,
        8,
    )

    record_workout(
        environment["b"],
        END_DATE,
        200,
        5,
    )

    result = training.get_training_analysis(
        environment["a"],
        end_date=END_DATE,
    )

    session = result["exercises"][0][
        "recent_sessions"
    ][0]

    assert session[
        "max_completed_weight_kg"
    ] == 60


# ============================================================
# 3. Nutrition and body weight analytics
# ============================================================


def test_weight_trend_declining(environment):

    user_id = environment["a"]

    for offset, weight in (
        (21, 80),
        (14, 79),
        (7, 78),
        (0, 77),
    ):

        insert_weight(
            user_id,
            days_before(offset),
            weight,
        )

    result = nutrition.get_nutrition_analysis(
        user_id,
        end_date=END_DATE,
    )

    trend = result["weight_trend"]

    assert trend["trend_available"] is True

    assert trend[
        "estimated_weekly_change_kg"
    ] == pytest.approx(-1)

    assert trend["measurement_count"] == 4

    assert trend["span_days"] == 21


def test_weight_trend_increasing(environment):

    user_id = environment["a"]

    for offset, weight in (
        (21, 70),
        (14, 70.5),
        (7, 71),
        (0, 71.5),
    ):

        insert_weight(
            user_id,
            days_before(offset),
            weight,
        )

    result = nutrition.get_nutrition_analysis(
        user_id,
        end_date=END_DATE,
    )

    trend = result["weight_trend"]

    assert trend["trend_available"] is True

    assert trend[
        "estimated_weekly_change_kg"
    ] == pytest.approx(0.5)


def test_insufficient_weight_measurements(
    environment,
):

    user_id = environment["a"]

    insert_weight(
        user_id,
        days_before(21),
        75,
    )

    insert_weight(
        user_id,
        END_DATE,
        74,
    )

    result = nutrition.get_nutrition_analysis(
        user_id,
        end_date=END_DATE,
    )

    assert result["weight_trend"][
        "trend_available"
    ] is False


def test_short_weight_window_not_reliable_trend(
    environment,
):

    user_id = environment["a"]

    for offset, weight in (
        (3, 75),
        (2, 74),
        (1, 73),
        (0, 72),
    ):

        insert_weight(
            user_id,
            days_before(offset),
            weight,
        )

    result = nutrition.get_nutrition_analysis(
        user_id,
        end_date=END_DATE,
    )

    assert result["weight_trend"][
        "trend_available"
    ] is False


def test_meal_recording_coverage(environment):

    user_id = environment["a"]

    record_meal(
        user_id,
        END_DATE,
        calories=600,
        protein=40,
        carbs=65,
        fat=20,
    )

    record_meal(
        user_id,
        END_DATE,
        calories=500,
        protein=30,
        carbs=50,
        fat=20,
    )

    result = nutrition.get_nutrition_analysis(
        user_id,
        days=7,
        end_date=END_DATE,
    )

    meals = result["meal_analysis"]

    assert meals["logged_meal_count"] == 2

    assert meals["days_with_meal_records"] == 1

    assert meals["days_without_meal_records"] == 6

    assert meals["recording_coverage"] == (
        pytest.approx(1 / 7, abs=0.001)
    )

    assert meals[
        "actual_intake_completeness"
    ] == "unknown"


def test_empty_meal_records_not_complete_intake(
    environment,
):

    result = nutrition.get_nutrition_analysis(
        environment["a"],
        end_date=END_DATE,
    )

    meals = result["meal_analysis"]

    assert meals["logged_meal_count"] == 0

    assert meals["days_with_meal_records"] == 0

    assert meals[
        "actual_intake_completeness"
    ] == "unknown"


def test_meal_user_isolation(environment):

    record_meal(
        environment["b"],
        END_DATE,
        calories=5000,
        protein=300,
    )

    result = nutrition.get_nutrition_analysis(
        environment["a"],
        end_date=END_DATE,
    )

    assert result["meal_analysis"][
        "logged_meal_count"
    ] == 0


def test_conflicting_nutrition_goals(environment):

    user_id = environment["a"]

    create_goal(user_id, "weight_gain")

    create_goal(user_id, "weight_loss")

    result = nutrition.get_nutrition_analysis(
        user_id,
        end_date=END_DATE,
    )

    assert result["potential_goal_conflicts"]

    assert result["automatic_goal_selection"] is False


# ============================================================
# 4. Recovery analytics
# ============================================================


def test_recovery_no_data(environment):

    result = recovery.get_recovery_analysis(
        environment["a"],
        end_date=END_DATE,
    )

    assert result["attention"][
        "level"
    ] == "insufficient_data"

    assert result["attention"][
        "diagnosis"
    ] is None


def test_recovery_normal_observations(environment):

    user_id = environment["a"]

    for offset in range(14):

        insert_status(
            user_id,
            days_before(offset),
            sleep=8,
            fatigue=3,
            recovery_score=8,
        )

    result = recovery.get_recovery_analysis(
        user_id,
        end_date=END_DATE,
    )

    assert result["attention"][
        "level"
    ] == "no_flag_from_available_data"

    assert result["recovery_observations"] == []


def test_isolated_fatigue_not_persistent(
    environment,
):

    user_id = environment["a"]

    insert_status(
        user_id,
        END_DATE,
        fatigue=9,
    )

    result = recovery.get_recovery_analysis(
        user_id,
        end_date=END_DATE,
    )

    assert result["attention"]["level"] == "observe"

    assert result["recovery_observations"][0][
        "repeated_observation"
    ] is False


def test_repeated_fatigue_gentle_check_in(
    environment,
):

    user_id = environment["a"]

    for offset in range(3):

        insert_status(
            user_id,
            days_before(offset),
            fatigue=9,
        )

    result = recovery.get_recovery_analysis(
        user_id,
        end_date=END_DATE,
    )

    assert result["attention"][
        "level"
    ] == "gentle_check_in"


def test_multiple_recovery_concerns(environment):

    user_id = environment["a"]

    for offset in range(7):

        insert_status(
            user_id,
            days_before(offset),
            sleep=5,
            fatigue=9,
            recovery_score=2,
        )

    result = recovery.get_recovery_analysis(
        user_id,
        end_date=END_DATE,
    )

    assert result["attention"][
        "level"
    ] == "review_recovery"

    assert set(
        result["attention"]["concerning_metrics"]
    ) == {
        "sleep_hours",
        "fatigue",
        "recovery",
    }

    assert result["attention"]["diagnosis"] is None


def test_recovery_two_window_comparison(
    environment,
):

    user_id = environment["a"]

    for offset in range(14):

        recent = offset < 7

        insert_status(
            user_id,
            days_before(offset),
            sleep=6 if recent else 8,
            fatigue=8 if recent else 3,
            recovery_score=4 if recent else 8,
        )

    result = recovery.get_recovery_analysis(
        user_id,
        end_date=END_DATE,
    )

    trends = result["status_trends"]["metrics"]

    assert trends["sleep_hours"][
        "absolute_change"
    ] == -2

    assert trends["fatigue"][
        "absolute_change"
    ] == 5

    assert trends["recovery"][
        "absolute_change"
    ] == -4

    for trend in trends.values():

        assert trend["interpretation"] == (
            "potentially_less_favourable"
        )


def test_missing_recovery_metrics_not_zero(
    environment,
):

    user_id = environment["a"]

    insert_status(
        user_id,
        END_DATE,
        sleep=8,
    )

    result = recovery.get_recovery_analysis(
        user_id,
        end_date=END_DATE,
    )

    metrics = result["recent_status"]["metrics"]

    assert metrics["sleep_hours"]["average"] == 8

    assert metrics["fatigue"]["average"] is None

    assert metrics["recovery"]["average"] is None

    assert metrics["fatigue"][
        "observation_count"
    ] == 0


def test_recovery_user_isolation(environment):

    for offset in range(7):

        insert_status(
            environment["b"],
            days_before(offset),
            sleep=4,
            fatigue=10,
            recovery_score=1,
        )

    result = recovery.get_recovery_analysis(
        environment["a"],
        end_date=END_DATE,
    )

    assert result["attention"][
        "level"
    ] == "insufficient_data"


def test_recovery_training_exposure(environment):

    user_id = environment["a"]

    for offset in range(3):

        record_workout(
            user_id,
            days_before(offset),
            60,
            8,
            rpe=9,
        )

    result = recovery.get_recovery_analysis(
        user_id,
        end_date=END_DATE,
    )

    exposure = result["training_exposure"][
        "recent_period"
    ]

    assert exposure["recorded_sessions"] == 3

    assert exposure["recorded_sets"] == 12

    assert exposure["known_completed_sets"] == 12

    assert exposure[
        "sessions_with_rpe_at_least_9"
    ] == 3

    assert exposure[
        "consecutive_recorded_training_days_ending_today"
    ] == 3


# ============================================================
# 5. Integrated cross-domain intelligence
# ============================================================


def populate_integrated_scenario(user_id):

    create_goal(
        user_id,
        "muscle_gain",
    )

    for offset, weight in (
        (21, 80),
        (14, 79),
        (7, 78),
        (0, 77),
    ):

        insert_weight(
            user_id,
            days_before(offset),
            weight,
        )

    for offset in range(14):

        recent = offset < 7

        insert_status(
            user_id,
            days_before(offset),
            sleep=6 if recent else 8,
            fatigue=9 if recent else 3,
            recovery_score=2 if recent else 8,
        )

    for offset, weight in enumerate(
        [70, 70, 70, 60, 60, 60]
    ):

        record_workout(
            user_id,
            days_before(25 - offset * 5),
            weight,
            8,
        )

    record_meal(
        user_id,
        END_DATE,
        calories=600,
        protein=40,
    )


def test_integrated_nonempty_data(environment):

    user_id = environment["a"]

    populate_integrated_scenario(user_id)

    result = integrated.get_integrated_analysis(
        user_id,
        end_date=END_DATE,
    )

    availability = result["data_availability"]

    assert availability[
        "confirmed_active_goals"
    ] is True

    assert availability[
        "training_records_available"
    ] is True

    assert availability[
        "weight_trend_available"
    ] is True

    assert availability[
        "meal_records_available"
    ] is True

    assert availability[
        "recent_recovery_data_available"
    ] is True

    assert availability[
        "actual_intake_known"
    ] is False

    json.dumps(
        result,
        allow_nan=False,
    )


def test_integrated_goal_weight_conflict(
    environment,
):

    user_id = environment["a"]

    populate_integrated_scenario(user_id)

    result = integrated.get_integrated_analysis(
        user_id,
        end_date=END_DATE,
    )

    contexts = result["cross_domain_context"]

    assert any(
        item["type"]
        == "weight_direction_and_gain_goal"
        for item in contexts
    )

    assert all(
        item["causation_established"] is False
        for item in contexts
    )


def test_integrated_performance_recovery_context(
    environment,
):

    user_id = environment["a"]

    populate_integrated_scenario(user_id)

    result = integrated.get_integrated_analysis(
        user_id,
        end_date=END_DATE,
    )

    assert any(
        item["type"]
        == "performance_and_recovery_context"
        for item in result["cross_domain_context"]
    )


def test_integrated_no_automatic_changes(
    environment,
):

    user_id = environment["a"]

    populate_integrated_scenario(user_id)

    before = snapshot()

    result = integrated.get_integrated_analysis(
        user_id,
        end_date=END_DATE,
    )

    assert snapshot() == before

    decision = result["decision_support"]

    assert decision["automatic_goal_changes"] is False

    assert decision["automatic_training_changes"] is False

    assert decision["automatic_nutrition_changes"] is False

    assert decision["automatic_proactive_messages"] is False

    assert decision["medical_diagnosis"] is None


def test_integrated_user_isolation(environment):

    populate_integrated_scenario(
        environment["b"]
    )

    result = integrated.get_integrated_analysis(
        environment["a"],
        end_date=END_DATE,
    )

    availability = result["data_availability"]

    assert availability[
        "confirmed_active_goals"
    ] is False

    assert availability[
        "training_records_available"
    ] is False

    assert availability[
        "weight_trend_available"
    ] is False

    assert availability[
        "meal_records_available"
    ] is False

    assert availability[
        "recent_recovery_data_available"
    ] is False


@pytest.mark.parametrize(
    "tool",
    [
        "get_training_analysis",
        "get_nutrition_analysis",
        "get_recovery_analysis",
        "get_integrated_analysis",
    ],
)
def test_populated_analysis_tools_read_only(
    environment,
    tool,
):

    user_id = environment["a"]

    populate_integrated_scenario(user_id)

    context = new_context(user_id)

    before = snapshot()

    response = execute_tool(
        context,
        tool,
        json.dumps({
            "days": 42,
            "end_date": END_DATE,
        }),
    )

    assert response["ok"], response

    json.dumps(
        response["result"],
        allow_nan=False,
    )

    assert snapshot() == before