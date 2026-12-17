from collections import defaultdict
from datetime import date, datetime, timedelta
from statistics import mean
from zoneinfo import ZoneInfo

import database
import services

from schemas import validate_date


MAX_ANALYSIS_DAYS = 365

MAX_ESTIMATION_REPS = 10

MIN_TREND_SESSIONS = 4

TREND_CHANGE_THRESHOLD = 0.025


def rounded(value, digits=2):

    if value is None:
        return None

    return round(value, digits)


def average(values):

    known = [
        value
        for value in values
        if value is not None
    ]

    if not known:
        return None

    return mean(known)


def sum_known(values):

    known = [
        value
        for value in values
        if value is not None
    ]

    if not known:
        return None

    return sum(known)


def max_known(values):

    known = [
        value
        for value in values
        if value is not None
    ]

    if not known:
        return None

    return max(known)


def estimate_one_rep_max(weight_kg, reps):

    if weight_kg is None or reps is None:
        return None

    if weight_kg <= 0:
        return None

    if not 1 <= reps <= MAX_ESTIMATION_REPS:
        return None

    if reps == 1:
        return weight_kg

    return weight_kg * (1 + reps / 30)


def calculate_percentage_change(previous, current):

    if previous is None or current is None:
        return None

    if previous == 0:
        return None

    return (current - previous) / abs(previous) * 100


def classify_change(previous, current):

    change = calculate_percentage_change(
        previous,
        current,
    )

    if change is None:
        return "insufficient_data"

    threshold = TREND_CHANGE_THRESHOLD * 100

    if change > threshold:
        return "increasing"

    if change < -threshold:
        return "decreasing"

    return "stable"


def get_user(conn, user_id):

    if type(user_id) is not int or user_id <= 0:

        raise services.InvalidDataError(
            "Invalid user ID"
        )

    row = conn.execute(
        """
        SELECT id, timezone
        FROM users
        WHERE id = ?
        """,
        (user_id,),
    ).fetchone()

    if row is None:

        raise services.NotFoundError(
            "User not found"
        )

    return dict(row)


def resolve_analysis_window(
    timezone,
    days,
    end_date=None,
):

    if (
        type(days) is not int
        or not 1 <= days <= MAX_ANALYSIS_DAYS
    ):

        raise services.InvalidDataError(
            "Invalid analysis period"
        )

    today = datetime.now(
        ZoneInfo(timezone)
    ).date()

    if end_date is None:

        end = today

    else:

        try:

            validate_date(end_date)

            end = date.fromisoformat(
                end_date
            )

        except (ValueError, TypeError):

            raise services.InvalidDataError(
                "Invalid analysis end date"
            ) from None

    if end > today:

        raise services.InvalidDataError(
            "Analysis cannot end in the future"
        )

    start = end - timedelta(
        days=days - 1
    )

    return (
        start.isoformat(),
        end.isoformat(),
    )


def fetch_training_rows(
    conn,
    user_id,
    start_date,
    end_date,
    exercise_name=None,
):

    conditions = [
        "s.user_id = ?",
        "s.date >= ?",
        "s.date <= ?",
    ]

    parameters = [
        user_id,
        start_date,
        end_date,
    ]

    if exercise_name is not None:

        if not isinstance(exercise_name, str):

            raise services.InvalidDataError(
                "Invalid exercise name"
            )

        exercise_name = exercise_name.strip()

        if not exercise_name or len(exercise_name) > 200:

            raise services.InvalidDataError(
                "Invalid exercise name"
            )

        conditions.append(
            "e.name = ? COLLATE NOCASE"
        )

        parameters.append(
            exercise_name
        )

    rows = conn.execute(
        f"""
        SELECT
            s.id AS session_id,
            s.date,
            s.started_at,
            s.ended_at,
            s.session_rpe,
            e.id AS exercise_id,
            e.name AS exercise_name,
            ws.id AS set_id,
            ws.set_number,
            ws.weight_kg,
            ws.reps,
            ws.rpe
        FROM workout_sessions AS s
        JOIN workout_sets AS ws
            ON ws.session_id = s.id
        JOIN exercises AS e
            ON e.id = ws.exercise_id
        WHERE {" AND ".join(conditions)}
        ORDER BY
            s.date ASC,
            s.started_at ASC,
            s.id ASC,
            ws.set_number ASC
        """,
        parameters,
    ).fetchall()

    return [
        dict(row)
        for row in rows
    ]


