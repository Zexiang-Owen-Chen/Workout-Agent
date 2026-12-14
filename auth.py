import os
import secrets

from fastapi import HTTPException, Security, status
from fastapi.security import APIKeyHeader


API_KEY_HEADER = APIKeyHeader(
    name="X-API-Key",
    auto_error=False
)


def validate_auth_config() -> None:
    api_key = os.environ.get("WORKOUT_API_KEY")

    if not api_key or len(api_key) < 32:
        raise RuntimeError(
            "WORKOUT_API_KEY must contain at least 32 characters"
        )


def require_service_auth(
    api_key: str | None = Security(API_KEY_HEADER)
) -> None:

    expected_key = os.environ.get("WORKOUT_API_KEY")

    if not expected_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service unavailable"
        )

    if api_key is None or not secrets.compare_digest(
        api_key.encode("utf-8"),
        expected_key.encode("utf-8")
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key"
        )