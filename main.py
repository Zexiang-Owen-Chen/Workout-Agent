import os
import logging

from dotenv import load_dotenv

load_dotenv()

from contextlib import asynccontextmanager
from typing import Literal

from fastapi import (
    FastAPI,
    Depends,
    Request,
    Body,
    Query,
    Path
)

from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

import database
import services

from auth import require_service_auth, validate_auth_config
from linq_webhook import router as linq_router
from message_worker import MessageWorker
from proactive_worker import ProactiveWorker
from video_worker import VideoWorker

from schemas import (
    WorkoutBatchCreate,
    WorkoutBatchCorrection
)


# ============================================================
# Application lifecycle
# ============================================================

@asynccontextmanager
async def lifespan(app: FastAPI):

    logging.basicConfig(level=logging.INFO)
    for name in ("video_worker", "video_runner", "video_feedback", "message_worker"):
        logging.getLogger(name).setLevel(logging.INFO)

    validate_auth_config()
    database.init_db()

    worker = MessageWorker()

    app.state.message_worker = worker

    proactive_worker = ProactiveWorker()

    app.state.proactive_worker = proactive_worker

    video_worker = VideoWorker()

    app.state.video_worker = video_worker

    worker.start()

    try:

        if os.getenv(
            "WORKOUT_VIDEO_ENABLED",
            "false",
        ).lower() == "true":

            video_worker.start()

        if os.getenv(
            "WORKOUT_PROACTIVE_ENABLED",
            "false",
        ).lower() == "true":

            proactive_worker.start()

        yield

    finally:

        try:

            await run_in_threadpool(
                video_worker.stop
            )

        finally:

            try:

                await run_in_threadpool(
                    proactive_worker.stop
                )

            finally:

                await run_in_threadpool(
                    worker.stop
                )


app = FastAPI(
    title="Workout Agent API",
    description="Backend API for the Workout Agent",
    version="1.1.0",
    lifespan=lifespan
)

app.include_router(linq_router)


# ============================================================
# Exception handling
# ============================================================

ERROR_STATUS_CODES = {
    services.NotFoundError: 404,
    services.PermissionDeniedError: 403,
    services.InvalidDataError: 422,
    services.ConflictError: 409
}


@app.exception_handler(services.ServiceError)
async def handle_service_error(
    request: Request,
    error: services.ServiceError
):
    status_code = ERROR_STATUS_CODES.get(
        type(error),
        500
    )

    return JSONResponse(
        status_code=status_code,
        content={
            "detail": str(error) if status_code != 500
            else "Internal server error"
        }
    )


# ============================================================
# Public endpoints
# ============================================================

@app.get("/")
def home():
    return {
        "message": "Workout Agent is running."
    }


@app.get("/health")
def health_check():
    conn = None

    try:
        conn = database.get_connection()
        conn.execute("SELECT 1").fetchone()

        return {
            "status": "healthy",
            "database": "connected"
        }

    except Exception:
        return JSONResponse(
            status_code=503,
            content={
                "status": "unhealthy",
                "database": "unavailable"
            }
        )

    finally:
        if conn is not None:
            conn.close()


# ============================================================
# User registration
# ============================================================

@app.post(
    "/api/users",
    status_code=201,
    dependencies=[Depends(require_service_auth)]
)
def register_user(data: dict = Body(...)):
    return services.register_user(data)


# ============================================================
# User identity lookup
# ============================================================

@app.post(
    "/api/identity/phone",
    dependencies=[Depends(require_service_auth)]
)
def find_user_by_phone(data: dict = Body(...)):

    if set(data) != {"phone"}:
        raise services.InvalidDataError(
            "Only the phone field is accepted"
        )

    user = services.find_user_by_phone(data["phone"])

    if user is None:
        raise services.NotFoundError("User not found")

    return user


# ============================================================
# User profile
# ============================================================

@app.get(
    "/api/users/{user_id}",
    dependencies=[Depends(require_service_auth)]
)
def get_user_profile(
    user_id: int = Path(gt=0)
):
    return services.get_user_profile(user_id)


@app.patch(
    "/api/users/{user_id}",
    dependencies=[Depends(require_service_auth)]
)
def update_user_profile(
    user_id: int = Path(gt=0),
    data: dict = Body(...)
):
    return services.update_user_profile(
        user_id,
        data
    )


# ============================================================
# Exercise catalogue
# ============================================================

@app.post(
    "/api/exercises",
    dependencies=[Depends(require_service_auth)]
)
def get_or_create_exercise(data: dict = Body(...)):

    if set(data) != {"name"}:
        raise services.InvalidDataError(
            "Only the name field is accepted"
        )

    return services.get_or_create_exercise(
        data["name"]
    )