def calculate_session_duration(
    started_at,
    ended_at,
):

    if started_at is None or ended_at is None:
        return None

    try:

        start = datetime.fromisoformat(
            started_at.replace("Z", "+00:00")
        )

        end = datetime.fromisoformat(
            ended_at.replace("Z", "+00:00")
        )

        if start.tzinfo is None or end.tzinfo is None:
            return None

        minutes = (
            end - start
        ).total_seconds() / 60

        if minutes < 0:
            return None

        return rounded(minutes)

    except (ValueError, TypeError):
        return None


def summarise_exercise_session(rows):

    first = rows[0]

    known_reps = []

    known_weights = []

    known_volumes = []

    estimated_maximums = []

    known_rpe = []

    completed_sets = 0

    zero_rep_sets = 0

    for row in rows:

        weight = row["weight_kg"]

        reps = row["reps"]

        rpe = row["rpe"]

        if reps is not None:

            known_reps.append(reps)

            if reps > 0:
                completed_sets += 1

            elif reps == 0:
                zero_rep_sets += 1

        if (
            weight is not None
            and reps is not None
            and reps > 0
        ):

            known_weights.append(weight)

        if weight is not None and reps is not None:

            known_volumes.append(
                weight * reps
            )

        estimated = estimate_one_rep_max(
            weight,
            reps,
        )

        if estimated is not None:

            estimated_maximums.append(
                estimated
            )

        if rpe is not None:

            known_rpe.append(rpe)

    return {
        "session_id": first["session_id"],
        "date": first["date"],
        "exercise_id": first["exercise_id"],
        "exercise_name": first["exercise_name"],

        "recorded_sets": len(rows),
        "known_completed_sets": completed_sets,
        "zero_rep_sets": zero_rep_sets,

        "logged_total_reps": sum_known(
            known_reps
        ),

        "logged_volume_kg": rounded(
            sum_known(known_volumes)
        ),

        "max_completed_weight_kg": max_known(
            known_weights
        ),

        "estimated_1rm_kg": rounded(
            max_known(estimated_maximums)
        ),

        "average_set_rpe": rounded(
            average(known_rpe)
        ),

        "session_rpe": first["session_rpe"],

        "session_duration_minutes": (
            calculate_session_duration(
                first["started_at"],
                first["ended_at"],
            )
        ),

        "data_coverage": {
            "total_sets": len(rows),

            "sets_with_reps": len(
                known_reps
            ),

            "sets_with_weight_and_reps": len(
                known_volumes
            ),

            "sets_with_rpe": len(
                known_rpe
            ),

            "sets_eligible_for_1rm_estimation": len(
                estimated_maximums
            ),
        },

        "sets": [
            {
                "set_id": row["set_id"],
                "set_number": row["set_number"],
                "weight_kg": row["weight_kg"],
                "reps": row["reps"],
                "rpe": row["rpe"],
            }
            for row in rows
        ],
    }


def group_exercise_sessions(rows):

    groups = defaultdict(list)

    for row in rows:

        key = (
            row["session_id"],
            row["exercise_id"],
        )

        groups[key].append(row)

    return [
        summarise_exercise_session(group)
        for group in groups.values()
    ]


def metric_is_comparable(session, metric):

    if session.get(metric) is None:
        return False

    coverage = session["data_coverage"]

    if metric == "logged_volume_kg":

        return (
            coverage["sets_with_weight_and_reps"]
            == coverage["total_sets"]
        )

    if metric == "logged_total_reps":

        return (
            coverage["sets_with_reps"]
            == coverage["total_sets"]
        )

    if metric == "average_set_rpe":

        return (
            coverage["sets_with_rpe"]
            == coverage["total_sets"]
        )

    return True


