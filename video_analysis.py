"""
video_analysis.py - exercise form analysis from a video (MediaPipe pose + rules)

Public API
    analyze_video(path, exercise, annotate_path=None) -> dict

Supported exercises: "squat", "pushup" (best filmed from the SIDE, full body in frame).

Pipeline
    1. extract_pose_series(): sample ~15 fps, run MediaPipe Pose Landmarker per frame.
    2. analyze_pose_series(): pure numpy; joint angle -> smoothing -> rep detection ->
       per-rep metrics, issues, score, confidence. (Testable without a video.)

The result dict is JSON-serialisable and maps onto the DB tables:
    form_analyses : status, rep_count, overall_score, summary
    form_reps     : rep_number, score, metrics (JSON), issues (JSON)

CLI
    python video_analysis.py clips/squat_side.mov squat [--annotate out.mp4]
"""

import json
import math
import os
import sys
import urllib.request

import numpy as np

MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/pose_landmarker/"
    "pose_landmarker_lite/float16/latest/pose_landmarker_lite.task"
)
MODEL_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "models", "pose_landmarker_lite.task"
)

TARGET_FPS = 15      # frames per second we analyse
MAX_SECONDS = 60     # ignore anything after this
MAX_WIDTH = 640      # downscale wide frames for speed
VIS_MIN = 0.5        # landmark visibility needed for a frame to count as "good"

# MediaPipe landmark indices as (left, right)
LM = {
    "shoulder": (11, 12), "elbow": (13, 14), "wrist": (15, 16),
    "hip": (23, 24), "knee": (25, 26), "ankle": (27, 28),
}

# up_thr / down_thr: joint angle (deg) that counts as "top" / "bottom" of a rep.
# partial_drop: an excursion that drops this far from the top but never reaches
# down_thr is counted as a partial (not a rep).
EXERCISES = {
    "squat": {
        "joints": ("hip", "knee", "ankle"),   # angle measured at the middle joint
        "needs": ("shoulder", "hip", "knee", "ankle"),
        "up_thr": 160, "down_thr": 120, "partial_drop": 25,
    },
    "pushup": {
        "joints": ("shoulder", "elbow", "wrist"),
        "needs": ("shoulder", "elbow", "wrist", "hip"),
        "optional": ("ankle",),   # used for body-line only; often cut off in push-up videos
        "up_thr": 120, "down_thr": 105, "partial_drop": 35,
    },
}

REFRAME_TIP = (
    "Film from the side with your whole body in frame (head to feet), phone at hip "
    "height about 2-3 m away, kept still, with good lighting."
)


# --------------------------------------------------------------------------
# Small numeric helpers
# --------------------------------------------------------------------------

def _angle(a, b, c):
    """Angle in degrees at point b for points a-b-c (arrays of shape (..., 2))."""
    ba, bc = a - b, c - b
    cos = (ba * bc).sum(-1) / (np.linalg.norm(ba, axis=-1) * np.linalg.norm(bc, axis=-1) + 1e-9)
    return np.degrees(np.arccos(np.clip(cos, -1.0, 1.0)))


def _fill_gaps(x, max_gap):
    """Linearly interpolate NaN runs of at most max_gap samples (only if bounded on both sides)."""
    x = x.copy()
    nan = np.isnan(x)
    i, n = 0, len(x)
    while i < n:
        if nan[i]:
            j = i
            while j < n and nan[j]:
                j += 1
            if i > 0 and j < n and (j - i) <= max_gap:
                x[i:j] = np.interp(np.arange(i, j), [i - 1, j], [x[i - 1], x[j]])
            i = j
        else:
            i += 1
    return x


def _smooth(x, win):
    """NaN-aware moving average; NaNs stay NaN."""
    valid = ~np.isnan(x)
    k = np.ones(win)
    num = np.convolve(np.where(valid, x, 0.0), k, mode="same")
    den = np.convolve(valid.astype(float), k, mode="same")
    out = np.where(den > 0, num / np.maximum(den, 1e-9), np.nan)
    out[~valid] = np.nan
    return out


# --------------------------------------------------------------------------
# Rep detection
# --------------------------------------------------------------------------

