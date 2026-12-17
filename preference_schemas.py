import re

from pydantic import field_validator, model_validator

from schemas import UpdateModel


class PreferenceUpdate(UpdateModel):

    proactive_enabled: bool | None = None

    nutrition_reminders_enabled: bool | None = None

    preferred_contact_time: str | None = None

    @field_validator("preferred_contact_time")
    @classmethod
    def validate_contact_time(cls, value):

        if value is None:
            return None

        if not re.fullmatch(
            r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",
            value,
        ):
            raise ValueError(
                "Contact time must use HH:MM format"
            )

        hour = int(value[:2])

        if hour < 8 or hour >= 22:

            raise ValueError(
                "Preferred contact time must be "
                "between 08:00 and 21:59"
            )

        return value

    @model_validator(mode="after")
    def validate_preferences(self):

        self.reject_null_fields(
            "proactive_enabled",
            "nutrition_reminders_enabled",
        )

        return self