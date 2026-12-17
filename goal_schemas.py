from typing import Literal

from pydantic import Field, field_validator, model_validator

from schemas import StrictModel, UpdateModel, validate_date


GoalCategory = Literal[
    "strength",
    "muscle_gain",
    "fat_loss",
    "weight_gain",
    "weight_loss",
    "body_recomposition",
    "endurance",
    "general_fitness",
    "mobility",
    "recovery",
    "habit",
    "other",
]


GoalStatus = Literal[
    "active",
    "paused",
    "achieved",
    "abandoned",
]


GoalMetric = Literal[
    "exercise_weight_kg",
    "estimated_1rm_kg",
    "exercise_reps",
    "body_weight_kg",
    "body_fat_percentage",
    "muscle_mass_kg",
    "weekly_sessions",
    "weekly_training_minutes",
    "daily_protein_g",
    "daily_calories_kcal",
    "sleep_hours",
    "distance_km",
    "duration_seconds",
    "other",
]


GoalDirection = Literal[
    "increase",
    "decrease",
    "maintain",
    "reach",
]


EXERCISE_METRICS = {
    "exercise_weight_kg",
    "estimated_1rm_kg",
    "exercise_reps",
}


METRIC_LIMITS = {
    "exercise_weight_kg": (0, 1000),
    "estimated_1rm_kg": (0, 1000),
    "exercise_reps": (0, 10000),
    "body_weight_kg": (0.1, 1000),
    "body_fat_percentage": (0, 100),
    "muscle_mass_kg": (0.1, 1000),
    "weekly_sessions": (0, 168),
    "weekly_training_minutes": (0, 10080),
    "daily_protein_g": (0, 5000),
    "daily_calories_kcal": (0, 50000),
    "sleep_hours": (0, 24),
    "distance_km": (0, 10000),
    "duration_seconds": (0, 31536000),
}


class GoalTarget(StrictModel):

    category: GoalCategory = "other"

    metric: GoalMetric | None = None

    direction: GoalDirection | None = None

    exercise_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
    )

    metric_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
    )

    baseline_value: float | None = None

    target_value: float | None = None

    target_min: float | None = None

    target_max: float | None = None

    baseline_date: str | None = None

    target_date: str | None = None

    target_reps: int | None = Field(
        default=None,
        ge=1,
        le=10000,
    )

    target_sets: int | None = Field(
        default=None,
        ge=1,
        le=200,
    )

    constraints: list[str] = Field(
        default_factory=list,
        max_length=20,
    )

    notes: str | None = Field(
        default=None,
        max_length=2000,
    )

    @field_validator(
        "baseline_date",
        "target_date",
    )
    @classmethod
    def check_date(cls, value):

        if value is not None:
            validate_date(value)

        return value

    @field_validator("constraints")
    @classmethod
    def check_constraints(cls, values):

        cleaned = []

        for value in values:

            value = value.strip()

            if not value:
                raise ValueError(
                    "Goal constraints cannot be empty"
                )

            if len(value) > 500:
                raise ValueError(
                    "Goal constraint is too long"
                )

            if value not in cleaned:
                cleaned.append(value)

        return cleaned

    @model_validator(mode="after")
    def check_target(self):

        numeric_values = (
            self.baseline_value,
            self.target_value,
            self.target_min,
            self.target_max,
        )

        if (
            self.metric is None
            and any(
                value is not None
                for value in numeric_values
            )
        ):
            raise ValueError(
                "Numeric targets require a metric"
            )

        if (
            self.metric == "other"
            and self.metric_name is None
        ):
            raise ValueError(
                "Custom metrics require metric_name"
            )

        if (
            self.metric != "other"
            and self.metric_name is not None
        ):
            raise ValueError(
                "metric_name is reserved for custom metrics"
            )

        if (
            self.metric in EXERCISE_METRICS
            and self.exercise_name is None
        ):
            raise ValueError(
                "Exercise targets require exercise_name"
            )

        if (
            self.target_reps is not None
            or self.target_sets is not None
        ) and self.metric not in EXERCISE_METRICS:

            raise ValueError(
                "Target reps and sets require an exercise metric"
            )

        if self.metric in METRIC_LIMITS:

            minimum, maximum = METRIC_LIMITS[
                self.metric
            ]

            for value in numeric_values:

                if value is None:
                    continue

                if not minimum <= value <= maximum:

                    raise ValueError(
                        f"Invalid value for {self.metric}"
                    )

        if (
            self.target_min is not None
            and self.target_max is not None
            and self.target_min > self.target_max
        ):
            raise ValueError(
                "target_min cannot exceed target_max"
            )

        if self.target_value is not None:

            if (
                self.target_min is not None
                and self.target_value < self.target_min
            ):
                raise ValueError(
                    "target_value is below target_min"
                )

            if (
                self.target_max is not None
                and self.target_value > self.target_max
            ):
                raise ValueError(
                    "target_value exceeds target_max"
                )

        if (
            self.baseline_date is not None
            and self.target_date is not None
            and self.target_date < self.baseline_date
        ):
            raise ValueError(
                "Target date cannot precede baseline date"
            )

        return self


class GoalCreate(StrictModel):

    description: str = Field(
        min_length=1,
        max_length=2000,
    )

    priority: int | None = Field(
        default=None,
        ge=1,
        le=10,
    )

    target: GoalTarget | None = None


class GoalUpdate(UpdateModel):

    description: str | None = Field(
        default=None,
        min_length=1,
        max_length=2000,
    )

    priority: int | None = Field(
        default=None,
        ge=1,
        le=10,
    )

    status: GoalStatus | None = None

    target: GoalTarget | None = None

    @model_validator(mode="after")
    def check_required_fields(self):

        self.reject_null_fields(
            "description",
            "status",
        )

        return self


class GoalRevision(StrictModel):

    goal_id: int = Field(gt=0)

    expected_revision: str = Field(
        min_length=64,
        max_length=64,
        pattern=r"^[a-f0-9]{64}$",
    )

    changes: GoalUpdate


class GoalQuery(StrictModel):

    status: GoalStatus | None = "active"

    category: GoalCategory | None = None

    search: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
    )

    limit: int = Field(
        default=30,
        ge=1,
        le=100,
    )

    offset: int = Field(
        default=0,
        ge=0,
    )