def _detect_reps(ang, up_thr, down_thr, partial_drop):
    """
    Hysteresis state machine over a smoothed angle signal.
    An "excursion" is a run of frames below up_thr. If it reaches down_thr it is a rep;
    if it drops partial_drop degrees from the top but never reaches down_thr it is a partial.
    Returns (reps, partials, warnings); each rep = dict(start, bottom, end) frame indices.
    """
    reps, warnings, partials = [], [], 0
    seen_up = False
    last_up = 0
    in_exc = False
    exc_start, min_i, up_peak = 0, 0, 0.0
    run_max = 0.0  # highest angle seen in the current top phase

    for i in range(len(ang)):
        a = ang[i]
        if np.isnan(a):
            continue
        if a >= up_thr:
            if in_exc:  # excursion just ended
                in_exc = False
                min_val = ang[min_i]
                if seen_up:
                    if min_val < down_thr:
                        reps.append({"start": exc_start, "bottom": min_i, "end": i})
                    elif up_peak - min_val >= partial_drop:
                        partials += 1
                else:
                    warnings.append("Video started mid-rep; the first movement was skipped.")
                run_max = a
            else:
                run_max = max(run_max, a)
            seen_up = True
            last_up = i
        else:
            if not in_exc:
                in_exc = True
                exc_start, min_i = last_up, i
                up_peak = run_max
            elif a < ang[min_i]:
                min_i = i

    if in_exc and seen_up and ang[min_i] < down_thr:
        warnings.append("Video ended mid-rep; the last rep was not counted.")
    return reps, partials, warnings


# --------------------------------------------------------------------------
# Core analysis (pure numpy)
# --------------------------------------------------------------------------

def _failed(reason, view=None, coverage=0.0, warnings=None, duration=0.0, debug=None):
    return {
        "status": "failed", "quality": "poor", "confidence": round(float(coverage), 2),
        "view": view, "rep_count": 0, "partial_reps": 0, "overall_score": None,
        "reps": [], "warnings": warnings or [], "duration_s": round(duration, 1), "debug": debug,
        "summary": f"{reason} {REFRAME_TIP}",
    }


