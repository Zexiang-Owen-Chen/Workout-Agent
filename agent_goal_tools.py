import goal_operations

from agent_memory_tools import verify_context

from goal_schemas import (
    GoalCreate,
    GoalQuery,
    GoalRevision,
)


GOAL_TOOL_MODELS = {
    "query_goals": GoalQuery,
    "create_goal": GoalCreate,
    "revise_goal": GoalRevision,
}


GOAL_WRITE_TOOLS = {
    "create_goal",
    "revise_goal",
}


GOAL_TOOL_DESCRIPTIONS = {

    "query_goals": (
        "Retrieve the current user's confirmed fitness goals. "
        "Supports status, category, search and pagination. "
        "Active goals are returned by default. "
        "Set status to null to retrieve all statuses. "
        "Priority ranges from 1 to 10, with 10 highest. "
        "Null priority means the user has not established "
        "a priority. Retrieve existing goals before creating "
        "or revising goals. Legacy profile goals require "
        "confirmation before migration into structured goals."
    ),

    "create_goal": (
        "Create a confirmed long-term fitness goal. "
        "Only use when the user's intention is clear. "
        "Do not create goals from hypothetical questions, "
        "temporary interests or your own recommendations. "
        "Retrieve existing goals first. "
        "Avoid duplicate goals. "
        "Do not invent target values, deadlines or priorities. "
        "Qualitative goals are supported. "
        "Leave unknown priorities and targets unset. "
        "Do not silently replace existing goals."
    ),

    "revise_goal": (
        "Revise an existing confirmed fitness goal. "
        "Retrieve its latest ID and revision fingerprint first. "
        "Only modify fields supported by clear user intent. "
        "Do not independently pause, abandon, achieve, "
        "reactivate or reprioritise goals. "
        "Omit unchanged fields. "
        "If changing target, provide the complete intended "
        "replacement target, preserving unrelated information. "
        "Explicit null clears priority or target. "
        "Never clear description or status. "
        "When a revision conflicts, retrieve the latest goal "
        "before considering another change."
    ),
}


def query_goals(context, arguments):

    verify_context(context)

    return goal_operations.query_goals(
        context.user_id,
        arguments.model_dump(),
    )


def create_goal(context, arguments):

    verify_context(context)

    return goal_operations.create_goal(
        context.user_id,
        context.message_id,
        context.operation_key("create_goal"),
        arguments.model_dump(),
    )


def revise_goal(context, arguments):

    verify_context(context)

    return goal_operations.revise_goal(
        context.user_id,
        context.message_id,
        context.operation_key("revise_goal"),
        arguments.model_dump(
            exclude_unset=True
        ),
    )


GOAL_TOOL_HANDLERS = {
    "query_goals": query_goals,
    "create_goal": create_goal,
    "revise_goal": revise_goal,
}