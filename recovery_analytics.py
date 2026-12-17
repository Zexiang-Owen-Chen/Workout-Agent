from datetime import date, timedelta

import database

from training_analytics import (
    get_user,
    resolve_analysis_window,
    average,
    rounded,
)


STATUS_FIELDS = (
    "sleep_hours",
    "fatigue",
    "recovery",
)

RECENT_WINDOW_DAYS = 7

MIN_COMPARABLE_OBSERVATIONS = 3

SLEEP_CHANGE_THRESHOLD = 1.0

SUBJECTIVE_CHANGE_THRESHOLD = 2.0


def fetch_daily_status(
    conn,
    user_id,
    start_date,
    end_date,
):

    rows = conn.execute(
        """
        SELECT
            date,
            sleep_hours,
            fatigue,
            recovery,
            notes
        FROM daily_status
        WHERE user_id = ?
          AND date BETWEEN ? AND ?
        ORDER BY date ASC, id ASC
        """,
        (
            user_id,
            start_date,
            end_date,
        ),
    ).fetchall()

    return [
        dict(row)
        for row in rows
    ]


def fetch_workout_sessions(
    conn,
    user_id,
    start_date,
    end_date,
):

    rows = conn.execute(
        """
        SELECT
            s.id,
            s.date,
            s.started_at,
            s.ended_at,
            s.session_rpe,
            COUNT(ws.id) AS recorded_sets,

            SUM(
                CASE
                    WHEN ws.reps > 0 THEN 1
                    ELSE 0
                END
            ) AS known_completed_sets,

            AVG(ws.rpe) AS average_set_rpe,

            COUNT(ws.rpe) AS sets_with_rpe

        FROM workout_sessions AS s

        LEFT JOIN workout_sets AS ws
            ON ws.session_id = s.id

        WHERE s.user_id = ?
          AND s.date BETWEEN ? AND ?

        GROUP BY s.id

        ORDER BY
            s.date ASC,
            s.started_at ASC,
            s.id ASC
        """,
        (
            user_id,
            start_date,
            end_date,
        ),
    ).fetchall()

    return [
        dict(row)
        for row in rows
    ]


def summarise_status_period(
    records,
    start_date,
    end_date,
):

    period_days = (
        date.fromisoformat(end_date)
        - date.fromisoformat(start_date)
    ).days + 1

    selected = [
        row
        for row in records
        if start_date <= row["date"] <= end_date
    ]

    result = {
        "start_date": start_date,
        "end_date": end_date,
        "period_days": period_days,
        "days_with_status_records": len(selected),
        "metrics": {},
    }

    for field in STATUS_FIELDS:

        values = [
            row[field]
            for row in selected
            if row[field] is not None
        ]

        result["metrics"][field] = {
            "average": rounded(
                average(values)
            ),

            "minimum": (
                min(values)
                if values
                else None
            ),

            "maximum": (
                max(values)
                if values
                else None
            ),

            "observation_count": len(values),

            "coverage": rounded(
                len(values) / period_days,
                3,
            ),
        }

    return result


def compare_status_metric(
    previous,
    recent,
    field,
):

    old = previous["metrics"][field]

    new = recent["metrics"][field]

    result = {
        "metric": field,

        "previous_average": old["average"],

        "recent_average": new["average"],

        "previous_observations": (
            old["observation_count"]
        ),

        "recent_observations": (
            new["observation_count"]
        ),

        "absolute_change": None,

        "direction": "insufficient_data",

        "interpretation": None,
    }

    if (
        old["observation_count"]
        < MIN_COMPARABLE_OBSERVATIONS

        or new["observation_count"]
        < MIN_COMPARABLE_OBSERVATIONS
    ):

        return result

    change = (
        new["average"]
        - old["average"]
    )

    threshold = (
        SLEEP_CHANGE_THRESHOLD
        if field == "sleep_hours"
        else SUBJECTIVE_CHANGE_THRESHOLD
    )

    if change >= threshold:

        direction = "increasing"

    elif change <= -threshold:

        direction = "decreasing"

    else:

        direction = "no_large_change"

    interpretation = "no_large_change"

    if direction != "no_large_change":

        worsening = (
            (
                field == "fatigue"
                and direction == "increasing"
            )
            or (
                field in {
                    "sleep_hours",
                    "recovery",
                }
                and direction == "decreasing"
            )
        )

        interpretation = (
            "potentially_less_favourable"
            if worsening
            else "potentially_more_favourable"
        )

    result.update({
        "absolute_change": rounded(change),

        "direction": direction,

        "interpretation": interpretation,
    })

    return result