def analyze_pose_series(t, pts, vis, exercise, truncated=False):
    """
    t   : (N,) seconds
    pts : (N, 33, 2) landmark pixel coordinates (NaN where no pose was found)
    vis : (N, 33) landmark visibility 0..1 (0 where no pose was found)
    """
    if exercise not in EXERCISES:
        raise ValueError(f"Unsupported exercise: {exercise!r} (use one of {list(EXERCISES)})")
    cfg = EXERCISES[exercise]
    n = len(t)
    duration = float(t[-1] - t[0]) if n > 1 else 0.0
    warnings = []
    if truncated:
        warnings.append(f"Only the first {MAX_SECONDS} seconds were analysed.")

    if n < 10 or not (vis > 0).any():
        return _failed("I couldn't find a person in the video.", warnings=warnings, duration=duration)

    fps = (n - 1) / max(duration, 1e-6)

    # Use whichever side of the body is more visible.
    needs = cfg["needs"]
    side_vis = [np.mean(vis[:, [LM[j][s] for j in needs]]) for s in (0, 1)]
    side = int(np.argmax(side_vis))
    idx = {j: LM[j][side] for j in set(needs) | set(cfg["joints"]) | set(cfg.get("optional", ()))}

    good = np.all(vis[:, [idx[j] for j in needs]] >= VIS_MIN, axis=1)
    coverage = float(good.mean())
    ank_ok = vis[:, idx["ankle"]] >= VIS_MIN
    debug = {
        "side": "left" if side == 0 else "right",
        "frames": int(n),
        "frames_with_pose": int((vis > 0).any(axis=1).sum()),
        "joint_visibility": {j: round(float((vis[:, idx[j]] >= VIS_MIN).mean()), 2) for j in sorted(idx)},
    }

    # Camera view: shoulder width relative to torso length (side ~ small, front ~ ~1).
    sw = np.linalg.norm(pts[:, 11] - pts[:, 12], axis=1)
    mid_sh = (pts[:, 11] + pts[:, 12]) / 2
    mid_hp = (pts[:, 23] + pts[:, 24]) / 2
    torso = np.linalg.norm(mid_sh - mid_hp, axis=1) + 1e-9
    ratios = (sw / torso)[good]
    ratio = float(np.nanmedian(ratios)) if good.any() and not np.all(np.isnan(ratios)) else float("nan")
    view = "unknown"
    if not math.isnan(ratio):
        view = "side" if ratio < 0.4 else ("front" if ratio > 0.75 else "oblique")
    view_factor = {"side": 1.0, "oblique": 0.7, "front": 0.5}.get(view, 0.6)
    confidence = coverage * view_factor
    quality = "good" if confidence >= 0.75 else ("partial" if confidence >= 0.4 else "poor")

    if view in ("front", "oblique"):
        warnings.append(f"Camera angle looks {view}; side view gives much more reliable results.")
    if coverage < 0.7:
        warnings.append(f"Body was fully visible in only {coverage:.0%} of frames.")

    if coverage < 0.25:
        return _failed("I couldn't track your body well enough.", view, confidence, warnings, duration, debug)
    if view == "front":
        return _failed(
            "That looks like a front-on camera angle, which hides the movement I need to measure.",
            view, confidence, warnings, duration, debug,
        )

    # Joint angle signal
    a, b, c = (pts[:, idx[j]] for j in cfg["joints"])
    ang = _angle(a, b, c)
    ang[~good] = np.nan
    ang = _fill_gaps(ang, max_gap=max(1, int(0.5 * fps)))
    win = max(3, int(round(0.25 * fps)) | 1)
    ang = _smooth(ang, win)

    finite = ang[~np.isnan(ang)]
    p5 = p95 = None
    if len(finite):
        p5, p95 = (float(x) for x in np.percentile(finite, [5, 95]))
        debug["angle"] = {
            "min": round(float(finite.min()), 1), "p5": round(p5, 1),
            "p95": round(p95, 1), "max": round(float(finite.max()), 1),
            "series": [None if np.isnan(x) else int(round(x)) for x in ang[::2]],
        }

    # Auxiliary per-frame signals (gap-filled like the angle so dropouts don't break checks)
    sh, hp, kn, ak = (pts[:, idx.get(j, 0)] for j in ("shoulder", "hip", "knee", "ankle"))
    dx = np.abs(sh[:, 0] - hp[:, 0])
    dy = hp[:, 1] - sh[:, 1]
    thigh = np.linalg.norm(hp - kn, axis=1)
    max_gap = max(1, int(0.5 * fps))
    torso_lean = np.degrees(np.arctan2(dx, np.maximum(dy, 1e-6)))   # 0 = upright
    body_line = _angle(sh, hp, ak)                                   # ~180 = straight
    hip_gap = (hp[:, 1] - kn[:, 1]) / np.maximum(thigh, 1e-9)        # 0 = hip level with knee, + = below
    torso_lean[~good] = np.nan
    body_line[~good | ~ank_ok] = np.nan
    hip_gap[~good] = np.nan
    torso_lean = _fill_gaps(torso_lean, max_gap)
    body_line = _fill_gaps(body_line, max_gap)
    hip_gap = _fill_gaps(hip_gap, max_gap)

    reps_idx, partials, rep_warnings = _detect_reps(
        ang, cfg["up_thr"], cfg["down_thr"], cfg["partial_drop"]
    )
    used_adaptive = False
    if not reps_idx and p5 is not None and (p95 - p5) >= 35:
        rng = p95 - p5
        r2, p2, w2 = _detect_reps(ang, p95 - 0.2 * rng, p5 + 0.3 * rng, 0.3 * rng)
        if r2:
            reps_idx, partials, rep_warnings, used_adaptive = r2, p2, w2, True
            warnings.append(
                "Rep thresholds were adapted to this clip's movement range; treat the count as approximate."
            )
    debug["adaptive_thresholds"] = used_adaptive
    warnings += rep_warnings

    reps = []
    for k, r in enumerate(reps_idx, start=1):
        s, bt, e = r["start"], r["bottom"], r["end"]
        end_win = min(n - 1, e + 3)
        top_angle = float(np.nanmax(ang[bt:end_win + 1]))
        ecc = float(t[bt] - t[s])
        con = float(t[e] - t[bt])
        visible = float(good[s:e + 1].mean())
        m = {
            "min_angle": round(float(ang[bt]), 1),
            "top_angle": round(top_angle, 1),
            "eccentric_s": round(ecc, 2),
            "concentric_s": round(con, 2),
            "visible_fraction": round(visible, 2),
        }
        issues, score = [], 100.0

        if exercise == "squat":
            lean = float(torso_lean[bt]) if not np.isnan(torso_lean[bt]) else None
            if not np.isnan(hip_gap[bt]):
                m["hip_knee_gap"] = round(float(hip_gap[bt]), 2)
            if lean is not None:
                m["torso_lean_deg"] = round(lean, 1)
            if m["min_angle"] > 100:
                issues.append("shallow_depth"); score -= 25
            if lean is not None and lean > 60:
                issues.append("forward_lean"); score -= 15
            if ecc < 0.7:
                issues.append("fast_descent"); score -= 10
            if top_angle < 165:
                issues.append("incomplete_lockout"); score -= 10
        else:  # pushup
            ank_frac = float(ank_ok[s:e + 1].mean())
            seg = body_line[s:e + 1]
            line = np.nanmean(seg) if ank_frac >= 0.6 and not np.all(np.isnan(seg)) else None
            if line is not None:
                m["body_line_deg"] = round(float(line), 1)
            if m["min_angle"] > 90:
                issues.append("shallow_depth"); score -= 20
            if line is not None and line < 160:
                issues.append("body_line_broken"); score -= 20
            if ecc < 0.5:
                issues.append("fast_descent"); score -= 10

        low_vis = visible < 0.8
        if low_vis:
            issues.append("partially_visible")
        reps.append({
            "rep_number": k,
            "score": None if low_vis else round(max(score, 0.0), 1),
            "metrics": m,
            "issues": issues,
        })

    if exercise == "pushup" and reps:
        # Pose models read a straight arm as ~140-150 deg, so judge lockout against the set's own best.
        best_top = max(r["metrics"]["top_angle"] for r in reps)
        for r in reps:
            if r["metrics"]["top_angle"] < best_top - 15:
                r["issues"].append("incomplete_lockout")
                if r["score"] is not None:
                    r["score"] = round(max(r["score"] - 10, 0.0), 1)

    scored = [r["score"] for r in reps if r["score"] is not None]
    overall = round(float(np.mean(scored)), 1) if scored else None

    # Fatigue trend across the set
    fatigue = []
    if len(reps) >= 4:
        h = len(reps) // 2
        first, last = reps[:h], reps[-h:]
        d_depth = np.mean([r["metrics"]["min_angle"] for r in last]) - np.mean([r["metrics"]["min_angle"] for r in first])
        c1 = np.mean([r["metrics"]["concentric_s"] for r in first])
        c2 = np.mean([r["metrics"]["concentric_s"] for r in last])
        if d_depth > 10:
            fatigue.append("depth got shallower late in the set")
        if c1 > 0 and c2 / c1 > 1.3:
            fatigue.append("reps slowed down late in the set")

    # Summary text (a plain fallback; the agent can rephrase it)
    if not reps:
        status = "failed" if coverage < 0.4 else "done"
        summary = "I couldn't detect any complete reps. " + REFRAME_TIP
    else:
        status = "done"
        summary = f"Counted {len(reps)} rep{'s' if len(reps) != 1 else ''} ({quality} tracking quality)."
        if overall is not None:
            summary += f" Average form score {overall:.0f}/100."
        counts = {}
        for r in reps:
            for i in r["issues"]:
                counts[i] = counts.get(i, 0) + 1
        counts.pop("partially_visible", None)
        if counts:
            top = max(counts, key=counts.get)
            summary += f" Most common issue: {top.replace('_', ' ')} ({counts[top]} of {len(reps)} reps)."
        if partials:
            summary += f" {partials} shallow partial rep{'s' if partials != 1 else ''} not counted."
        if fatigue:
            summary += " Fatigue signs: " + "; ".join(fatigue) + "."

    return {
        "status": status, "quality": quality, "confidence": round(confidence, 2),
        "view": view, "rep_count": len(reps), "partial_reps": partials,
        "overall_score": overall, "fatigue": fatigue, "reps": reps,
        "warnings": warnings, "duration_s": round(duration, 1), "summary": summary, "debug": debug,
    }


