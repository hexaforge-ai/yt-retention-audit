"""Core ffmpeg/ffprobe analyzer, parsers, retention scorer, and Markdown formatter."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any


def parse_fps(raw: str) -> float:
    """Parse ffprobe r_frame_rate strings like '30000/1001' or '30/1'."""
    s = (raw or "").strip()
    if not s or s == "0/0":
        return 0.0
    if "/" in s:
        num_s, den_s = s.split("/", 1)
        try:
            den = float(den_s)
            return round(float(num_s) / den, 2) if den > 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return round(float(s), 2)
    except ValueError:
        return 0.0


def parse_silence_onset(stderr: str) -> float:
    """Return initial dead-air length in seconds from ffmpeg silencedetect output."""
    text = stderr or ""
    starts = re.findall(r"silence_start:\s*([0-9.]+)", text)
    if not starts:
        return 0.0
    try:
        first_start = float(starts[0])
    except ValueError:
        return 0.0
    # Only count as leading dead air if silence begins in the first 0.20s.
    if first_start > 0.20:
        return 0.0
    m_end = re.search(r"silence_end:\s*([0-9.]+)", text)
    if m_end:
        try:
            return round(float(m_end.group(1)), 3)
        except ValueError:
            return 0.0
    m_dur = re.search(r"silence_duration:\s*([0-9.]+)", text)
    if m_dur:
        try:
            return round(float(m_dur.group(1)), 3)
        except ValueError:
            return 0.0
    return 0.0


def parse_volume_stats(stderr: str) -> dict[str, float | None]:
    """Parse mean_volume and max_volume (dB) from ffmpeg volumedetect output."""
    text = stderr or ""
    m_mean = re.search(r"mean_volume:\s*(-?[0-9.]+)\s*dB", text)
    m_max = re.search(r"max_volume:\s*(-?[0-9.]+)\s*dB", text)
    return {
        "mean_volume_db": float(m_mean.group(1)) if m_mean else None,
        "max_volume_db": float(m_max.group(1)) if m_max else None,
    }


def parse_scene_times(stderr: str, duration_sec: float) -> dict[str, Any]:
    """Parse showinfo pts_time markers to compute cut count, cuts/min, and max static gap."""
    pts = []
    for raw in re.findall(r"pts_time:\s*([0-9.]+)", stderr or ""):
        try:
            t = float(raw)
            if 0.0 < t < max(duration_sec, 0.001):
                pts.append(t)
        except ValueError:
            continue
    pts = sorted(set(round(x, 3) for x in pts))
    dur = max(duration_sec, 0.001)
    boundaries = [0.0, *pts, dur]
    gaps = [round(boundaries[i + 1] - boundaries[i], 2) for i in range(len(boundaries) - 1)]
    cut_count = len(pts)
    shot_count = cut_count + 1
    cuts_per_min = round((cut_count / dur) * 60.0, 1)
    return {
        "cut_count": cut_count,
        "shot_count": shot_count,
        "cuts_per_min": cuts_per_min,
        "max_static_gap_sec": max(gaps) if gaps else round(dur, 2),
        "scene_timestamps": pts[:50],
    }


def detect_format(width: int, height: int, duration_sec: float) -> str:
    if width <= 0 or height <= 0:
        return "other"
    if height > width and duration_sec <= 185:
        return "shorts_9x16"
    if width >= height:
        return "long_16x9"
    return "other"


def score_metrics(metrics: dict[str, Any]) -> dict[str, Any]:
    """Score retention readiness (0-100) and produce prioritized recommendations."""
    score = 100
    passed: list[str] = []
    recs: list[str] = []

    width = int(metrics.get("width") or 0)
    height = int(metrics.get("height") or 0)
    fps = float(metrics.get("fps") or 0.0)
    dur = float(metrics.get("duration_sec") or 0.0)
    has_audio = bool(metrics.get("has_audio"))
    onset = float(metrics.get("first_audio_onset_sec") or 0.0)
    mean_db = metrics.get("mean_volume_db")
    max_db = metrics.get("max_volume_db")
    av_delta = float(metrics.get("av_sync_delta_sec") or 0.0)
    pix_fmt = str(metrics.get("pix_fmt") or "")
    color_space = str(metrics.get("color_space") or "")
    color_range = str(metrics.get("color_range") or "")
    cuts_per_min = float(metrics.get("cuts_per_min") or 0.0)
    max_gap = float(metrics.get("max_static_gap_sec") or 0.0)
    fmt = detect_format(width, height, dur)

    # 1. Audio presence & first-3s onset hook
    if not has_audio:
        score -= 30
        recs.append("No audio stream found; add narration, SFX, or music bed before publishing.")
    else:
        if onset <= 0.25:
            passed.append(f"Fast audio hook onset ({onset:.2f}s <= 0.25s)")
        elif onset <= 0.8:
            score -= 10
            recs.append(f"Trim leading silence ({onset:.2f}s) so sound hits within 0.25s to reduce early swipe-aways.")
        else:
            score -= 22
            recs.append(f"Critical dead air at start ({onset:.2f}s). Cut intro silence so the hook begins immediately.")

        # 2. Loudness / clipping sanity check
        if mean_db is not None:
            if -20.0 <= mean_db <= -11.0:
                passed.append(f"Balanced loudness ({mean_db:.1f} dB mean)")
            elif mean_db < -24.0:
                score -= 12
                recs.append(f"Audio is too quiet ({mean_db:.1f} dB mean). Normalize closer to -14 LUFS / -16 dB mean.")
            else:
                score -= 6
                recs.append(f"Review average loudness ({mean_db:.1f} dB mean); aim near -14 LUFS for YouTube.")
        if max_db is not None and max_db > -0.1:
            score -= 6
            recs.append(f"True peak near clipping ({max_db:.1f} dB). Apply a -1.0 dBTP limiter.")

    # 3. A/V sync duration delta
    if has_audio:
        if av_delta <= 0.35:
            passed.append(f"Tight A/V duration sync (delta {av_delta:.2f}s)")
        elif av_delta <= 1.0:
            score -= 8
            recs.append(f"Minor A/V duration mismatch ({av_delta:.2f}s). Trim trailing tail.")
        else:
            score -= 18
            recs.append(f"Large A/V duration mismatch ({av_delta:.2f}s). Align audio and video lengths before upload.")

    # 4. Visual pacing (cuts/min & static stretches)
    if dur >= 8.0:
        if fmt == "shorts_9x16":
            if cuts_per_min >= 18.0:
                passed.append(f"Strong Shorts pacing ({cuts_per_min:.1f} cuts/min)")
            elif cuts_per_min >= 10.0:
                score -= 8
                recs.append(f"Moderate Shorts pacing ({cuts_per_min:.1f} cuts/min). Target 18+ visual changes/min.")
            else:
                score -= 18
                recs.append(f"Slow Shorts pacing ({cuts_per_min:.1f} cuts/min). Add B-roll, zoom cuts, or callouts every 2-3s.")
            if max_gap > 6.0:
                score -= 8
                recs.append(f"Longest static stretch is {max_gap:.1f}s (>6s). Break it up with a visual pattern interrupt.")
        else:
            if cuts_per_min >= 8.0:
                passed.append(f"Engaging long-form pacing ({cuts_per_min:.1f} cuts/min)")
            elif cuts_per_min >= 4.0:
                score -= 6
                recs.append(f"Long-form pacing is calm ({cuts_per_min:.1f} cuts/min). Add b-roll/chapter visuals for retention.")
            else:
                score -= 14
                recs.append(f"Very low visual cut rate ({cuts_per_min:.1f} cuts/min). Consider visual interrupts every 5-8s.")

    # 5. Technical YouTube encoding compliance (pix_fmt, color_space/range, fps)
    if pix_fmt == "yuv420p":
        passed.append("Compatible pixel format (yuv420p)")
    elif pix_fmt:
        score -= 8
        recs.append(f"Non-standard pix_fmt '{pix_fmt}'. Export with '-pix_fmt yuv420p' for universal playback.")

    if color_space == "bt709" and color_range in ("tv", ""):
        passed.append("YouTube color tags OK (bt709/tv)")
    elif color_space or color_range:
        score -= 6
        recs.append(
            f"Color metadata is '{color_space or 'unknown'}/{color_range or 'unknown'}'. "
            "Tag exports with bt709/tv to prevent washed-out or oversaturated tones."
        )

    if fps >= 23.9:
        passed.append(f"Smooth frame rate ({fps:.2f} fps)")
    elif fps > 0:
        score -= 6
        recs.append(f"Low frame rate ({fps:.2f} fps). Prefer 24, 30, or 60 fps.")

    score = max(0, min(100, score))
    if score >= 90:
        grade = "A"
    elif score >= 80:
        grade = "B"
    elif score >= 70:
        grade = "C"
    elif score >= 55:
        grade = "D"
    else:
        grade = "F"

    return {
        "score": score,
        "grade": grade,
        "format": fmt,
        "passed": passed,
        "recommendations": recs,
    }


def probe_video(path: str | Path, scene_threshold: float = 0.28) -> dict[str, Any]:
    """Run ffprobe + ffmpeg (0 MiB VRAM CPU) on a local video file and return metrics."""
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Video file not found: {p}")

    probe_cmd = [
        "ffprobe", "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(p),
    ]
    probe_proc = subprocess.run(probe_cmd, capture_output=True, text=True, timeout=30)
    if probe_proc.returncode != 0 or not probe_proc.stdout.strip():
        raise RuntimeError(f"ffprobe failed: {(probe_proc.stderr or '').strip()[:200]}")

    info = json.loads(probe_proc.stdout)
    streams = info.get("streams") or []
    fmt_info = info.get("format") or {}
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    v_dur = float(v_stream.get("duration") or fmt_info.get("duration") or 0.0)
    a_dur = float((a_stream or {}).get("duration") or fmt_info.get("duration") or 0.0) if a_stream else 0.0
    dur = float(fmt_info.get("duration") or v_dur or a_dur or 0.0)
    av_delta = round(abs(v_dur - a_dur), 3) if a_stream and v_dur > 0 and a_dur > 0 else 0.0

    first_onset = 0.0
    vol_stats: dict[str, float | None] = {"mean_volume_db": None, "max_volume_db": None}
    if a_stream:
        sil_proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-i", str(p), "-af", "silencedetect=n=-35dB:d=0.15", "-f", "null", "-"],
            capture_output=True, text=True, timeout=60,
        )
        first_onset = parse_silence_onset(sil_proc.stderr)
        vol_proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-i", str(p), "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True, timeout=60,
        )
        vol_stats = parse_volume_stats(vol_proc.stderr)

    thr = max(0.05, min(float(scene_threshold), 0.95))
    sc_proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(p), "-vf", f"select='gt(scene,{thr:.2f})',showinfo", "-f", "null", "-"],
        capture_output=True, text=True, timeout=120,
    )
    scene_stats = parse_scene_times(sc_proc.stderr, dur)

    metrics = {
        "file": str(p),
        "filename": p.name,
        "size_mb": round(p.stat().st_size / 1_048_576, 2),
        "duration_sec": round(dur, 2),
        "width": int(v_stream.get("width") or 0),
        "height": int(v_stream.get("height") or 0),
        "fps": parse_fps(str(v_stream.get("r_frame_rate") or "")),
        "video_codec": str(v_stream.get("codec_name") or ""),
        "pix_fmt": str(v_stream.get("pix_fmt") or ""),
        "color_space": str(v_stream.get("color_space") or ""),
        "color_range": str(v_stream.get("color_range") or ""),
        "has_audio": a_stream is not None,
        "audio_codec": str((a_stream or {}).get("codec_name") or ""),
        "video_duration_sec": round(v_dur, 2),
        "audio_duration_sec": round(a_dur, 2),
        "av_sync_delta_sec": av_delta,
        "first_audio_onset_sec": first_onset,
        "mean_volume_db": vol_stats["mean_volume_db"],
        "max_volume_db": vol_stats["max_volume_db"],
        "scene_threshold": thr,
        **scene_stats,
    }
    return metrics


def audit_video(path: str | Path, scene_threshold: float = 0.28) -> dict[str, Any]:
    metrics = probe_video(path, scene_threshold=scene_threshold)
    verdict = score_metrics(metrics)
    return {"metrics": metrics, "verdict": verdict}


def format_markdown(report: dict[str, Any]) -> str:
    m = report["metrics"]
    v = report["verdict"]
    lines = [
        f"# Retention & Technical QC Audit: `{m['filename']}`",
        "",
        f"- **Score:** **{v['score']}/100** (Grade **{v['grade']}**)",
        f"- **Format:** `{v['format']}` · **{m['width']}x{m['height']}** @ **{m['fps']} fps** · **{m['duration_sec']}s** ({m['size_mb']} MB)",
        f"- **Color / Pixel Format:** `{m['pix_fmt'] or '-'}` · `{m['color_space'] or 'unknown'}/{m['color_range'] or 'unknown'}`",
        f"- **Audio Hook Onset:** `{m['first_audio_onset_sec']}s` · Mean Vol: `{m['mean_volume_db']} dB` · Max Vol: `{m['max_volume_db']} dB`",
        f"- **A/V Duration Delta:** `{m['av_sync_delta_sec']}s`",
        f"- **Visual Pacing:** `{m['shot_count']}` shots · `{m['cut_count']}` cuts · **`{m['cuts_per_min']}` cuts/min** · Max static gap: `{m['max_static_gap_sec']}s`",
        "",
        "## Passed Checks",
    ]
    if v["passed"]:
        lines.extend(f"- [x] {item}" for item in v["passed"])
    else:
        lines.append("- None")
    lines.extend(["", "## Recommendations"])
    if v["recommendations"]:
        lines.extend(f"- [ ] {item}" for item in v["recommendations"])
    else:
        lines.append("- None — ready to publish!")
    return "\n".join(lines) + "\n"
