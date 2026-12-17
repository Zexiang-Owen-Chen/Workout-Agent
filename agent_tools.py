import hashlib
import json

from datetime import datetime, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, ValidationError

import database
import services
import agent_operations

from agent_video_tools import (
    VIDEO_TOOL_MODELS,
    VIDEO_TOOL_DESCRIPTIONS,
    VIDEO_TOOL_HANDLERS,
    VIDEO_WRITE_TOOLS,
)

from agent_science_tools import (
    SCIENCE_TOOL_MODELS,
    SCIENCE_TOOL_DESCRIPTIONS,
    SCIENCE_TOOL_HANDLERS,
)

from agent_preference_tools import (
    PREFERENCE_TOOL_MODELS,
    PREFERENCE_TOOL_DESCRIPTIONS,
    PREFERENCE_TOOL_HANDLERS,
    PREFERENCE_WRITE_TOOLS,
)

from agent_goal_tools import (
    GOAL_TOOL_MODELS,
    GOAL_TOOL_DESCRIPTIONS,
    GOAL_TOOL_HANDLERS,
    GOAL_WRITE_TOOLS,
)

from agent_analytics_tools import (
    ANALYTICS_TOOL_MODELS,
    ANALYTICS_TOOL_DESCRIPTIONS,
    ANALYTICS_TOOL_HANDLERS,
)

from agent_memory_tools import (
    MEMORY_TOOL_MODELS,
    MEMORY_TOOL_DESCRIPTIONS,
    MEMORY_TOOL_HANDLERS,
    MEMORY_WRITE_TOOLS,
)

from agent_meal_schemas import (
    AgentMealCreate,
    AgentMealUpdate,
)

from schemas import (
    StrictModel,
    RecordFilters,
    WorkoutBatchCreate,
    WorkoutBatchCorrection,
    BodyMetricCreate,
    DailyStatusCreate,
    UserUpdate,
    MealCreate,
    MealUpdate,
    validate_date,
)


# ============================================================
# Tool argument models
# ============================================================

class EmptyArguments(StrictModel):
    pass


class DailySummaryArguments(StrictModel):
    date: str


class RecordQueryArguments(StrictModel):

    resource: Literal[
        "body_metrics",
        "daily_status",
        "meals",
        "workout_sessions",
        "workout_sets",
    ]

    limit: int = Field(default=30, ge=1, le=100)
    offset: int = Field(default=0, ge=0)

    filters: RecordFilters = Field(
        default_factory=RecordFilters
    )


class CreateWorkoutArguments(WorkoutBatchCreate):

    operation_key: str = Field(
        default="internal",
        exclude=True,
    )


class CorrectWorkoutArguments(WorkoutBatchCorrection):

    operation_key: str = Field(
        default="internal",
        exclude=True,
    )

    session_id: int = Field(gt=0)


class UpdateProfileArguments(StrictModel):

    changes: UserUpdate


class RecordBodyWeightArguments(BodyMetricCreate):
    pass


class RecordDailyStatusArguments(DailyStatusCreate):
    pass


class RecordMealArguments(StrictModel):

    meal: AgentMealCreate


class CorrectMealArguments(StrictModel):

    meal_id: int = Field(gt=0)
    changes: AgentMealUpdate


class LegacyRecordMealArguments(StrictModel):

    meal: MealCreate


class LegacyCorrectMealArguments(StrictModel):

    meal_id: int = Field(gt=0)
    changes: MealUpdate


# ============================================================
# Tool definitions
# ============================================================

TOOL_MODELS = {
    "get_user_profile": EmptyArguments,
    "get_current_time": EmptyArguments,
    "get_daily_summary": DailySummaryArguments,
    "query_records": RecordQueryArguments,
    "record_workout": CreateWorkoutArguments,
    "correct_workout": CorrectWorkoutArguments,
    "update_profile": UpdateProfileArguments,
    "record_body_weight": RecordBodyWeightArguments,
    "record_daily_status": RecordDailyStatusArguments,
    "record_meal": RecordMealArguments,
    "correct_meal": CorrectMealArguments,
    "get_completed_operations": EmptyArguments,
}


LEGACY_TOOL_MODELS = {
    "record_meal": LegacyRecordMealArguments,
    "correct_meal": LegacyCorrectMealArguments,
}