# --------------------------------------------------------------------------
# Video -> landmarks (needs mediapipe + opencv)
# --------------------------------------------------------------------------

def _ensure_model():
    if os.path.exists(MODEL_PATH):
        return
    os.makedirs(os.path.dirname(MODEL_PATH), exist_ok=True)
    print("Downloading pose model (one-off)...", file=sys.stderr)
    urllib.request.urlretrieve(MODEL_URL, MODEL_PATH)


def extract_pose_series(path, annotate_path=None):
    import cv2
    import mediapipe as mp
    from mediapipe.tasks import python as mp_python
    from mediapipe.tasks.python import vision

    _ensure_model()
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise ValueError(f"Could not open video: {path}")

    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    if src_fps <= 0 or src_fps > 240:
        src_fps = 30.0
    step = max(1, int(round(src_fps / TARGET_FPS)))

    options = vision.PoseLandmarkerOptions(
        base_options=mp_python.BaseOptions(model_asset_path=MODEL_PATH),
        running_mode=vision.RunningMode.VIDEO,
        num_poses=1,
    )

    times, pts_list, vis_list = [], [], []
    truncated = False
    writer = None
    bones = [(11, 13), (13, 15), (12, 14), (14, 16), (11, 12), (23, 24), (11, 23), (12, 24),
             (23, 25), (25, 27), (24, 26), (26, 28)]

    with vision.PoseLandmarker.create_from_options(options) as landmarker:
        i = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if i % step == 0:
                ts = i / src_fps
                if ts > MAX_SECONDS:
                    truncated = True
                    break
                h, w = frame.shape[:2]
                if w > MAX_WIDTH:
                    frame = cv2.resize(frame, (MAX_WIDTH, int(h * MAX_WIDTH / w)))
                    h, w = frame.shape[:2]
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                result = landmarker.detect_for_video(
                    mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), int(ts * 1000)
                )
                p = np.full((33, 2), np.nan)
                v = np.zeros(33)
                if result.pose_landmarks:
                    for k, lm in enumerate(result.pose_landmarks[0]):
                        p[k] = (lm.x * w, lm.y * h)
                        v[k] = lm.visibility if lm.visibility is not None else 0.0
                times.append(ts)
                pts_list.append(p)
                vis_list.append(v)

                if annotate_path:
                    if writer is None:
                        writer = cv2.VideoWriter(
                            annotate_path, cv2.VideoWriter_fourcc(*"mp4v"), TARGET_FPS, (w, h)
                        )
                    for a, b in bones:
                        if v[a] >= VIS_MIN and v[b] >= VIS_MIN:
                            cv2.line(frame, tuple(int(x) for x in p[a]), tuple(int(x) for x in p[b]),
                                     (0, 255, 0), 3)
                    cv2.putText(frame, f"{ts:5.1f}s", (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 255, 255), 2)
                    writer.write(frame)
            i += 1

    cap.release()
    if writer is not None:
        writer.release()
    return np.array(times), np.array(pts_list), np.array(vis_list), truncated


def analyze_video(path, exercise, annotate_path=None):
    """Main entry point. Never raises for bad footage; returns status 'failed' instead."""
    exercise = exercise.lower().replace("-", "").replace("_", "").replace(" ", "")
    exercise = {"pushups": "pushup", "squats": "squat"}.get(exercise, exercise)
    try:
        t, pts, vis, truncated = extract_pose_series(path, annotate_path)
    except ValueError as err:
        return _failed(f"I couldn't read that video ({err}).")
    if len(t) == 0:
        return _failed("The video had no readable frames.")
    return analyze_pose_series(t, pts, vis, exercise, truncated)


if __name__ == "__main__":
    argv = sys.argv[1:]
    annotate = None
    if "--annotate" in argv:
        k = argv.index("--annotate")
        annotate = argv[k + 1] if k + 1 < len(argv) else None
        del argv[k:k + 2]
    if len(argv) != 2:
        print("usage: python video_analysis.py <video> <squat|pushup> [--annotate out.mp4]")
        sys.exit(1)
    print(json.dumps(analyze_video(argv[0], argv[1], annotate), indent=2))
