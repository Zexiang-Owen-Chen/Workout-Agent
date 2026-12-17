from datetime import date, timedelta
from statistics import mean
from collections import defaultdict

import database
import services

from training_analytics import (
    get_user,
    resolve_analysis_window,
    rounded,
    average,
    sum_known,
)


ACTIVITY_FACTORS = {
    "sedentary": (1.20, 1.30),
    "light": (1.30, 1.50),
    "moderate": (1.50, 1.70),
    "high": (1.70, 1.90),
    "very_high": (1.90, 2.20),
}


ENERGY_GOALS = {
    "muscle_gain": (1.05, 1.10),
    "weight_gain": (1.05, 1.10),
    "fat_loss": (0.85, 0.95),
    "weight_loss": (0.85, 0.95),
    "body_recomposition": (0.95, 1.05),
    "maintenance": (1.00, 1.00),
    "strength": (1.00, 1.10),
    "endurance": (1.00, 1.10),
    "general_fitness": (1.00, 1.00),
}


PROTEIN_FACTORS = {
    "muscle_gain": (1.6, 2.2),
    "weight_gain": (1.6, 2.2),
    "fat_loss": (1.6, 2.2),
    "weight_loss": (1.6, 2.2),
    "body_recomposition": (1.6, 2.2),
    "strength": (1.6, 2.2),
    "endurance": (1.2, 2.0),
    "maintenance": (1.2, 1.6),
    "general_fitness": (1.2, 1.6),
}


MACRO_FIELDS = (
    "calories",
    "protein",
    "carbs",
    "fat",
)


MAX_WEIGHT_AGE_DAYS = 30

MIN_WEIGHT_TREND_SPAN_DAYS = 14


def make_range(lower, upper, digits=0):

    return {
        "minimum": rounded(lower, digits),
        "maximum": rounded(upper, digits),
    }


def calculate_age(date_of_birth, reference_date):

    if date_of_birth is None:
        return None

    try:

        birth = date.fromisoformat(
            date_of_birth
        )

        reference = date.fromisoformat(
            reference_date
        )

        if birth > reference:
            return None

        return (
            reference.year
            - birth.year
            - (
                (reference.month, reference.day)
                < (birth.month, birth.day)
            )
        )

    except (ValueError, TypeError):
        return None


def normalize_equation_sex(value):

    if not isinstance(value, str):
        return None

    value = value.strip().casefold()

    if value in {
        "male",
        "m",
        "man",
    }:
        return "male"

    if value in {
        "female",
        "f",
        "woman",
    }:
        return "female"

    return None


def calculate_bmr(
    weight_kg,
    height_cm,
    age,
    equation_sex=None,
):

    if (
        weight_kg is None
        or height_cm is None
        or age is None
    ):
        return None

    if (
        weight_kg <= 0
        or height_cm <= 0
        or age < 18
        or age > 100
    ):
        return None

    base = (
        10 * weight_kg
        + 6.25 * height_cm
        - 5 * age
    )

    if equation_sex == "male":

        estimate = base + 5

        if estimate <= 0:
            return None

        return {
            "method": "Mifflin-St Jeor",
            "estimate_kcal": rounded(estimate, 0),
            "equation_sex": "male",
            "range_kcal": None,
        }

    if equation_sex == "female":

        estimate = base - 161

        if estimate <= 0:
            return None

        return {
            "method": "Mifflin-St Jeor",
            "estimate_kcal": rounded(estimate, 0),
            "equation_sex": "female",
            "range_kcal": None,
        }

    lower = base - 161
    upper = base + 5

    if lower <= 0:
        return None

    return {
        "method": "Mifflin-St Jeor",
        "estimate_kcal": None,
        "equation_sex": None,
        "range_kcal": make_range(
            lower,
            upper,
        ),
    }


def calculate_tdee(bmr, activity_level):

    if bmr is None:
        return None

    if activity_level not in ACTIVITY_FACTORS:
        return None

    factor_min, factor_max = (
        ACTIVITY_FACTORS[activity_level]
    )

    if bmr["estimate_kcal"] is not None:

        bmr_min = bmr["estimate_kcal"]
        bmr_max = bmr["estimate_kcal"]

    else:

        bmr_min = bmr["range_kcal"]["minimum"]
        bmr_max = bmr["range_kcal"]["maximum"]

    return {
        "activity_level": activity_level,

        "activity_factor": make_range(
            factor_min,
            factor_max,
            2,
        ),

        "estimated_kcal": make_range(
            bmr_min * factor_min,
            bmr_max * factor_max,
        ),
    }