def calculate_metric_trend(
    sessions,
    metric,
):

    if len(sessions) < MIN_TREND_SESSIONS:

        return {
            "direction": "insufficient_data",
            "previous_average": None,
            "recent_average": None,
            "percentage_change": None,
            "comparable_sessions": 0,
        }

    recent_sessions = sessions[-3:]

    previous_sessions = sessions[
        max(0, len(sessions) - 6):-3
    ]

    previous_values = [
        session[metric]
        for session in previous_sessions
        if metric_is_comparable(
            session,
            metric,
        )
    ]

    recent_values = [
        session[metric]
        for session in recent_sessions
        if metric_is_comparable(
            session,
            metric,
        )
    ]

    comparable_count = (
        len(previous_values)
        + len(recent_values)
    )

    if (
        len(previous_values) < 2
        or len(recent_values) < 2
    ):

        return {
            "direction": "insufficient_data",
            "previous_average": None,
            "recent_average": None,
            "percentage_change": None,
            "comparable_sessions": comparable_count,
        }

    previous = average(previous_values)

    recent = average(recent_values)

    return {
        "direction": classify_change(
            previous,
            recent,
        ),

        "previous_average": rounded(
            previous
        ),

        "recent_average": rounded(
            recent
        ),

        "percentage_change": rounded(
            calculate_percentage_change(
                previous,
                recent,
            )
        ),

        "comparable_sessions": comparable_count,

        "previous_sample_size": len(
            previous_values
        ),

        "recent_sample_size": len(
            recent_values
        ),
    }


def calculate_same_weight_progress(sessions):

    observations = defaultdict(list)

    for session in sessions:

        by_weight = defaultdict(list)

        for item in session["sets"]:

            weight = item["weight_kg"]

            reps = item["reps"]

            if weight is None or reps is None:
                continue

            if reps <= 0:
                continue

            by_weight[weight].append(item)

        for weight, sets in by_weight.items():

            observations[weight].append({
                "session_id": session["session_id"],
                "date": session["date"],
                "set_count": len(sets),

                "total_reps": sum(
                    item["reps"]
                    for item in sets
                ),

                "average_reps": rounded(
                    average([
                        item["reps"]
                        for item in sets
                    ])
                ),

                "max_reps": max(
                    item["reps"]
                    for item in sets
                ),

                "average_rpe": rounded(
                    average([
                        item["rpe"]
                        for item in sets
                    ])
                ),

                "sets_with_rpe": sum(
                    item["rpe"] is not None
                    for item in sets
                ),
            })

    results = []

    for weight, records in observations.items():

        if len(records) < 2:
            continue

        previous = records[-2]

        recent = records[-1]

        same_set_count = (
            previous["set_count"]
            == recent["set_count"]
        )

        results.append({
            "weight_kg": weight,

            "observation_count": len(
                records
            ),

            "previous": previous,

            "recent": recent,

            "same_set_count": same_set_count,

            "average_reps_change": rounded(
                recent["average_reps"]
                - previous["average_reps"]
            ),

            "total_reps_change": (
                recent["total_reps"]
                - previous["total_reps"]
                if same_set_count
                else None
            ),

            "average_rpe_change": (
                rounded(
                    recent["average_rpe"]
                    - previous["average_rpe"]
                )
                if (
                    previous["average_rpe"] is not None
                    and recent["average_rpe"] is not None
                    and previous["sets_with_rpe"]
                        == previous["set_count"]
                    and recent["sets_with_rpe"]
                        == recent["set_count"]
                )
                else None
            ),
        })

    results.sort(
        key=lambda item: (
            item["recent"]["date"],
            item["recent"]["session_id"],
            item["weight_kg"],
        ),
        reverse=True,
    )

    return results[:10]


def calculate_training_frequency(
    sessions,
    start_date,
    end_date,
):

    unique_sessions = {
        session["session_id"]
        for session in sessions
    }

    dates = sorted({
        session["date"]
        for session in sessions
    })

    parsed_dates = [
        date.fromisoformat(value)
        for value in dates
    ]

    intervals = [
        (current - previous).days
        for previous, current in zip(
            parsed_dates,
            parsed_dates[1:],
        )
    ]

    period_days = (
        date.fromisoformat(end_date)
        - date.fromisoformat(start_date)
    ).days + 1

    return {
        "session_count": len(
            unique_sessions
        ),

        "training_days": len(dates),

        "sessions_per_week": rounded(
            len(unique_sessions)
            * 7
            / period_days
        ),

        "average_days_between_training_days": rounded(
            average(intervals)
        ),

        "last_training_date": (
            dates[-1]
            if dates
            else None
        ),

        "days_since_last_training": (
            (
                date.fromisoformat(end_date)
                - parsed_dates[-1]
            ).days
            if parsed_dates
            else None
        ),
    }