def calculate_status_trends(
    records,
    start_date,
    end_date,
):

    end = date.fromisoformat(end_date)

    start = date.fromisoformat(start_date)

    recent_start = end - timedelta(
        days=RECENT_WINDOW_DAYS - 1
    )

    previous_end = recent_start - timedelta(
        days=1
    )

    previous_start = previous_end - timedelta(
        days=RECENT_WINDOW_DAYS - 1
    )

    if previous_start < start:

        return {
            "available": False,

            "reason": (
                "At least 14 calendar days are "
                "required for the two-window comparison."
            ),

            "metrics": {},
        }

    previous = summarise_status_period(
        records,
        previous_start.isoformat(),
        previous_end.isoformat(),
    )

    recent = summarise_status_period(
        records,
        recent_start.isoformat(),
        end_date,
    )

    comparisons = {
        field: compare_status_metric(
            previous,
            recent,
            field,
        )
        for field in STATUS_FIELDS
    }

    return {
        "available": any(
            item["direction"] != "insufficient_data"
            for item in comparisons.values()
        ),

        "previous_period": previous,

        "recent_period": recent,

        "metrics": comparisons,
    }


def calculate_consecutive_training_days(
    training_dates,
    end_date,
):

    known_dates = {
        date.fromisoformat(value)
        for value in training_dates
    }

    current = date.fromisoformat(end_date)

    count = 0

    while current in known_dates:

        count += 1

        current -= timedelta(days=1)

    return count


def summarise_training_exposure(
    sessions,
    start_date,
    end_date,
):

    dates = sorted({
        row["date"]
        for row in sessions
    })

    period_days = (
        date.fromisoformat(end_date)
        - date.fromisoformat(start_date)
    ).days + 1

    rpe_values = [
        row["session_rpe"]
        for row in sessions
        if row["session_rpe"] is not None
    ]

    latest_date = (
        dates[-1]
        if dates
        else None
    )

    return {
        "recorded_sessions": len(sessions),

        "recorded_training_days": len(dates),

        "sessions_per_week": rounded(
            len(sessions) * 7 / period_days
        ),

        "recorded_sets": sum(
            row["recorded_sets"]
            for row in sessions
        ),

        "known_completed_sets": sum(
            row["known_completed_sets"]
            for row in sessions
        ),

        "average_session_rpe": rounded(
            average(rpe_values)
        ),

        "sessions_with_rpe": len(rpe_values),

        "sessions_with_rpe_at_least_9": sum(
            value >= 9
            for value in rpe_values
        ),

        "latest_training_date": latest_date,

        "days_since_last_recorded_training": (
            (
                date.fromisoformat(end_date)
                - date.fromisoformat(latest_date)
            ).days
            if latest_date is not None
            else None
        ),

        "consecutive_recorded_training_days_ending_today": (
            calculate_consecutive_training_days(
                dates,
                end_date,
            )
        ),

        "training_record_completeness": "unknown",
    }


def collect_recovery_observations(
    records,
    trends,
    end_date,
):

    recent_start = (
        date.fromisoformat(end_date)
        - timedelta(days=6)
    ).isoformat()

    recent = [
        row
        for row in records
        if recent_start <= row["date"] <= end_date
    ]

    observations = []

    checks = (
        (
            "sleep_hours",
            lambda value: value < 7,
            "recorded_short_sleep",
        ),
        (
            "fatigue",
            lambda value: value >= 8,
            "recorded_high_fatigue",
        ),
        (
            "recovery",
            lambda value: value <= 3,
            "recorded_low_recovery",
        ),
    )

    for field, condition, observation_type in checks:

        known = [
            row
            for row in recent
            if row[field] is not None
        ]

        matching = [
            row
            for row in known
            if condition(row[field])
        ]

        if not matching:
            continue

        observations.append({
            "type": observation_type,

            "metric": field,

            "matching_days": len(matching),

            "observed_days": len(known),

            "dates": [
                row["date"]
                for row in matching
            ],

            "repeated_observation": (
                len(matching) >= 3
            ),

            "classification": (
                "descriptive_observation"
            ),
        })

    for field, trend in trends["metrics"].items():

        if (
            trend["interpretation"]
            != "potentially_less_favourable"
        ):

            continue

        observations.append({
            "type": "less_favourable_recent_trend",

            "metric": field,

            "absolute_change": (
                trend["absolute_change"]
            ),

            "previous_observations": (
                trend["previous_observations"]
            ),

            "recent_observations": (
                trend["recent_observations"]
            ),

            "classification": (
                "descriptive_trend"
            ),
        })

    return observations


