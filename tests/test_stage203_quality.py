import pytest

from message_formatting import format_message
from video_intelligence import compact_analysis
from video_feedback import build_feedback


@pytest.mark.parametrize(
    "original, expected",
    [
        ("**Great work!**", "Great work!"),
        ("## Results", "Results"),
        ("- First\n- Second", "- First\n- Second"),
        ("__Recovery__", "Recovery"),
        ("3 * 5 = 15", "3 * 5 = 15"),
        ("????????", "????????"),
        ("https://example.com/a_b", "https://example.com/a_b"),
        (
            "[Research](https://example.com)",
            "Research (https://example.com)",
        ),
        ("A\n\n\n\nB", "A\n\nB"),
        ("A\n---\nB", "A\n\nB"),
        ("A\r\nB", "A\nB"),
        ("60 kg ? 12", "60 kg ? 12"),
    ],
)
def test_message_formatting(original, expected):

    assert format_message(original) == expected


def sample_analysis():

    return {
        "status": "done",
        "quality": "poor",
        "confidence": 0.32,
        "rep_count": 3,
        "partial_reps": 1,
        "overall_score": 75,
        "reps": [
            {
                "rep_number": 1,
                "score": None,
                "issues": ["partially_visible"],
            },
            {
                "rep_number": 2,
                "score": None,
                "issues": ["partially_visible"],
            },
            {
                "rep_number": 3,
                "score": 75,
                "issues": ["shallow_depth"],
            },
        ],
    }


def test_scoring_coverage():

    result = compact_analysis(sample_analysis())

    assert result["scored_rep_count"] == 1

    assert result["unscored_rep_count"] == 2

    assert result["scoring_coverage"] == 0.3333


def test_scored_issue_frequencies():

    result = compact_analysis(sample_analysis())

    assert result["scored_rep_issue_frequencies"] == {
        "shallow_depth": 1,
    }

    assert result["issue_frequencies"] == {
        "partially_visible": 2,
        "shallow_depth": 1,
    }


def test_fallback_scoring_coverage():

    feedback = build_feedback(
        sample_analysis(),
        "squat",
    )

    assert "1 of 3" in feedback

    assert "75/100" in feedback

    assert "scored repetitions only" in feedback

    assert "partially_visible" not in feedback

    assert "shallow_depth" in feedback


def test_missing_scores_remain_unknown():

    analysis = sample_analysis()

    for rep in analysis["reps"]:

        rep["score"] = None

    analysis["overall_score"] = None

    result = compact_analysis(analysis)

    assert result["scored_rep_count"] == 0

    assert result["unscored_rep_count"] == 3

    assert result["scoring_coverage"] == 0

    feedback = build_feedback(analysis, "squat")

    assert "0 of 3" in feedback

    assert "0/100" not in feedback


def test_empty_analysis_coverage():

    result = compact_analysis({
        "status": "failed",
        "reps": [],
    })

    assert result["scoring_coverage"] is None


def test_full_scoring_coverage():

    analysis = sample_analysis()

    for rep in analysis["reps"]:

        rep["score"] = 80

    result = compact_analysis(analysis)

    assert result["scoring_coverage"] == 1.0


def test_coverage_before_sampling():

    analysis = sample_analysis()

    analysis["reps"] = [
        {
            "rep_number": i + 1,
            "score": 80 if i < 10 else None,
            "issues": [],
        }
        for i in range(20)
    ]

    result = compact_analysis(analysis)

    assert result["scored_rep_count"] == 10

    assert result["total_rep_details"] == 20

    assert result["scoring_coverage"] == 0.5

    assert len(result["reps"]) == 12



@pytest.mark.parametrize(
    "symbol",
    ["-", "*", "+", "\u2022", "\u25cf", "\u25aa"],
)
def test_ascii_bullet_output(symbol):

    assert format_message(
        symbol + " First"
    ) == "- First"


def test_chinese_preserved():

    text = "\u8bad\u7ec3\u8bb0\u5f55"

    assert format_message(text) == text


def test_multiplication_symbol_preserved():

    text = "60 kg \u00d7 12"

    assert format_message(text) == text


def test_question_mark_preserved():

    assert format_message(
        "How are you?"
    ) == "How are you?"


def test_indented_bullet():

    assert format_message(
        "Results:\n  * First"
    ) == "Results:\n  - First"


def test_horizontal_rule_removed():

    assert format_message(
        "A\n***\nB"
    ) == "A\n\nB"