TOOL_DESCRIPTIONS = {

    "get_user_profile": (
        "Retrieve the current user's fitness profile, "
        "goals and onboarding state."
    ),

    "get_current_time": (
        "Retrieve current UTC time, the user's local time, "
        "and the incoming message's local date. Resolve "
        "relative dates using the message's local date."
    ),

    "get_daily_summary": (
        "Retrieve combined workout, nutrition, body metrics, "
        "sleep, fatigue and recovery records for a local date. "
        "Nutrition is grouped by actual consumption date. "
        "Logged intake may be incomplete."
    ),

    "query_records": (
        "Retrieve historical records belonging to the current "
        "user. Supports date ranges, pagination and relevant "
        "session or exercise filters. Retrieve records before "
        "making corrections. Meal date filters refer to "
        "actual consumption dates."
    ),

    "record_workout": (
        "Record completed workout sets atomically. Create a "
        "new session or append to an existing session. "
        "Represent each completed set separately. "
        "Never record planned workouts."
    ),

    "correct_workout": (
        "Correct an existing workout session or its sets "
        "atomically. Retrieve the relevant records first."
    ),

    "update_profile": (
        "Update confirmed personal profile information. "
        "Only include fields supported by the user's statements. "
        "Do not change phone numbers or contact handles. "
        "Use dedicated goal tools for fitness goal changes."
    ),

    "record_body_weight": (
        "Record or correct the user's reported body weight "
        "for a specified local date. Weight is in kilograms."
    ),

    "record_daily_status": (
        "Record or supplement sleep, fatigue, recovery and "
        "daily notes for a specified local date. "
        "Only include known fields. Do not invent scores. "
        "Omit fields that should remain unchanged."
    ),

    "record_meal": (
        "Record food that the user has actually consumed. "
        "Provide consumed_date as the user's local calendar "
        "date, or consumed_at as a confirmed UTC timestamp. "
        "Exact consumption time is optional. "
        "Resolve relative dates using the incoming message's "
        "local date. Use user_reported for explicitly reported "
        "calendar dates and context_resolved for dates resolved "
        "from relative language or conversation context. "
        "Never provide logged_at. The server controls it. "
        "Do not invent consumption times, portion sizes or "
        "nutritional values. Leave unsupported values unknown. "
        "Never record planned or hypothetical meals. "
        "For estimated nutrition, calculate approximate "
        "energy using 4 kcal per gram of protein and carbs "
        "and 9 kcal per gram of fat. Check consistency "
        "before recording. Distinguish raw and cooked "
        "weights when relevant. State important assumptions. "
        "Preserve user-reported nutrition label values. "
        "If the returned nutrition_consistency status is "
        "inconsistent, review the evidence and correct "
        "the existing record if the values were estimated. "
        "Do not create another meal. Never silently change "
        "explicitly reported label values."
    ),

    "correct_meal": (
        "Correct an existing meal after retrieving the relevant "
        "record. Preserve unrelated fields. Correct the actual "
        "consumption date or timestamp when necessary. "
        "Never modify the original recording timestamp. "
        "Do not create a duplicate meal for a correction. "
        "Recheck the complete nutrition values after "
        "correction. Preserve reported label values. "
        "If estimates remain inconsistent, explain "
        "the uncertainty rather than claiming precision."
    ),

    "get_completed_operations": (
        "Retrieve successful write operations already performed "
        "for the current incoming message. Use this to avoid "
        "duplicating writes during processing retries."
    ),
}


WRITE_TOOLS = {
    "record_workout",
    "correct_workout",
    "update_profile",
    "record_body_weight",
    "record_daily_status",
    "record_meal",
    "correct_meal",
}


MEAL_TOOLS = {
    "record_meal",
    "correct_meal",
}


RESERVED_FIELDS = {
    "user_id",
    "operation_key",
    "phone",
    "handle",
    "image_url",
    "source",
    "source_message_id",
    "supersedes_id",
}


# ============================================================
# Tool schema preparation
# ============================================================

def remove_forbidden_properties(
    node,
    forbidden_fields=None,
):

    if forbidden_fields is None:
        forbidden_fields = RESERVED_FIELDS

    if isinstance(node, dict):

        properties = node.get("properties")

        if isinstance(properties, dict):

            for field in forbidden_fields:

                properties.pop(field, None)

                if "required" in node:

                    node["required"] = [
                        item
                        for item in node["required"]
                        if item != field
                    ]

        for value in node.values():

            remove_forbidden_properties(
                value,
                forbidden_fields,
            )

    elif isinstance(node, list):

        for value in node:

            remove_forbidden_properties(
                value,
                forbidden_fields,
            )


