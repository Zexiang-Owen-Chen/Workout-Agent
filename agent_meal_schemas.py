from typing import Literal

from pydantic import model_validator

from schemas import MealCreate, MealUpdate


AgentDateBasis = Literal[
    "user_reported",
    "context_resolved",
]


class AgentMealCreate(MealCreate):

    date_basis: AgentDateBasis | None = None

    @model_validator(mode="after")
    def validate_agent_meal(self):

        if "logged_at" in self.model_fields_set:
            raise ValueError(
                "Recording time is controlled by the server"
            )

        if self.consumed_date is None and self.consumed_at is None:
            raise ValueError(
                "Provide a consumption date or confirmed "
                "consumption timestamp"
            )

        if not self.description:
            raise ValueError(
                "A meal description is required"
            )

        return self


class AgentMealUpdate(MealUpdate):

    date_basis: AgentDateBasis | None = None

    @model_validator(mode="after")
    def validate_agent_correction(self):

        if "logged_at" in self.model_fields_set:
            raise ValueError(
                "Original recording time cannot be changed"
            )

        if not self.model_fields_set:
            raise ValueError(
                "No meal corrections provided"
            )

        if "date_basis" in self.model_fields_set:

            temporal_fields = {
                "consumed_date",
                "consumed_at",
            }

            if not temporal_fields & self.model_fields_set:
                raise ValueError(
                    "Date basis cannot be changed independently"
                )

        return self