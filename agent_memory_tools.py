import database
import services
import memory_operations

from typing import Literal

from memory_schemas import (
    MemoryCreate,
    MemoryRevision,
    MemoryRetraction,
    MemoryQuery,
)


class AgentMemoryCreate(MemoryCreate):

    evidence_type: Literal[
        "user_reported",
        "inferred",
    ]


class AgentMemoryRevision(MemoryRevision):

    evidence_type: Literal[
        "user_reported",
        "inferred",
    ]


MEMORY_TOOL_MODELS = {
    "query_memories": MemoryQuery,
    "remember": AgentMemoryCreate,
    "revise_memory": AgentMemoryRevision,
    "retract_memory": MemoryRetraction,
}


MEMORY_WRITE_TOOLS = {
    "remember",
    "revise_memory",
    "retract_memory",
}


MEMORY_TOOL_DESCRIPTIONS = {

    "query_memories": (
        "Retrieve the current user's long-term fitness "
        "memories. Filter by category, stable memory key, "
        "status or search terms. Active memories are "
        "the default. Retrieve existing memories before "
        "revising or retracting them. Historical memories "
        "must not be treated as current facts."
    ),

    "remember": (
        "Save genuinely useful long-term information about "
        "the current user. Use a stable descriptive English "
        "snake_case memory key. Save confirmed preferences, "
        "habits and relevant lifestyle constraints. "
        "Distinguish explicit user statements from inference. "
        "Inferences require confidence and sufficient evidence. "
        "Do not save temporary events as permanent traits. "
        "Do not duplicate structured workout or meal records. "
        "Do not save unrelated personal information. "
        "Do not recreate retracted memories automatically."
    ),

    "revise_memory": (
        "Revise an existing long-term memory using its latest "
        "memory ID. Preserve its category and memory key. "
        "Retrieve the existing memory before revising it. "
        "Use newer evidence and preserve historical versions. "
        "Never replace confirmed facts with weaker inference. "
        "Restore a retracted memory only when the user "
        "explicitly requests or authorises restoration."
    ),

    "retract_memory": (
        "Stop using an existing memory that the user has "
        "withdrawn, rejected or explicitly asked you not "
        "to remember. Retrieve the relevant active memory "
        "first. Retraction is not permanent data deletion. "
        "Never claim that all historical copies were deleted."
    ),
}


def verify_context(context):

    conn = database.get_connection()

    try:

        memory_operations.verify_source_message(
            conn,
            context.user_id,
            context.message_id,
        )

    finally:

        conn.close()


def query_memories(context, arguments):

    verify_context(context)

    return memory_operations.query_memories(
        context.user_id,
        arguments.model_dump(),
    )


def remember(context, arguments):

    return memory_operations.remember(
        context.user_id,
        context.message_id,
        context.operation_key("remember"),
        arguments.model_dump(),
    )


def revise_memory(context, arguments):

    return memory_operations.revise_memory(
        context.user_id,
        context.message_id,
        context.operation_key("revise_memory"),
        arguments.model_dump(),
    )


def retract_memory(context, arguments):

    return memory_operations.retract_memory(
        context.user_id,
        context.message_id,
        context.operation_key("retract_memory"),
        arguments.model_dump(),
    )


MEMORY_TOOL_HANDLERS = {
    "query_memories": query_memories,
    "remember": remember,
    "revise_memory": revise_memory,
    "retract_memory": retract_memory,
}