def build_tool_definition(name: str) -> dict:

    parameters = TOOL_MODELS[name].model_json_schema()

    forbidden_fields = set(RESERVED_FIELDS)

    if name in MEAL_TOOLS:

        forbidden_fields.add("logged_at")

    if name == "update_profile":

        forbidden_fields.add("goal")

    remove_forbidden_properties(
        parameters,
        forbidden_fields,
    )

    return {
        "type": "function",
        "function": {
            "name": name,
            "description": TOOL_DESCRIPTIONS[name],
            "parameters": parameters,
        },
    }


TOOL_MODELS.update(MEMORY_TOOL_MODELS)

TOOL_DESCRIPTIONS.update(
    MEMORY_TOOL_DESCRIPTIONS
)

WRITE_TOOLS.update(MEMORY_WRITE_TOOLS)

TOOL_MODELS.update(ANALYTICS_TOOL_MODELS)

TOOL_DESCRIPTIONS.update(
    ANALYTICS_TOOL_DESCRIPTIONS
)

TOOL_MODELS.update(GOAL_TOOL_MODELS)

TOOL_DESCRIPTIONS.update(
    GOAL_TOOL_DESCRIPTIONS
)

WRITE_TOOLS.update(GOAL_WRITE_TOOLS)

TOOL_MODELS.update(PREFERENCE_TOOL_MODELS)

TOOL_DESCRIPTIONS.update(
    PREFERENCE_TOOL_DESCRIPTIONS
)

WRITE_TOOLS.update(PREFERENCE_WRITE_TOOLS)

TOOL_MODELS.update(
    SCIENCE_TOOL_MODELS
)

TOOL_DESCRIPTIONS.update(
    SCIENCE_TOOL_DESCRIPTIONS
)

TOOL_MODELS.update(VIDEO_TOOL_MODELS)

TOOL_DESCRIPTIONS.update(VIDEO_TOOL_DESCRIPTIONS)

WRITE_TOOLS.update(VIDEO_WRITE_TOOLS)

TOOLS = [
    build_tool_definition(name)
    for name in TOOL_MODELS
]


# ============================================================
# Trusted execution context
# ============================================================

class ToolContext:

    def __init__(
        self,
        user_id: int,
        message_id: int,
        tool_call_id: str | None = None,
    ):

        if type(user_id) is not int or user_id <= 0:

            raise ValueError("Invalid user ID")

        if type(message_id) is not int or message_id <= 0:

            raise ValueError("Invalid message ID")

        if tool_call_id is not None:

            if (
                not isinstance(tool_call_id, str)
                or not tool_call_id.strip()
                or len(tool_call_id) > 255
            ):

                raise ValueError("Invalid tool call ID")

        self.user_id = user_id
        self.message_id = message_id
        self.tool_call_id = tool_call_id

    def for_tool_call(
        self,
        tool_call_id: str,
    ) -> "ToolContext":

        return ToolContext(
            user_id=self.user_id,
            message_id=self.message_id,
            tool_call_id=tool_call_id,
        )

    def operation_key(
        self,
        tool_name: str,
    ) -> str:

        if self.tool_call_id is None:

            raw_key = (
                f"agent:v1:"
                f"{self.user_id}:"
                f"{self.message_id}:"
                f"{tool_name}"
            )

        else:

            raw_key = json.dumps(
                [
                    "agent:v2",
                    self.user_id,
                    self.message_id,
                    self.tool_call_id,
                    tool_name,
                ],
                separators=(",", ":"),
                ensure_ascii=False,
            )

        return hashlib.sha256(
            raw_key.encode("utf-8")
        ).hexdigest()


# ============================================================
# Read tools
# ============================================================

def get_user_profile(
    context: ToolContext,
) -> dict:

    profile = services.get_user_profile(
        context.user_id
    )

    allowed_fields = {
        "name",
        "date_of_birth",
        "gender",
        "height_cm",
        "goal",
        "timezone",
        "onboarding_step",
    }

    return {
        key: value
        for key, value in profile.items()
        if key in allowed_fields
    }


