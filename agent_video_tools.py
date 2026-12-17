import os

from typing import Literal

from pydantic import Field

from schemas import StrictModel

from agent_memory_tools import verify_context

import services
import video_operations as video


class VideoQueryArguments(StrictModel):

    limit: int = Field(default=5, ge=1, le=10)

    offset: int = Field(default=0, ge=0)

    status: Literal[
        "awaiting_intent",
        "pending",
        "processing",
        "completed",
        "failed",
        "expired",
        "cancelled",
    ] | None = None


class VideoAnalysisArguments(StrictModel):

    attachment_id: int = Field(gt=0)

    exercise_name: Literal[
        "squat",
        "pushup",
    ]


class VideoAttachmentArguments(StrictModel):

    attachment_id: int = Field(gt=0)


def verify_video_context(context):

    verify_context(context)

    if os.getenv(
        "WORKOUT_VIDEO_ENABLED",
        "false",
    ).lower() != "true":

        raise services.InvalidDataError(
            "Video analysis is currently unavailable"
        )


def compact_video(row):

    result = dict(row)

    analysis = result.get("analysis")

    if analysis:

        analysis = dict(analysis)

        reps = analysis.pop("reps", [])

        analysis["recent_reps"] = reps[-10:]

        analysis["total_rep_details"] = len(reps)

        result["analysis"] = analysis

    return result


def query_videos(context, arguments):

    verify_video_context(context)

    result = video.list_videos(
        context.user_id,
        **arguments.model_dump(),
    )

    result["videos"] = [
        compact_video(row)
        for row in result["videos"]
        if row["message_id"] <= context.message_id
    ]

    result["count"] = len(result["videos"])

    return result


def verify_attachment_context(context, attachment_id):

    verify_video_context(context)

    with video.transaction() as conn:

        row = video.get_attachment(
            conn,
            context.user_id,
            attachment_id,
        )

        if row["message_id"] > context.message_id:

            raise services.NotFoundError(
                "Video attachment not found"
            )


def analyse_video(context, arguments):

    verify_attachment_context(
        context,
        arguments.attachment_id,
    )

    result = video.request_analysis(
        context.user_id,
        arguments.attachment_id,
        arguments.exercise_name,
    )

    return compact_video(result)


def get_video_analysis(context, arguments):

    verify_attachment_context(
        context,
        arguments.attachment_id,
    )

    with video.transaction() as conn:

        row = video.get_attachment(
            conn,
            context.user_id,
            arguments.attachment_id,
        )

        return compact_video(
            video.public_attachment(row)
        )


def cancel_video_analysis(context, arguments):

    verify_attachment_context(
        context,
        arguments.attachment_id,
    )

    return video.cancel_video(
        context.user_id,
        arguments.attachment_id,
    )


VIDEO_TOOL_MODELS = {
    "query_videos": VideoQueryArguments,
    "analyse_video": VideoAnalysisArguments,
    "get_video_analysis": VideoAttachmentArguments,
    "cancel_video_analysis": VideoAttachmentArguments,
}


VIDEO_TOOL_DESCRIPTIONS = {

    "query_videos": (
        "Retrieve the current user's video attachments "
        "and previous movement analyses. "
        "Use this when the user sends a video or discusses "
        "previous movement technique. "
        "Never assume a video exists without checking. "
        "Only squat and pushup analysis are supported."
    ),

    "analyse_video": (
        "Queue an existing video for movement analysis. "
        "Call this tool immediately when the user's "
        "analysis intent and supported exercise are clear. "
        "A request to improve squat or pushup technique "
        "alongside a video is sufficient authorisation. "
        "Use relevant conversation context when needed. "
        "Do not ask for redundant confirmation. "
        "Ask only if the intended exercise, attachment "
        "or analysis intent is genuinely ambiguous. "
        "Respect explicit requests not to analyse yet. "
        "Do not restart an existing analysis unnecessarily. "
        "Never claim to recognise an exercise visually "
        "before analysis. "
        "The analysis is asynchronous. "
        "A pending or processing status does not mean "
        "that analysis has completed. "
        "Explain that local raw video is removed after "
        "processing and structured results are retained. "
        "Do not claim that the messaging provider's copy "
        "has been deleted."
    ),

    "get_video_analysis": (
        "Retrieve a specific video analysis and its status. "
        "Interpret results as approximate observations "
        "from a limited camera view. "
        "Distinguish missing scores from poor scores. "
        "Do not diagnose injury or claim that an exercise "
        "is medically safe based on a video. "
        "Compare relevant historical analyses when useful. "
        "Do not automatically overwrite workout records "
        "with detected repetition counts."
    ),

    "cancel_video_analysis": (
        "Cancel a pending or ongoing video analysis "
        "when requested by the user. "
        "Cancellation does not delete completed analyses "
        "or copies retained by the messaging provider."
    ),
}


VIDEO_TOOL_HANDLERS = {
    "query_videos": query_videos,
    "analyse_video": analyse_video,
    "get_video_analysis": get_video_analysis,
    "cancel_video_analysis": cancel_video_analysis,
}


VIDEO_WRITE_TOOLS = {
    "analyse_video",
    "cancel_video_analysis",
}