def calculate_protein_target(
    weight_kg,
    goal,
):

    if weight_kg is None or weight_kg <= 0:
        return None

    if goal not in PROTEIN_FACTORS:
        return None

    lower, upper = PROTEIN_FACTORS[goal]

    return {
        "grams_per_kg": make_range(
            lower,
            upper,
            2,
        ),

        "grams_per_day": make_range(
            weight_kg * lower,
            weight_kg * upper,
        ),
    }


def calculate_energy_target(tdee, goal):

    if tdee is None:
        return None

    if goal not in ENERGY_GOALS:
        return None

    lower, upper = ENERGY_GOALS[goal]

    maintenance = tdee["estimated_kcal"]

    return {
        "goal": goal,

        "relative_to_maintenance": make_range(
            lower,
            upper,
            2,
        ),

        "kcal_per_day": make_range(
            maintenance["minimum"] * lower,
            maintenance["maximum"] * upper,
        ),
    }


def calculate_macro_targets(
    energy_target,
    protein_target,
):

    if energy_target is None:
        return None

    if protein_target is None:
        return None

    calories = energy_target["kcal_per_day"]

    protein = protein_target["grams_per_day"]

    calorie_min = calories["minimum"]
    calorie_max = calories["maximum"]

    protein_min = protein["minimum"]
    protein_max = protein["maximum"]

    fat_min = calorie_min * 0.20 / 9
    fat_max = calorie_max * 0.35 / 9

    carbs_min = (
        calorie_min
        - protein_max * 4
        - calorie_min * 0.35
    ) / 4

    carbs_max = (
        calorie_max
        - protein_min * 4
        - calorie_max * 0.20
    ) / 4

    if carbs_min < 0 or carbs_max < 0:

        return {
            "available": False,

            "reason": (
                "Energy and protein ranges do not "
                "support a consistent macro allocation."
            ),
        }

    return {
        "available": True,

        "protein_g": protein,

        "fat_g": make_range(
            fat_min,
            fat_max,
        ),

        "carbohydrate_g": make_range(
            carbs_min,
            carbs_max,
        ),

        "fat_energy_percentage": make_range(
            20,
            35,
        ),

        "independent_ranges": True,

        "note": (
            "These are possible allocation ranges, "
            "not a single meal plan. Their endpoints "
            "must not be combined independently."
        ),
    }


