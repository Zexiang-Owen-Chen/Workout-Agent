import re
from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    Field,
    ConfigDict,
    field_validator,
    model_validator
)


OnboardingStep = Literal[
    "new",
    "introduced",
    "established"
]


# ============================================================
# Shared validation functions
# ============================================================

def validate_date(value: str) -> str:
    parsed = date.fromisoformat(value)

    if parsed.isoformat() != value:
        raise ValueError("Date must use YYYY-MM-DD format")

    return value


def validate_timestamp(value: str) -> str:
    parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")

    if parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise ValueError("Timestamp must use UTC ISO-8601 format")

    return value


def validate_timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("Invalid timezone")

    return value


def normalize_phone(value: str | None) -> str | None:
    if value is None:
        return None

    value = re.sub(r"[\s()\-]", "", value)

    if value.startswith("00"):
        value = "+" + value[2:]

    if not re.fullmatch(r"\+[1-9][0-9]{1,14}", value):
        raise ValueError(
            "Phone number must include an international country code"
        )

    return value


def validate_time_order(started_at, ended_at):
    if started_at is not None and ended_at is not None:
        if ended_at < started_at:
            raise ValueError("End time cannot precede start time")


# ============================================================
# Base models
# ============================================================

class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        str_strip_whitespace=True,
        allow_inf_nan=False
    )


class UpdateModel(StrictModel):
    @model_validator(mode="after")
    def validate_update(self):
        if not self.model_fields_set:
            raise ValueError("No fields provided for update")

        return self

    def reject_null_fields(self, *fields: str):
        for field in fields:
            if field in self.model_fields_set:
                if getattr(self, field) is None:
                    raise ValueError(f"{field} cannot be null")


# ============================================================
# Users
# ============================================================

