from schemas import StrictModel

from preference_schemas import PreferenceUpdate

from agent_memory_tools import verify_context

import preference_operations


class PreferenceQuery(StrictModel):

    pass


PREFERENCE_TOOL_MODELS = {
    "get_preferences": PreferenceQuery,
    "update_preferences": PreferenceUpdate,
}


PREFERENCE_WRITE_TOOLS = {
    "update_preferences",
}


PREFERENCE_TOOL_DESCRIPTIONS = {

    "get_preferences": (
        "Retrieve the current user's communication "
        "preferences and proactive contact permissions. "
        "Check existing preferences before changing them. "
        "Proactive contact is disabled by default."
    ),

    "update_preferences": (
        "Update confirmed communication preferences. "
        "Enable proactive contact only after explicit "
        "user consent. Never infer consent from silence, "
        "fitness goals or ordinary conversation. "
        "Disable proactive contact immediately when the "
        "user withdraws permission. "
        "Nutrition reminders require separate permission. "
        "Preferred contact time uses the user's local "
        "timezone and HH:MM format. "
        "A null preferred contact time clears that preference. "
        "Do not invent or silently change preferences. "
        "Enabling proactive contact does not schedule "
        "a specific reminder."
    ),
}


def get_preferences(context, arguments):

    verify_context(context)

    result = preference_operations.get_preferences(
        context.user_id
    )

    result.pop("user_id", None)

    return result


def update_preferences(context, arguments):

    verify_context(context)

    result = preference_operations.update_preferences(
        context.user_id,
        context.message_id,
        context.operation_key(
            "update_preferences"
        ),
        arguments.model_dump(
            exclude_unset=True
        ),
    )

    for key in (
        "preferences",
        "previous_preferences",
    ):

        result[key].pop("user_id", None)

    return result


PREFERENCE_TOOL_HANDLERS = {
    "get_preferences": get_preferences,
    "update_preferences": update_preferences,
}