def get_profile(conn, user_id):

    row = conn.execute(
        """
        SELECT
            id,
            date_of_birth,
            gender,
            height_cm,
            goal,
            timezone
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


def get_latest_weight(
    conn,
    user_id,
    reference_date,
):

    row = conn.execute(
        """
        SELECT date, weight_kg
        FROM body_metrics
        WHERE user_id = ?
          AND date <= ?
        ORDER BY date DESC, id DESC
        LIMIT 1
        """,
        (
            user_id,
            reference_date,
        ),
    ).fetchone()

    if row is None:
        return None

    result = dict(row)

    age_days = (
        date.fromisoformat(reference_date)
        - date.fromisoformat(result["date"])
    ).days

    result["age_days"] = age_days

    result["stale"] = (
        age_days > MAX_WEIGHT_AGE_DAYS
    )

    return result


def get_weight_trend(
    conn,
    user_id,
    start_date,
    end_date,
):

    rows = conn.execute(
        """
        SELECT date, weight_kg
        FROM body_metrics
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

    records = [
        dict(row)
        for row in rows
    ]

    result = {
        "measurement_count": len(records),
        "first_measurement": None,
        "latest_measurement": None,
        "observed_change_kg": None,
        "span_days": None,
        "estimated_weekly_change_kg": None,
        "estimated_weekly_change_percentage": None,
        "trend_available": False,
    }

    if not records:
        return result

    first = records[0]
    latest = records[-1]

    result["first_measurement"] = first
    result["latest_measurement"] = latest

    span_days = (
        date.fromisoformat(latest["date"])
        - date.fromisoformat(first["date"])
    ).days

    result["span_days"] = span_days

    if len(records) < 2:
        return result

    result["observed_change_kg"] = rounded(
        latest["weight_kg"]
        - first["weight_kg"]
    )

    if (
        len(records) < 4
        or span_days < MIN_WEIGHT_TREND_SPAN_DAYS
    ):
        return result

    origin = date.fromisoformat(
        first["date"]
    )

    x_values = [
        (
            date.fromisoformat(item["date"])
            - origin
        ).days
        for item in records
    ]

    y_values = [
        item["weight_kg"]
        for item in records
    ]

    x_mean = mean(x_values)
    y_mean = mean(y_values)

    denominator = sum(
        (value - x_mean) ** 2
        for value in x_values
    )

    if denominator == 0:
        return result

    slope = sum(
        (x - x_mean) * (y - y_mean)
        for x, y in zip(
            x_values,
            y_values,
        )
    ) / denominator

    weekly_change = slope * 7

    result.update({
        "trend_available": True,

        "estimated_weekly_change_kg": rounded(
            weekly_change,
            3,
        ),

        "estimated_weekly_change_percentage": (
            rounded(
                weekly_change / y_mean * 100,
                3,
            )
        ),

        "method": (
            "Ordinary least squares regression "
            "of recorded body weight against date."
        ),
    })

    return result


def summarise_meal_day(day, rows):

    result = {
        "date": day,
        "meal_count": len(rows),
        "intake_completeness": "unknown",
        "macro_coverage": {},
    }

    for field in MACRO_FIELDS:

        values = [
            row[field]
            for row in rows
        ]

        result[f"logged_{field}"] = rounded(
            sum_known(values)
        )

        result["macro_coverage"][field] = {
            "known_meals": sum(
                value is not None
                for value in values
            ),

            "total_logged_meals": len(rows),
        }

    confidences = [
        row["confidence"]
        for row in rows
        if row["confidence"] is not None
    ]

    result["mean_reported_confidence"] = (
        rounded(
            average(confidences),
            3,
        )
    )

    result["meals_with_confidence"] = len(
        confidences
    )

    result["legacy_inferred_date_meals"] = sum(
        row["date_basis"] == "legacy_inferred"
        for row in rows
    )

    return result


def get_meal_analysis(
    conn,
    user_id,
    start_date,
    end_date,
):

    rows = conn.execute(
        """
        SELECT
            consumed_date,
            date_basis,
            calories,
            protein,
            carbs,
            fat,
            confidence
        FROM meals
        WHERE user_id = ?
          AND consumed_date BETWEEN ? AND ?
        ORDER BY consumed_date ASC, id ASC
        """,
        (
            user_id,
            start_date,
            end_date,
        ),
    ).fetchall()

    groups = defaultdict(list)

    for row in rows:

        groups[row["consumed_date"]].append(
            dict(row)
        )

    daily_records = [
        summarise_meal_day(day, meals)
        for day, meals in groups.items()
    ]

    period_days = (
        date.fromisoformat(end_date)
        - date.fromisoformat(start_date)
    ).days + 1

    averages = {}

    for field in MACRO_FIELDS:

        comparable_days = [
            item[f"logged_{field}"]
            for item in daily_records
            if (
                item["macro_coverage"][field]["known_meals"]
                == item["meal_count"]
            )
        ]

        averages[field] = {
            "average_logged_amount": rounded(
                average(comparable_days)
            ),

            "days_with_known_values_for_all_logged_meals": (
                len(comparable_days)
            ),
        }

    unknown_date_count = conn.execute(
        """
        SELECT COUNT(*)
        FROM meals
        WHERE user_id = ?
          AND consumed_date IS NULL
        """,
        (user_id,),
    ).fetchone()[0]

    return {
        "period_days": period_days,

        "days_with_meal_records": len(
            daily_records
        ),

        "days_without_meal_records": (
            period_days - len(daily_records)
        ),

        "recording_coverage": rounded(
            len(daily_records) / period_days,
            3,
        ),

        "logged_meal_count": len(rows),

        "undated_meals_excluded": (
            unknown_date_count
        ),

        "averages": averages,

        "latest_day": (
            daily_records[-1]
            if daily_records
            else None
        ),

        "recent_daily_records": (
            daily_records[-14:]
        ),

        "actual_intake_completeness": "unknown",
    }


def get_active_goal_categories(
    conn,
    user_id,
):

    rows = conn.execute(
        """
        SELECT
            id,
            description,
            priority,
            json_extract(
                target_json,
                '$.category'
            ) AS category
        FROM user_goals
        WHERE user_id = ?
          AND status = 'active'
        ORDER BY
            priority IS NULL ASC,
            priority DESC,
            id DESC
        """,
        (user_id,),
    ).fetchall()

    return [
        dict(row)
        for row in rows
    ]


def get_goal_conflicts(goals):

    categories = {
        item["category"]
        for item in goals
    }

    gain = bool(
        categories
        & {"muscle_gain", "weight_gain"}
    )

    loss = bool(
        categories
        & {"fat_loss", "weight_loss"}
    )

    conflicts = []

    if gain and loss:

        conflicts.append({
            "type": "potential_energy_tradeoff",

            "description": (
                "Muscle or weight gain and fat or "
                "weight loss may require competing "
                "energy strategies. Recomposition "
                "may be possible, but the preferred "
                "priority should be discussed."
            ),
        })

    return conflicts


def build_goal_targets(
    goals,
    weight_kg,
    tdee,
):

    categories = []

    for goal in goals:

        category = goal["category"]

        if (
            category in ENERGY_GOALS
            and category not in categories
        ):
            categories.append(category)

    targets = []

    for category in categories:

        energy = calculate_energy_target(
            tdee,
            category,
        )

        protein = calculate_protein_target(
            weight_kg,
            category,
        )

        macros = calculate_macro_targets(
            energy,
            protein,
        )

        targets.append({
            "category": category,
            "energy": energy,
            "protein": protein,
            "macros": macros,
        })

    return targets


def get_nutrition_analysis(
    user_id,
    days=28,
    end_date=None,
    activity_level=None,
    equation_sex=None,
):

    if (
        activity_level is not None
        and (
            not isinstance(activity_level, str)
            or activity_level not in ACTIVITY_FACTORS
        )
    ):

        raise services.InvalidDataError(
            "Invalid activity level"
        )

    if equation_sex not in {
        None,
        "male",
        "female",
    }:

        raise services.InvalidDataError(
            "Invalid equation sex"
        )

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

        profile = get_profile(
            conn,
            user_id,
        )

        age = calculate_age(
            profile["date_of_birth"],
            end_date,
        )

        latest_weight = get_latest_weight(
            conn,
            user_id,
            end_date,
        )

        weight_kg = (
            latest_weight["weight_kg"]
            if latest_weight is not None
            and not latest_weight["stale"]
            else None
        )

        missing_inputs = []

        if age is None:
            missing_inputs.append("age")

        if weight_kg is None:
            missing_inputs.append(
                "recent_body_weight"
            )

        if profile["height_cm"] is None:
            missing_inputs.append("height")

        if activity_level is None:
            missing_inputs.append(
                "overall_activity_level"
            )

        bmr = calculate_bmr(
            weight_kg,
            profile["height_cm"],
            age,
            equation_sex,
        )

        tdee = calculate_tdee(
            bmr,
            activity_level,
        )

        goals = get_active_goal_categories(
            conn,
            user_id,
        )

        conflicts = get_goal_conflicts(
            goals
        )

        if age is None or not 18 <= age <= 100:

            targets = []

            target_status = (
                "adult_age_not_established"
            )

        else:

            targets = build_goal_targets(
                goals,
                weight_kg,
                tdee,
            )

            target_status = (
                "estimated"
                if targets
                else "no_supported_confirmed_goal"
            )

        result = {
            "analysis_period": {
                "start_date": start_date,
                "end_date": end_date,
                "days": days,
            },

            "profile_inputs": {
                "age": age,
                "height_cm": profile["height_cm"],
                "latest_weight": latest_weight,
                "activity_level": activity_level,
                "equation_sex": equation_sex,
            },

            "missing_inputs": missing_inputs,

            "energy_estimates": {
                "bmr": bmr,
                "tdee": tdee,
            },

            "active_goals": goals,

            "potential_goal_conflicts": conflicts,

            "goal_targets": targets,

            "target_status": target_status,

            "automatic_goal_selection": False,

            "weight_trend": get_weight_trend(
                conn,
                user_id,
                start_date,
                end_date,
            ),

            "meal_analysis": get_meal_analysis(
                conn,
                user_id,
                start_date,
                end_date,
            ),

            "methodology": {
                "energy": (
                    "Mifflin-St Jeor resting energy "
                    "estimate with broad activity "
                    "multipliers."
                ),

                "protein": (
                    "Goal-dependent general adult "
                    "sports nutrition ranges."
                ),

                "fat": (
                    "20-35 percent of estimated "
                    "energy intake."
                ),

                "carbohydrate": (
                    "Remaining estimated energy "
                    "after protein and fat allocation."
                ),

                "energy_adjustments": (
                    "Conservative heuristic starting "
                    "ranges, not measured individual "
                    "energy requirements."
                ),
            },

            "limitations": [
                "All nutrition targets are estimates.",

                "Recorded intake is not necessarily "
                "total actual intake.",

                "Missing meal records do not establish "
                "inadequate food intake.",

                "Exercise frequency alone does not "
                "determine total activity level.",

                "Equation sex is not inferred from "
                "gender identity.",

                "Weight measurements older than "
                "30 days are not used for targets.",

                "Body weight changes do not establish "
                "changes in fat or muscle mass.",

                "No automatic selection between "
                "conflicting goals.",

                "Adult general fitness estimates are "
                "not suitable for every medical condition, "
                "pregnancy, eating disorder or adolescent.",

                "Calculated ranges require contextual "
                "safety assessment before recommendation.",

                "No automatic calorie restriction "
                "or diet prescription.",
            ],
        }

        conn.commit()

        return result

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()