def get_current_time(
    context: ToolContext,
) -> dict:

    profile = services.get_user_profile(
        context.user_id
    )

    user_timezone = profile["timezone"]

    now = datetime.now(timezone.utc)

    local_now = now.astimezone(
        ZoneInfo(user_timezone)
    )

    conn = database.get_connection()

    try:

        message = conn.execute(
            """
            SELECT created_at
            FROM messages
            WHERE id = ?
                AND user_id = ?
                AND role = 'user'
            """,
            (
                context.message_id,
                context.user_id,
            ),
        ).fetchone()

    finally:

        conn.close()

    message_timestamp = (
        message["created_at"]
        if message is not None
        else None
    )

    message_local_date = None

    if message_timestamp is not None:

        message_local_date = datetime.fromisoformat(
            message_timestamp.replace("Z", "+00:00")
        ).astimezone(
            ZoneInfo(user_timezone)
        ).date().isoformat()

    return {
        "timezone": user_timezone,
        "utc_time": now.strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        "local_time": local_now.isoformat(
            timespec="seconds"
        ),
        "local_date": local_now.date().isoformat(),
        "message_timestamp": message_timestamp,
        "message_local_date": message_local_date,
    }


def get_daily_summary(
    context: ToolContext,
    arguments: DailySummaryArguments,
) -> dict:

    validate_date(arguments.date)

    return services.get_daily_summary(
        context.user_id,
        arguments.date,
    )


def query_records(
    context: ToolContext,
    arguments: RecordQueryArguments,
) -> dict:

    records = services.list_user_records(
        resource=arguments.resource,
        user_id=context.user_id,
        limit=arguments.limit,
        offset=arguments.offset,
        filters=arguments.filters,
    )

    return {
        "resource": arguments.resource,
        "count": len(records),
        "offset": arguments.offset,
        "limit": arguments.limit,
        "possibly_more": (
            len(records) == arguments.limit
        ),
        "records": records,
    }


def get_completed_operations(
    context: ToolContext,
) -> dict:

    operations = []

    conn = database.get_connection()

    try:

        for name in sorted(WRITE_TOOLS):

            row = conn.execute(
                """
                SELECT result_json
                FROM operation_keys
                WHERE user_id = ?
                    AND operation_key = ?
                """,
                (
                    context.user_id,
                    context.operation_key(name),
                ),
            ).fetchone()

            if row is not None:

                operations.append({
                    "tool": name,
                    "result": json.loads(
                        row["result_json"]
                    ),
                })

        return {
            "count": len(operations),
            "operations": operations,
        }

    finally:

        conn.close()


# ============================================================
# Atomic workout tools
# ============================================================

def record_workout(
    context: ToolContext,
    arguments: CreateWorkoutArguments,
) -> dict:

    payload = arguments.model_dump(
        exclude_unset=True
    )

    payload["operation_key"] = context.operation_key(
        "record_workout"
    )

    return services.create_workout_batch(
        context.user_id,
        payload,
    )


def correct_workout(
    context: ToolContext,
    arguments: CorrectWorkoutArguments,
) -> dict:

    payload = arguments.model_dump(
        exclude_unset=True,
        exclude={"session_id"},
    )

    payload["operation_key"] = context.operation_key(
        "correct_workout"
    )

    return services.correct_workout_batch(
        context.user_id,
        arguments.session_id,
        payload,
    )


# ============================================================
# Profile and health-related records
# ============================================================

def update_profile(
    context: ToolContext,
    arguments: UpdateProfileArguments,
) -> dict:

    return agent_operations.update_profile(
        context.user_id,
        context.operation_key("update_profile"),
        arguments.changes.model_dump(
            exclude_unset=True
        ),
    )


def record_body_weight(
    context: ToolContext,
    arguments: RecordBodyWeightArguments,
) -> dict:

    return agent_operations.record_body_weight(
        context.user_id,
        context.operation_key("record_body_weight"),
        arguments.model_dump(
            exclude_unset=True
        ),
    )


def record_daily_status(
    context: ToolContext,
    arguments: RecordDailyStatusArguments,
) -> dict:

    return agent_operations.record_daily_status(
        context.user_id,
        context.operation_key("record_daily_status"),
        arguments.model_dump(
            exclude_unset=True
        ),
    )


# ============================================================
# Meal tools
# ============================================================

def record_meal(
    context: ToolContext,
    arguments: RecordMealArguments | LegacyRecordMealArguments,
) -> dict:

    payload = arguments.meal.model_dump(
        exclude_unset=True
    )

    return agent_operations.record_meal(
        context.user_id,
        context.operation_key("record_meal"),
        payload,
    )


def correct_meal(
    context: ToolContext,
    arguments: CorrectMealArguments | LegacyCorrectMealArguments,
) -> dict:

    payload = arguments.changes.model_dump(
        exclude_unset=True
    )

    return agent_operations.correct_meal(
        context.user_id,
        context.operation_key("correct_meal"),
        arguments.meal_id,
        payload,
    )


