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
    phone: str | None = Field(
        default=None,
        pattern=r"^\+[1-9][0-9]{1,14}$"
    )
    handle: str | None = Field(default=None, max_length=100)
    timezone: str = Field(default="Europe/London", max_length=100)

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
    phone: str | None = Field(
        default=None,
        pattern=r"^\+[1-9][0-9]{1,14}$"
    )
    handle: str | None = Field(default=None, max_length=100)
    timezone: str | None = Field(default=None, max_length=100)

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
        self.reject_null_fields("name", "timezone")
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

class MealCreate(StrictModel):
    logged_at: str
    description: str | None = Field(default=None, max_length=5000)
    calories: float | None = Field(default=None, ge=0)
    protein: float | None = Field(default=None, ge=0)
    carbs: float | None = Field(default=None, ge=0)
    fat: float | None = Field(default=None, ge=0)
    source: Literal["text", "photo", "manual"] = "text"
    image_url: str | None = Field(default=None, max_length=2048)
    confidence: float | None = Field(default=None, ge=0, le=1)

    @field_validator("logged_at")
    @classmethod
    def check_timestamp(cls, value):
        return validate_timestamp(value)


class MealUpdate(UpdateModel):
    logged_at: str | None = None
    description: str | None = Field(default=None, max_length=5000)
    calories: float | None = Field(default=None, ge=0)
    protein: float | None = Field(default=None, ge=0)
    carbs: float | None = Field(default=None, ge=0)
    fat: float | None = Field(default=None, ge=0)
    source: Literal["text", "photo", "manual"] | None = None
    image_url: str | None = Field(default=None, max_length=2048)
    confidence: float | None = Field(default=None, ge=0, le=1)

    @field_validator("logged_at")
    @classmethod
    def check_timestamp(cls, value):
        if value is not None:
            validate_timestamp(value)

        return value

    @model_validator(mode="after")
    def check_required_fields(self):
        self.reject_null_fields("logged_at", "source")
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
    started_at: str
    ended_at: str | None = None
    session_rpe: float | None = Field(default=None, ge=1, le=10)
    notes: str | None = Field(default=None, max_length=5000)

    @field_validator("started_at", "ended_at")
    @classmethod
    def check_timestamp(cls, value):
        if value is not None:
            validate_timestamp(value)

        return value

    @model_validator(mode="after")
    def check_time_order(self):
        if self.ended_at is not None:
            if self.ended_at < self.started_at:
                raise ValueError("End time cannot precede start time")

        return self


class WorkoutSessionUpdate(UpdateModel):
    started_at: str | None = None
    ended_at: str | None = None
    session_rpe: float | None = Field(default=None, ge=1, le=10)
    notes: str | None = Field(default=None, max_length=5000)

    @field_validator("started_at", "ended_at")
    @classmethod
    def check_timestamp(cls, value):
        if value is not None:
            validate_timestamp(value)

        return value

    @model_validator(mode="after")
    def check_required_fields(self):
        self.reject_null_fields("started_at")

        if self.started_at is not None and self.ended_at is not None:
            if self.ended_at < self.started_at:
                raise ValueError("End time cannot precede start time")

        return self


# ============================================================
# Workout sets
# ============================================================

class WorkoutSetCreate(StrictModel):
    session_id: int = Field(gt=0)
    exercise_id: int = Field(gt=0)
    set_number: int = Field(ge=1)
    weight_kg: float | None = Field(default=None, ge=0)
    reps: int | None = Field(default=None, ge=0)
    rpe: float | None = Field(default=None, ge=1, le=10)


class WorkoutSetUpdate(UpdateModel):
    exercise_id: int | None = Field(default=None, gt=0)
    set_number: int | None = Field(default=None, ge=1)
    weight_kg: float | None = Field(default=None, ge=0)
    reps: int | None = Field(default=None, ge=0)
    rpe: float | None = Field(default=None, ge=1, le=10)

    @model_validator(mode="after")
    def check_required_fields(self):
        self.reject_null_fields("exercise_id", "set_number")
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
    content: str | None = Field(default=None, min_length=1, max_length=50000)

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