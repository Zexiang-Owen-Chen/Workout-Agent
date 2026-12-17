import math


NUTRITION_FIELDS = frozenset({
    "calories",
    "protein",
    "carbs",
    "fat",
})

ABSOLUTE_TOLERANCE_KCAL = 30.0
RELATIVE_TOLERANCE = 0.10


def calculate_macro_energy(protein, carbs, fat):

    return (
        protein * 4
        + carbs * 4
        + fat * 9
    )


def assess_nutrition(data):

    values = {
        field: data.get(field)
        for field in NUTRITION_FIELDS
    }

    for field, value in values.items():

        if value is None:
            continue

        if (
            type(value) not in (int, float)
            or not math.isfinite(value)
            or value < 0
        ):

            raise ValueError(
                f"Invalid nutrition value: {field}"
            )

    if any(
        value is None
        for value in values.values()
    ):

        return {
            "status": "incomplete",
            "macro_energy_kcal": None,
        }

    expected = calculate_macro_energy(
        values["protein"],
        values["carbs"],
        values["fat"],
    )

    reported = values["calories"]

    difference = abs(
        expected - reported
    )

    tolerance = max(
        ABSOLUTE_TOLERANCE_KCAL,
        RELATIVE_TOLERANCE * max(
            expected,
            reported,
        ),
    )

    return {
        "status": (
            "consistent"
            if difference <= tolerance
            else "inconsistent"
        ),
        "macro_energy_kcal": round(expected, 2),
        "reported_calories": reported,
        "difference_kcal": round(difference, 2),
        "tolerance_kcal": round(tolerance, 2),
    }


def validate_nutrition_estimate(data):

    result = assess_nutrition(data)

    if result["status"] == "inconsistent":

        raise ValueError(
            "Nutrition estimate is inconsistent: "
            f"reported energy is "
            f"{result['reported_calories']} kcal, "
            f"but protein, carbs and fat imply "
            f"approximately "
            f"{result['macro_energy_kcal']} kcal. "
            "Recheck all estimated values and assumptions. "
            "Do not blindly replace calories. "
            "Preserve explicitly reported label values "
            "and leave unsupported estimates unknown."
        )

    return result