def assess_recovery_attention(
    records,
    observations,
    end_date,
):

    recent_start = (
        date.fromisoformat(end_date)
        - timedelta(days=6)
    ).isoformat()

    recent = [
        row
        for row in records
        if recent_start <= row["date"] <= end_date
    ]

    observed_metrics = sum(
        row[field] is not None
        for row in recent
        for field in STATUS_FIELDS
    )

    if observed_metrics == 0:

        return {
            "level": "insufficient_data",

            "reason": (
                "No recent quantified recovery "
                "observations are available."
            ),

            "diagnosis": None,
        }

    repeated_metrics = {
        item["metric"]
        for item in observations
        if item.get("repeated_observation")
    }

    worsening_metrics = {
        item["metric"]
        for item in observations
        if item["type"]
        == "less_favourable_recent_trend"
    }

    concerning_metrics = (
        repeated_metrics
        | worsening_metrics
    )

    if len(concerning_metrics) >= 2:

        level = "review_recovery"

        reason = (
            "Multiple recovery dimensions show "
            "repeated or less favourable observations."
        )

    elif concerning_metrics:

        level = "gentle_check_in"

        reason = (
            "One recovery dimension shows repeated "
            "or less favourable observations."
        )

    elif observations:

        level = "observe"

        reason = (
            "Some isolated observations are present, "
            "but persistence has not been established."
        )

    else:

        level = "no_flag_from_available_data"

        reason = (
            "No configured recovery flags were found "
            "in the available observations."
        )

    return {
        "level": level,

        "reason": reason,

        "observed_metric_values": observed_metrics,

        "concerning_metrics": sorted(
            concerning_metrics
        ),

        "diagnosis": None,
    }


def get_recovery_analysis(
    user_id,
    days=28,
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

        records = fetch_daily_status(
            conn,
            user_id,
            start_date,
            end_date,
        )

        sessions = fetch_workout_sessions(
            conn,
            user_id,
            start_date,
            end_date,
        )

        trends = calculate_status_trends(
            records,
            start_date,
            end_date,
        )

        observations = (
            collect_recovery_observations(
                records,
                trends,
                end_date,
            )
        )

        attention = assess_recovery_attention(
            records,
            observations,
            end_date,
        )

        recent_start = max(
            start_date,
            (
                date.fromisoformat(end_date)
                - timedelta(days=6)
            ).isoformat(),
        )

        recent_sessions = [
            row
            for row in sessions
            if recent_start <= row["date"] <= end_date
        ]

        result = {
            "analysis_period": {
                "start_date": start_date,
                "end_date": end_date,
                "days": days,
            },

            "period_status": summarise_status_period(
                records,
                start_date,
                end_date,
            ),

            "recent_status": summarise_status_period(
                records,
                recent_start,
                end_date,
            ),

            "status_trends": trends,

            "training_exposure": {
                "full_period": (
                    summarise_training_exposure(
                        sessions,
                        start_date,
                        end_date,
                    )
                ),

                "recent_period": (
                    summarise_training_exposure(
                        recent_sessions,
                        recent_start,
                        end_date,
                    )
                ),
            },

            "recovery_observations": observations,

            "attention": attention,

            "recent_daily_records": records[-14:],

            "recent_workout_sessions": sessions[-10:],

            "methodology": {
                "comparison": (
                    "Two consecutive seven-day windows "
                    "with at least three observations "
                    "per metric in each window."
                ),

                "sleep_change_threshold_hours": (
                    SLEEP_CHANGE_THRESHOLD
                ),

                "subjective_change_threshold": (
                    SUBJECTIVE_CHANGE_THRESHOLD
                ),

                "fatigue_scale": (
                    "1 means low fatigue; "
                    "10 means high fatigue."
                ),

                "recovery_scale": (
                    "1 means low recovery; "
                    "10 means high recovery."
                ),

                "threshold_type": (
                    "Heuristic descriptive thresholds, "
                    "not validated diagnostic criteria."
                ),
            },

            "limitations": [
                "Missing records do not establish rest "
                "or adequate recovery.",

                "Sleep requirements vary by age, "
                "individual and circumstances.",

                "Fatigue and recovery scores are "
                "subjective self-reports.",

                "Training exposure is based only "
                "on recorded workouts.",

                "No causal relationship is established.",

                "No diagnosis of overtraining, injury "
                "or medical conditions is made.",

                "Absence of a flag does not establish "
                "that training is safe.",

                "Acute symptoms and injuries require "
                "separate contextual safety assessment.",

                "No automatic training restriction "
                "or recovery prescription is applied.",
            ],
        }

        conn.commit()

        return result

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()