# ============================================================
# Conversation history
# ============================================================

@app.get(
    "/api/users/{user_id}/conversation-history",
    dependencies=[Depends(require_service_auth)]
)
def get_conversation_history(
    user_id: int = Path(gt=0),
    limit: int = Query(default=50, ge=1, le=100)
):
    return services.get_conversation_history(
        user_id,
        limit
    )


# ============================================================
# Daily summary
# ============================================================

@app.get(
    "/api/users/{user_id}/daily-summary",
    dependencies=[Depends(require_service_auth)],
    summary="Get daily workout, nutrition and recovery summary"
)
def get_daily_summary(
    user_id: int = Path(gt=0),
    date: str = Query(
        ...,
        description="Local date in YYYY-MM-DD format"
    )
):
    return services.get_daily_summary(
        user_id,
        date
    )


# ============================================================
# Atomic workout creation and append
# ============================================================

@app.post(
    "/api/users/{user_id}/workouts",
    status_code=201,
    dependencies=[Depends(require_service_auth)],
    summary="Create or append workout sets atomically"
)
def create_workout_batch(
    user_id: int = Path(gt=0),
    data: WorkoutBatchCreate = Body(...)
):
    result = services.create_workout_batch(
        user_id,
        data.model_dump(exclude_unset=True)
    )

    if result.get("replayed"):
        return JSONResponse(
            status_code=200,
            content=result
        )

    return result


# ============================================================
# Atomic workout correction
# ============================================================

@app.patch(
    "/api/users/{user_id}/workouts/{session_id}",
    dependencies=[Depends(require_service_auth)],
    summary="Correct a workout session and its sets atomically"
)
def correct_workout_batch(
    user_id: int = Path(gt=0),
    session_id: int = Path(gt=0),
    data: WorkoutBatchCorrection = Body(...)
):
    return services.correct_workout_batch(
        user_id,
        session_id,
        data.model_dump(exclude_unset=True)
    )


# ============================================================
# Generic resource endpoints
# ============================================================

@app.get(
    "/api/users/{user_id}/records/{resource}",
    dependencies=[Depends(require_service_auth)]
)
def list_records(
    resource: str,
    user_id: int = Path(gt=0),

    limit: int = Query(
        default=100,
        ge=1,
        le=100
    ),

    offset: int = Query(
        default=0,
        ge=0
    ),

    since: str | None = Query(
        default=None,
        description="Inclusive local start date (YYYY-MM-DD)"
    ),

    until: str | None = Query(
        default=None,
        description="Inclusive local end date (YYYY-MM-DD)"
    ),

    session_id: int | None = Query(
        default=None,
        gt=0
    ),

    exercise_id: int | None = Query(
        default=None,
        gt=0
    ),

    order: Literal["asc", "desc"] = Query(
        default="desc"
    )
):
    filters = {
        "since": since,
        "until": until,
        "session_id": session_id,
        "exercise_id": exercise_id,
        "order": order
    }

    return services.list_user_records(
        resource,
        user_id,
        limit,
        offset,
        filters
    )


@app.get(
    "/api/users/{user_id}/records/{resource}/{record_id}",
    dependencies=[Depends(require_service_auth)]
)
def get_record(
    resource: str,
    user_id: int = Path(gt=0),
    record_id: int = Path(gt=0)
):
    return services.get_user_record(
        resource,
        record_id,
        user_id
    )


@app.post(
    "/api/users/{user_id}/records/{resource}",
    status_code=201,
    dependencies=[Depends(require_service_auth)]
)
def create_record(
    resource: str,
    user_id: int = Path(gt=0),
    data: dict = Body(...)
):
    return services.create_user_record(
        resource,
        user_id,
        data
    )


@app.patch(
    "/api/users/{user_id}/records/{resource}/{record_id}",
    dependencies=[Depends(require_service_auth)]
)
def update_record(
    resource: str,
    user_id: int = Path(gt=0),
    record_id: int = Path(gt=0),
    data: dict = Body(...)
):
    return services.update_user_record(
        resource,
        record_id,
        user_id,
        data
    )


@app.delete(
    "/api/users/{user_id}/records/{resource}/{record_id}",
    dependencies=[Depends(require_service_auth)]
)
def delete_record(
    resource: str,
    user_id: int = Path(gt=0),
    record_id: int = Path(gt=0)
):
    return services.delete_user_record(
        resource,
        record_id,
        user_id
    )