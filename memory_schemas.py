from typing import Literal

from pydantic import (
    Field,
    field_validator,
    model_validator,
)

from schemas import StrictModel


MemoryCategory = Literal[
    "training",
    "nutrition",
    "recovery",
    "lifestyle",
    "goals",
    "preferences",
    "communication",
    "individual_response",
]


MemoryEvidence = Literal[
    "user_reported",
    "observed",
    "inferred",
]


MemoryStatus = Literal[
    "active",
    "superseded",
    "retracted",
]


class MemoryCreate(StrictModel):

    category: MemoryCategory

    memory_key: str = Field(
        min_length=1,
        max_length=100,
        pattern=r"^[a-z][a-z0-9_]*$",
    )

    content: str = Field(
        min_length=1,
        max_length=2000,
    )

    evidence_type: MemoryEvidence

    confidence: float | None = Field(
        default=None,
        ge=0,
        le=1,
    )

    @field_validator("memory_key", mode="before")
    @classmethod
    def normalize_key(cls, value):

        if isinstance(value, str):

            return value.strip().lower()

        return value

    @field_validator("content", mode="before")
    @classmethod
    def normalize_content(cls, value):

        if isinstance(value, str):

            return value.strip()

        return value

    @model_validator(mode="after")
    def validate_evidence(self):

        if self.evidence_type == "inferred":

            if self.confidence is None:

                raise ValueError(
                    "Inferred memories require confidence"
                )

        return self


class MemoryRevision(MemoryCreate):

    expected_memory_id: int = Field(gt=0)


class MemoryRetraction(StrictModel):

    memory_id: int = Field(gt=0)


class MemoryQuery(StrictModel):

    category: MemoryCategory | None = None

    memory_key: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        pattern=r"^[a-z][a-z0-9_]*$",
    )

    status: MemoryStatus = "active"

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

    @field_validator(
        "memory_key",
        "search",
        mode="before",
    )
    @classmethod
    def normalize_query(cls, value):

        if isinstance(value, str):

            return value.strip()

        return value