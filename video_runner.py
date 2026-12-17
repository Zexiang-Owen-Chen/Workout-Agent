import json
import logging
import math
import subprocess
import sys

from pathlib import Path


logger = logging.getLogger(__name__)

MAX_VIDEO_BYTES = 100 * 1024 * 1024

MAX_ANALYSIS_SECONDS = 120

MAX_RESULT_BYTES = 1024 * 1024

SUPPORTED_EXERCISES = frozenset({
    "squat",
    "pushup",
})

SUPPORTED_EXTENSIONS = frozenset({
    ".mp4",
    ".mov",
    ".m4v",
})

ENGINE_PATH = (
    Path(__file__).resolve().parent
    / "video_analysis.py"
)


class VideoAnalysisError(RuntimeError):
    pass


def failed_result(reason):

    return {
        "status": "failed",
        "quality": None,
        "confidence": None,
        "view": None,
        "rep_count": None,
        "overall_score": None,
        "summary": reason,
        "reps": [],
    }


def validate_video(path, exercise):

    if exercise not in SUPPORTED_EXERCISES:

        raise VideoAnalysisError(
            "Unsupported exercise"
        )

    path = Path(path)

    if path.is_symlink():

        raise VideoAnalysisError(
            "Invalid video file"
        )

    if not path.is_file():

        raise VideoAnalysisError(
            "Video file not found"
        )

    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:

        raise VideoAnalysisError(
            "Unsupported video format"
        )

    size = path.stat().st_size

    if size <= 0:

        raise VideoAnalysisError(
            "Empty video file"
        )

    if size > MAX_VIDEO_BYTES:

        raise VideoAnalysisError(
            "Video exceeds size limit"
        )

    with path.open("rb") as file:

        header = file.read(32)

    if len(header) < 12 or header[4:8] != b"ftyp":

        raise VideoAnalysisError(
            "Unsupported video container"
        )

    return path.resolve()


def validate_number(value, minimum, maximum):

    if type(value) not in (int, float):

        raise VideoAnalysisError(
            "Invalid numeric analysis result"
        )

    if (
        not math.isfinite(value)
        or not minimum <= value <= maximum
    ):

        raise VideoAnalysisError(
            "Analysis result outside valid range"
        )

    return value


def validate_result(result):

    if not isinstance(result, dict):

        raise VideoAnalysisError(
            "Invalid analysis result"
        )

    result = {
        key: value
        for key, value in result.items()
        if key != "debug"
    }

    status = result.get("status")

    if status not in ("done", "failed"):

        raise VideoAnalysisError(
            "Invalid analysis status"
        )

    summary = result.get("summary")

    if (
        not isinstance(summary, str)
        or not summary.strip()
        or len(summary) > 5000
    ):

        raise VideoAnalysisError(
            "Invalid analysis summary"
        )

    if status == "failed":

        return failed_result(summary)

    quality = result.get("quality")

    if quality not in ("good", "partial", "poor"):

        raise VideoAnalysisError(
            "Invalid video quality"
        )

    confidence = validate_number(
        result.get("confidence"),
        0,
        1,
    )

    if "overall_score" not in result:

        raise VideoAnalysisError(
            "Missing overall score field"
        )

    score = result.get("overall_score")

    if score is not None:

        validate_number(score, 0, 100)

    rep_count = result.get("rep_count")

    if (
        type(rep_count) is not int
        or not 0 <= rep_count <= 500
    ):

        raise VideoAnalysisError(
            "Invalid detected repetition count"
        )

    reps = result.get("reps")

    if (
        not isinstance(reps, list)
        or len(reps) != rep_count
    ):

        raise VideoAnalysisError(
            "Inconsistent repetition results"
        )

    seen_numbers = set()

    for rep in reps:

        if not isinstance(rep, dict):

            raise VideoAnalysisError(
                "Invalid repetition result"
            )

        number = rep.get("rep_number")

        if (
            type(number) is not int
            or not 1 <= number <= 500
            or number in seen_numbers
        ):

            raise VideoAnalysisError(
                "Invalid repetition identifier"
            )

        seen_numbers.add(number)

        if "score" not in rep:

            raise VideoAnalysisError(
                "Missing repetition score field"
            )

        if rep.get("score") is not None:

            validate_number(
                rep["score"],
                0,
                100,
            )

        if not isinstance(rep.get("metrics"), dict):

            raise VideoAnalysisError(
                "Invalid repetition metrics"
            )

        issues = rep.get("issues")

        if (
            not isinstance(issues, list)
            or any(
                not isinstance(issue, str)
                for issue in issues
            )
        ):

            raise VideoAnalysisError(
                "Invalid repetition issues"
            )

    if seen_numbers != set(
        range(1, rep_count + 1)
    ):

        raise VideoAnalysisError(
            "Inconsistent repetition numbering"
        )

    try:

        encoded = json.dumps(
            result,
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")

    except (ValueError, TypeError):

        raise VideoAnalysisError(
            "Non-serialisable analysis result"
        ) from None

    if len(encoded) > MAX_RESULT_BYTES:

        raise VideoAnalysisError(
            "Analysis result exceeds size limit"
        )

    return result


def run_video_analysis(path, exercise):

    try:

        path = validate_video(
            path,
            exercise,
        )

        process = subprocess.run(
            [
                sys.executable,
                str(ENGINE_PATH),
                str(path),
                exercise,
            ],
            cwd=str(ENGINE_PATH.parent),
            capture_output=True,
            timeout=MAX_ANALYSIS_SECONDS,
            check=False,
        )

        if process.returncode != 0:

            diagnostic = (getattr(process, "stderr", None) or b"").decode(
                "utf-8", errors="replace"
            )[-4000:]

            diagnostic = diagnostic.replace(
                str(path), "[video]"
            )

            logger.error(
                "Video engine exited with code %s: %s",
                process.returncode,
                diagnostic,
            )

            return failed_result(
                "I couldn't process this video. "
                "Please try a shorter, clearer clip."
            )

        if len(process.stdout) > MAX_RESULT_BYTES:

            return failed_result(
                "The analysis output was too large."
            )

        result = json.loads(
            process.stdout.decode("utf-8")
        )

        return validate_result(result)

    except subprocess.TimeoutExpired:

        logger.warning("Video analysis timed out")

        return failed_result(
            "The video took too long to analyse. "
            "Please send a shorter clip."
        )

    except (
        VideoAnalysisError,
        OSError,
        ValueError,
        TypeError,
    ) as error:

        logger.warning("Video analysis failed: %s", type(error).__name__)

        return failed_result(
            "I couldn't analyse this video reliably. "
            "Please send a supported video with your "
            "whole body visible from the side."
        )