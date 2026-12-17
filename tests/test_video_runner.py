import json
import subprocess

from types import SimpleNamespace

import pytest

import video_runner as runner


@pytest.fixture
def video(tmp_path):

    path = tmp_path / "test.mp4"

    path.write_bytes(
        b"\x00\x00\x00\x18ftypmp42"
        + b"\x00" * 32
    )

    return path


@pytest.fixture
def result():

    return {
        "status": "done",
        "quality": "good",
        "confidence": 0.9,
        "view": "side",
        "rep_count": 1,
        "overall_score": 85,
        "summary": "One repetition detected.",
        "reps": [
            {
                "rep_number": 1,
                "score": 85,
                "metrics": {
                    "knee_angle": 90,
                },
                "issues": [],
            }
        ],
    }


def test_valid_video(video):

    assert runner.validate_video(
        video,
        "squat",
    ) == video.resolve()


def test_unsupported_exercise(video):

    with pytest.raises(runner.VideoAnalysisError):

        runner.validate_video(
            video,
            "bench_press",
        )


def test_missing_video(tmp_path):

    with pytest.raises(runner.VideoAnalysisError):

        runner.validate_video(
            tmp_path / "missing.mp4",
            "squat",
        )


def test_empty_video(video):

    video.write_bytes(b"")

    with pytest.raises(runner.VideoAnalysisError):

        runner.validate_video(
            video,
            "squat",
        )


def test_invalid_container(video):

    video.write_bytes(
        b"This is not a video"
    )

    with pytest.raises(runner.VideoAnalysisError):

        runner.validate_video(
            video,
            "squat",
        )


def test_size_limit(video, monkeypatch):

    monkeypatch.setattr(
        runner,
        "MAX_VIDEO_BYTES",
        10,
    )

    with pytest.raises(runner.VideoAnalysisError):

        runner.validate_video(
            video,
            "squat",
        )


def test_invalid_extension(video):

    path = video.with_suffix(".exe")

    video.rename(path)

    with pytest.raises(runner.VideoAnalysisError):

        runner.validate_video(
            path,
            "squat",
        )


def test_valid_result(result):

    assert runner.validate_result(
        result
    ) == result


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "unknown"),
        ("quality", "unknown"),
        ("confidence", -1),
        ("confidence", 1.1),
        ("confidence", float("nan")),
        ("confidence", True),
        ("overall_score", 101),
        ("overall_score", -1),
        ("rep_count", -1),
        ("rep_count", 2),
        ("rep_count", True),
        ("summary", ""),
        ("summary", None),
        ("reps", None),
    ],
)
def test_invalid_result(
    result,
    field,
    value,
):

    result[field] = value

    with pytest.raises(runner.VideoAnalysisError):

        runner.validate_result(result)


def test_invalid_rep_score(result):

    result["reps"][0]["score"] = 101

    with pytest.raises(runner.VideoAnalysisError):

        runner.validate_result(result)


def test_invalid_rep_metrics(result):

    result["reps"][0]["metrics"] = []

    with pytest.raises(runner.VideoAnalysisError):

        runner.validate_result(result)


def test_invalid_rep_issues(result):

    result["reps"][0]["issues"] = [123]

    with pytest.raises(runner.VideoAnalysisError):

        runner.validate_result(result)


def test_invalid_rep_number(result):

    result["reps"][0]["rep_number"] = 2

    with pytest.raises(runner.VideoAnalysisError):

        runner.validate_result(result)


def test_duplicate_repetitions(result):

    result["reps"].append(
        result["reps"][0].copy()
    )

    result["rep_count"] = 2

    with pytest.raises(runner.VideoAnalysisError):

        runner.validate_result(result)


def test_nonfinite_metrics(result):

    result["reps"][0]["metrics"]["angle"] = (
        float("nan")
    )

    with pytest.raises(runner.VideoAnalysisError):

        runner.validate_result(result)


def test_failed_result():

    result = runner.failed_result(
        "Please film from the side."
    )

    assert result["status"] == "failed"

    assert result["rep_count"] is None

    assert result["overall_score"] is None

    assert result["reps"] == []


def test_successful_subprocess(
    video,
    result,
    monkeypatch,
):

    def execute(command, **kwargs):

        assert command[0] == runner.sys.executable

        assert command[-1] == "squat"

        assert kwargs["timeout"] == (
            runner.MAX_ANALYSIS_SECONDS
        )

        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(result).encode(),
        )

    monkeypatch.setattr(
        runner.subprocess,
        "run",
        execute,
    )

    assert runner.run_video_analysis(
        video,
        "squat",
    ) == result


def test_subprocess_timeout(
    video,
    monkeypatch,
):

    def execute(*args, **kwargs):

        raise subprocess.TimeoutExpired(
            "video_analysis",
            120,
        )

    monkeypatch.setattr(
        runner.subprocess,
        "run",
        execute,
    )

    result = runner.run_video_analysis(
        video,
        "squat",
    )

    assert result["status"] == "failed"

    assert "too long" in result["summary"]


def test_engine_crash(
    video,
    monkeypatch,
):

    monkeypatch.setattr(
        runner.subprocess,
        "run",

        lambda *args, **kwargs:
            SimpleNamespace(
                returncode=1,
                stdout=b"",
            ),
    )

    assert runner.run_video_analysis(
        video,
        "squat",
    )["status"] == "failed"


def test_invalid_engine_json(
    video,
    monkeypatch,
):

    monkeypatch.setattr(
        runner.subprocess,
        "run",

        lambda *args, **kwargs:
            SimpleNamespace(
                returncode=0,
                stdout=b"invalid json",
            ),
    )

    assert runner.run_video_analysis(
        video,
        "squat",
    )["status"] == "failed"


def test_oversized_engine_output(
    video,
    monkeypatch,
):

    monkeypatch.setattr(
        runner,
        "MAX_RESULT_BYTES",
        100,
    )

    monkeypatch.setattr(
        runner.subprocess,
        "run",

        lambda *args, **kwargs:
            SimpleNamespace(
                returncode=0,
                stdout=b"x" * 101,
            ),
    )

    assert runner.run_video_analysis(
        video,
        "squat",
    )["status"] == "failed"


def test_invalid_video_never_runs_engine(
    video,
    monkeypatch,
):

    video.write_bytes(b"invalid")

    def execute(*args, **kwargs):

        pytest.fail(
            "Invalid video reached analysis engine"
        )

    monkeypatch.setattr(
        runner.subprocess,
        "run",
        execute,
    )

    assert runner.run_video_analysis(
        video,
        "squat",
    )["status"] == "failed"