def summarise_exercise(
    sessions,
    start_date,
    end_date,
):

    first = sessions[0]

    metrics = [
        "max_completed_weight_kg",
        "estimated_1rm_kg",
        "logged_total_reps",
        "logged_volume_kg",
        "average_set_rpe",
    ]

    return {
        "exercise_id": first["exercise_id"],

        "exercise_name": first["exercise_name"],

        "frequency": calculate_training_frequency(
            sessions,
            start_date,
            end_date,
        ),

        "period_best": {
            "max_completed_weight_kg": max_known([
                item["max_completed_weight_kg"]
                for item in sessions
            ]),

            "estimated_1rm_kg": max_known([
                item["estimated_1rm_kg"]
                for item in sessions
            ]),

            "logged_volume_kg": max_known([
                item["logged_volume_kg"]
                for item in sessions
                if metric_is_comparable(
                    item,
                    "logged_volume_kg",
                )
            ]),
        },

        "trends": {
            metric: calculate_metric_trend(
                sessions,
                metric,
            )
            for metric in metrics
        },

        "same_weight_progress": (
            calculate_same_weight_progress(
                sessions
            )
        ),

        "recent_sessions": sessions[-6:],
    }


def get_training_analysis(
    user_id,
    exercise_name=None,
    days=42,
    end_date=None,
):

    conn = database.get_connection()

    try:

        conn.execute("BEGIN")

        user = get_user(
            conn,
            user_id,
        )

        start_date, end_date = (
            resolve_analysis_window(
                user["timezone"],
                days,
                end_date,
            )
        )

        rows = fetch_training_rows(
            conn,
            user_id,
            start_date,
            end_date,
            exercise_name,
        )

        sessions = group_exercise_sessions(
            rows
        )

        exercise_groups = defaultdict(list)

        for session in sessions:

            exercise_groups[
                session["exercise_id"]
            ].append(session)

        exercises = [
            summarise_exercise(
                group,
                start_date,
                end_date,
            )
            for group in exercise_groups.values()
        ]

        exercises.sort(
            key=lambda item: (
                item["frequency"]["last_training_date"],
                item["exercise_id"],
            ),
            reverse=True,
        )

        result = {
            "analysis_period": {
                "start_date": start_date,
                "end_date": end_date,
                "days": days,
            },

            "exercise_filter": exercise_name,

            "frequency": calculate_training_frequency(
                sessions,
                start_date,
                end_date,
            ),

            "exercise_count": len(
                exercises
            ),

            "exercises": exercises,

            "data_available": bool(
                rows
            ),

            "methodology": {
                "volume": (
                    "Recorded external weight multiplied "
                    "by recorded repetitions. Unknown "
                    "values are excluded."
                ),

                "estimated_1rm": (
                    "Epley equation for positive external "
                    "loads and 1-10 completed repetitions. "
                    "A single completed repetition uses "
                    "its recorded weight directly. "
                    "Estimates do not account for RIR "
                    "or movement quality."
                ),

                "trend": (
                    "Compares the most recent three "
                    "exercise sessions with up to three "
                    "preceding sessions. Requires at "
                    "least two comparable observations "
                    "in each group."
                ),

                "trend_threshold_percentage": (
                    TREND_CHANGE_THRESHOLD * 100
                ),

                "limitations": [
                    "Recorded training may be incomplete.",
                    "Unknown values are not treated as zero.",
                    "Period bests are not necessarily lifetime records.",
                    "Bodyweight exercise volume is not estimated.",
                    "Different set structures may affect comparisons.",
                    "Same-day session order may be uncertain.",
                    "Training trends do not establish causation.",
                    "RPE changes are subjective.",
                    "No automatic weight increase is prescribed.",
                    "Video-based movement quality is not yet included.",
                ],
            },
        }

        conn.commit()

        return result

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()