# ============================================================
# Controlled dispatcher
# ============================================================

TOOL_HANDLERS = {
    "get_user_profile": get_user_profile,
    "get_current_time": get_current_time,
    "get_daily_summary": get_daily_summary,
    "query_records": query_records,
    "record_workout": record_workout,
    "correct_workout": correct_workout,
    "update_profile": update_profile,
    "record_body_weight": record_body_weight,
    "record_daily_status": record_daily_status,
    "record_meal": record_meal,
    "correct_meal": correct_meal,
    "get_completed_operations": get_completed_operations,
}


TOOL_HANDLERS.update(
    MEMORY_TOOL_HANDLERS
)

TOOL_HANDLERS.update(
    ANALYTICS_TOOL_HANDLERS
)

TOOL_HANDLERS.update(
    GOAL_TOOL_HANDLERS
)

TOOL_HANDLERS.update(
    PREFERENCE_TOOL_HANDLERS
)

TOOL_HANDLERS.update(
    SCIENCE_TOOL_HANDLERS
)

TOOL_HANDLERS.update(VIDEO_TOOL_HANDLERS)

NO_ARGUMENT_TOOLS = {
    "get_user_profile",
    "get_current_time",
    "get_completed_operations",
}


def reject_reserved_fields(
    data,
    forbidden_fields=None,
):

    if forbidden_fields is None:

        forbidden_fields = RESERVED_FIELDS

    if isinstance(data, dict):

        if forbidden_fields & set(data):

            raise ValueError(
                "Reserved arguments are not allowed"
            )

        for value in data.values():

            reject_reserved_fields(
                value,
                forbidden_fields,
            )

    elif isinstance(data, list):

        for value in data:

            reject_reserved_fields(
                value,
                forbidden_fields,
            )


def select_argument_model(
    context: ToolContext,
    name: str,
):

    # Older internal callers use a message-level operation
    # key. Preserve their existing meal input contract.
    #
    # Live AI calls always have a trusted tool_call_id and
    # must use the restricted meal argument models.

    if (
        context.tool_call_id is None
        and name in LEGACY_TOOL_MODELS
    ):

        return LEGACY_TOOL_MODELS[name]

    return TOOL_MODELS[name]


def execute_tool(
    context: ToolContext,
    name: str,
    raw_arguments: str,
) -> dict:

    if name not in TOOL_MODELS:

        return {
            "ok": False,
            "error": "unknown_tool",
        }

    try:

        if not isinstance(raw_arguments, str):

            raise ValueError(
                "Tool arguments must be JSON text"
            )

        if len(raw_arguments) > 100000:

            raise ValueError(
                "Tool arguments are too large"
            )

        data = json.loads(raw_arguments)

        if not isinstance(data, dict):

            raise ValueError(
                "Tool arguments must be a JSON object"
            )

        forbidden_fields = set(RESERVED_FIELDS)

        if (
            name in MEAL_TOOLS
            and context.tool_call_id is not None
        ):

            forbidden_fields.add("logged_at")

        if (
            name == "update_profile"
            and context.tool_call_id is not None
        ):

            forbidden_fields.add("goal")

        reject_reserved_fields(
            data,
            forbidden_fields,
        )

        argument_model = select_argument_model(
            context,
            name,
        )

        arguments = argument_model.model_validate(
            data
        )

        handler = TOOL_HANDLERS[name]

        if name in NO_ARGUMENT_TOOLS:

            result = handler(context)

        else:

            result = handler(
                context,
                arguments,
            )

        return {
            "ok": True,
            "tool": name,
            "result": result,
        }

    except ValidationError as error:

        return {
            "ok": False,
            "error": "invalid_arguments",
            "detail": services.format_validation_error(
                error
            ),
        }

    except services.NotFoundError:

        return {
            "ok": False,
            "error": "record_not_found",
        }

    except services.PermissionDeniedError:

        return {
            "ok": False,
            "error": "permission_denied",
        }

    except services.ConflictError:

        return {
            "ok": False,
            "error": "operation_conflict",
            "detail": (
                "An existing record or operation conflicts "
                "with this request. Check completed operations "
                "and retrieve existing records before "
                "attempting another change."
            ),
        }

    except services.InvalidDataError as error:

        return {
            "ok": False,
            "error": "invalid_data",
            "detail": str(error),
        }

    except ValueError as error:

        return {
            "ok": False,
            "error": "invalid_arguments",
            "detail": str(error),
        }