class UserCreate(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    date_of_birth: str | None = None
    gender: str | None = Field(default=None, max_length=50)
    height_cm: float | None = Field(default=None, gt=0, le=300)
    goal: str | None = Field(default=None, max_length=2000)
    phone: str | None = Field(default=None, max_length=50)
    handle: str | None = Field(default=None, max_length=100)
    timezone: str = Field(default="Europe/London", max_length=100)
    onboarding_step: OnboardingStep = "new"

    @field_validator("phone")
    @classmethod
    def check_phone(cls, value):
        return normalize_phone(value)

    @field_validator("date_of_birth")
    @classmethod
    def check_birth_date(cls, value):
        if value is not None:
            validate_date(value)

            if date.fromisoformat(value) > date.today():
                raise ValueError("Birth date cannot be in the future")

        return value

    @field_validator("timezone")
    @classmethod
    def check_timezone(cls, value):
        return validate_timezone(value)


class UserUpdate(UpdateModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    date_of_birth: str | None = None
    gender: str | None = Field(default=None, max_length=50)
    height_cm: float | None = Field(default=None, gt=0, le=300)
    goal: str | None = Field(default=None, max_length=2000)
    phone: str | None = Field(default=None, max_length=50)
    handle: str | None = Field(default=None, max_length=100)
    timezone: str | None = Field(default=None, max_length=100)
    onboarding_step: OnboardingStep | None = None

    @field_validator("phone")
    @classmethod
    def check_phone(cls, value):
        return normalize_phone(value)

    @field_validator("date_of_birth")
    @classmethod
    def check_birth_date(cls, value):
        return UserCreate.check_birth_date(value)

    @field_validator("timezone")
    @classmethod
    def check_timezone(cls, value):
        if value is not None:
            validate_timezone(value)

        return value

    @model_validator(mode="after")
    def check_required_fields(self):
        self.reject_null_fields(
            "name",
            "timezone",
            "onboarding_step"
        )

        return self


# ============================================================
# Body metrics
# ============================================================

class BodyMetricCreate(StrictModel):
    date: str
    weight_kg: float = Field(gt=0, le=1000)

    @field_validator("date")
    @classmethod
    def check_date(cls, value):
        return validate_date(value)


class BodyMetricUpdate(UpdateModel):
    date: str | None = None
    weight_kg: float | None = Field(default=None, gt=0, le=1000)

    @field_validator("date")
    @classmethod
    def check_date(cls, value):
        if value is not None:
            validate_date(value)

        return value

    @model_validator(mode="after")
    def check_required_fields(self):
        self.reject_null_fields("date", "weight_kg")
        return self


# ============================================================
# Daily status
# ============================================================

class DailyStatusCreate(StrictModel):
    date: str
    sleep_hours: float | None = Field(default=None, ge=0, le=24)
    fatigue: int | None = Field(default=None, ge=1, le=10)
    recovery: int | None = Field(default=None, ge=1, le=10)
    notes: str | None = Field(default=None, max_length=5000)

    @field_validator("date")
    @classmethod
    def check_date(cls, value):
        return validate_date(value)


class DailyStatusUpdate(UpdateModel):
    date: str | None = None
    sleep_hours: float | None = Field(default=None, ge=0, le=24)
    fatigue: int | None = Field(default=None, ge=1, le=10)
    recovery: int | None = Field(default=None, ge=1, le=10)
    notes: str | None = Field(default=None, max_length=5000)

    @field_validator("date")
    @classmethod
    def check_date(cls, value):
        if value is not None:
            validate_date(value)

        return value

    @model_validator(mode="after")
    def check_required_fields(self):
        self.reject_null_fields("date")
        return self


# ============================================================
# Meals
# ============================================================

MealDateBasis = Literal[
    "user_reported",
    "context_resolved",
    "legacy_inferred",
    "legacy_unknown",
]


class MealCreate(StrictModel):

    logged_at: str | None = None

    consumed_date: str | None = None

    consumed_at: str | None = None

    date_basis: MealDateBasis | None = None

    description: str | None = Field(
        default=None,
        max_length=5000
    )

    calories: float | None = Field(
        default=None,
        ge=0,
        le=50000
    )

    protein: float | None = Field(
        default=None,
        ge=0,
        le=5000
    )

    carbs: float | None = Field(
        default=None,
        ge=0,
        le=5000
    )

    fat: float | None = Field(
        default=None,
        ge=0,
        le=5000
    )

    source: Literal[
        "text",
        "photo",
        "manual"
    ] = "text"

    image_url: str | None = Field(
        default=None,
        max_length=2048
    )

    confidence: float | None = Field(
        default=None,
        ge=0,
        le=1
    )

    @field_validator("logged_at", "consumed_at")
    @classmethod
    def check_timestamp(cls, value):

        if value is not None:
            validate_timestamp(value)

        return value

    @field_validator("consumed_date")
    @classmethod
    def check_consumed_date(cls, value):

        if value is not None:
            validate_date(value)

        return value

    @model_validator(mode="after")
    def check_meal_date(self):

        if (
            self.logged_at is None
            and self.consumed_date is None
            and self.consumed_at is None
        ):

            raise ValueError(
                "A consumption date or timestamp is required"
            )

        return self


class MealUpdate(UpdateModel):

    logged_at: str | None = None

    consumed_date: str | None = None

    consumed_at: str | None = None

    date_basis: MealDateBasis | None = None

    description: str | None = Field(
        default=None,
        max_length=5000
    )

    calories: float | None = Field(
        default=None,
        ge=0,
        le=50000
    )

    protein: float | None = Field(
        default=None,
        ge=0,
        le=5000
    )

    carbs: float | None = Field(
        default=None,
        ge=0,
        le=5000
    )

    fat: float | None = Field(
        default=None,
        ge=0,
        le=5000
    )

    source: Literal[
        "text",
        "photo",
        "manual"
    ] | None = None

    image_url: str | None = Field(
        default=None,
        max_length=2048
    )

    confidence: float | None = Field(
        default=None,
        ge=0,
        le=1
    )

    @field_validator("logged_at", "consumed_at")
    @classmethod
    def check_timestamp(cls, value):

        if value is not None:
            validate_timestamp(value)

        return value

    @field_validator("consumed_date")
    @classmethod
    def check_consumed_date(cls, value):

        if value is not None:
            validate_date(value)

        return value

    @model_validator(mode="after")
    def check_required_fields(self):

        self.reject_null_fields(
            "logged_at",
            "source",
            "date_basis",
            "consumed_date",
        )

        return self

# ============================================================
# Exercises
# ============================================================

class ExerciseCreate(StrictModel):
    name: str = Field(min_length=1, max_length=200)


class ExerciseUpdate(UpdateModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def check_required_fields(self):
        self.reject_null_fields("name")
        return self


# ============================================================
# Workout sessions
# ============================================================

class WorkoutSessionCreate(StrictModel):
    date: str | None = None
    started_at: str | None = None
    ended_at: str | None = None
    session_rpe: float | None = Field(default=None, ge=1, le=10)
    notes: str | None = Field(default=None, max_length=5000)

    @field_validator("date")
    @classmethod
    def check_date(cls, value):
        if value is not None:
            validate_date(value)

        return value

    @field_validator("started_at", "ended_at")
    @classmethod
    def check_timestamp(cls, value):
        if value is not None:
            validate_timestamp(value)

        return value

    @model_validator(mode="after")
    def check_session(self):
        validate_time_order(self.started_at, self.ended_at)

        if (
            self.date is None
            and self.started_at is None
            and self.ended_at is None
        ):
            raise ValueError(
                "A workout date or timestamp is required"
            )

        return self


class WorkoutSessionUpdate(UpdateModel):
    date: str | None = None
    started_at: str | None = None
    ended_at: str | None = None
    session_rpe: float | None = Field(default=None, ge=1, le=10)
    notes: str | None = Field(default=None, max_length=5000)

    @field_validator("date")
    @classmethod
    def check_date(cls, value):
        if value is not None:
            validate_date(value)

        return value

    @field_validator("started_at", "ended_at")
    @classmethod
    def check_timestamp(cls, value):
        if value is not None:
            validate_timestamp(value)

        return value

    @model_validator(mode="after")
    def check_session(self):
        self.reject_null_fields("date")

        validate_time_order(
            self.started_at,
            self.ended_at
        )

        return self


# ============================================================
# Workout sets
# ============================================================

class WorkoutSetCreate(StrictModel):
    session_id: int = Field(gt=0)
    exercise_id: int = Field(gt=0)
    set_number: int = Field(ge=1, le=10000)
    weight_kg: float | None = Field(default=None, ge=0, le=1000)
    reps: int | None = Field(default=None, ge=0, le=10000)
    rpe: float | None = Field(default=None, ge=1, le=10)


class WorkoutSetUpdate(UpdateModel):
    exercise_id: int | None = Field(default=None, gt=0)
    set_number: int | None = Field(default=None, ge=1, le=10000)
    weight_kg: float | None = Field(default=None, ge=0, le=1000)
    reps: int | None = Field(default=None, ge=0, le=10000)
    rpe: float | None = Field(default=None, ge=1, le=10)

    @model_validator(mode="after")
    def check_required_fields(self):
        self.reject_null_fields("exercise_id", "set_number")
        return self


# ============================================================
# Atomic workout operations
# ============================================================

class BatchWorkoutSet(StrictModel):
    exercise_id: int | None = Field(default=None, gt=0)
    exercise_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=200
    )

    weight_kg: float | None = Field(default=None, ge=0, le=1000)
    reps: int | None = Field(default=None, ge=0, le=10000)
    rpe: float | None = Field(default=None, ge=1, le=10)

    @model_validator(mode="after")
    def check_exercise(self):
        if (self.exercise_id is None) == (self.exercise_name is None):
            raise ValueError(
                "Provide exactly one exercise_id or exercise_name"
            )

        return self


class WorkoutBatchCreate(StrictModel):
    operation_key: str = Field(min_length=1, max_length=255)

    session_id: int | None = Field(default=None, gt=0)
    session: WorkoutSessionCreate | None = None

    sets: list[BatchWorkoutSet] = Field(
        min_length=1,
        max_length=200
    )

    @model_validator(mode="after")
    def check_session(self):
        if (self.session_id is None) == (self.session is None):
            raise ValueError(
                "Provide either an existing session_id "
                "or a new session"
            )

        return self


class BatchSetCorrection(StrictModel):
    set_id: int = Field(gt=0)
    changes: WorkoutSetUpdate


class WorkoutBatchCorrection(StrictModel):
    operation_key: str = Field(min_length=1, max_length=255)

    session: WorkoutSessionUpdate | None = None

    sets: list[BatchSetCorrection] = Field(
        default_factory=list,
        max_length=200
    )

    @model_validator(mode="after")
    def check_corrections(self):
        if self.session is None and not self.sets:
            raise ValueError("No corrections provided")

        set_ids = [item.set_id for item in self.sets]

        if len(set_ids) != len(set(set_ids)):
            raise ValueError("Duplicate set IDs in correction batch")

        return self


# ============================================================
# Query filters
# ============================================================

class RecordFilters(StrictModel):
    since: str | None = None
    until: str | None = None
    session_id: int | None = Field(default=None, gt=0)
    exercise_id: int | None = Field(default=None, gt=0)
    order: Literal["asc", "desc"] = "desc"

    @field_validator("since", "until")
    @classmethod
    def check_date(cls, value):
        if value is not None:
            validate_date(value)

        return value

    @model_validator(mode="after")
    def check_range(self):
        if self.since is not None and self.until is not None:
            if self.until < self.since:
                raise ValueError("until cannot precede since")

        return self


# ============================================================
# Messages
# ============================================================

class MessageCreate(StrictModel):
    channel: str | None = Field(default=None, max_length=50)
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=50000)
    external_id: str | None = Field(default=None, max_length=255)


class MessageUpdate(UpdateModel):
    content: str | None = Field(
        default=None,
        min_length=1,
        max_length=50000
    )

    @model_validator(mode="after")
    def check_required_fields(self):
        self.reject_null_fields("content")
        return self


# ============================================================
# Resource-to-model mappings
# ============================================================

CREATE_SCHEMAS = {
    "users": UserCreate,
    "body_metrics": BodyMetricCreate,
    "daily_status": DailyStatusCreate,
    "meals": MealCreate,
    "exercises": ExerciseCreate,
    "workout_sessions": WorkoutSessionCreate,
    "workout_sets": WorkoutSetCreate,
    "messages": MessageCreate
}


UPDATE_SCHEMAS = {
    "users": UserUpdate,
    "body_metrics": BodyMetricUpdate,
    "daily_status": DailyStatusUpdate,
    "meals": MealUpdate,
    "exercises": ExerciseUpdate,
    "workout_sessions": WorkoutSessionUpdate,
    "workout_sets": WorkoutSetUpdate,
    "messages": MessageUpdate
}