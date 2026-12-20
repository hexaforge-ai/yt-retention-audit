# yt-retention-audit

Zero-dependency, **0-VRAM CPU** pre-publish CLI auditor for YouTube Shorts and long-form videos. Uses `ffmpeg` and `ffprobe` to catch the exact technical and pacing flaws that kill retention before you hit **Publish**.

## What It Checks

- **First-3s Audio Hook Onset** (`silencedetect`): Flags dead air at the start of a video that causes early swipe-aways.
- **Visual Pacing & Static Gaps** (`scene` change detection): Computes `cuts/min`, total shot count, and longest static stretch.
- **A/V Duration Sync Delta**: Detects mismatched audio/video tails.
- **Loudness & Clipping Sanity** (`volumedetect`): Checks mean volume and true-peak headroom.
- **YouTube Color & Encoding Compliance**: Verifies `yuv420p`, `bt709/tv` metadata, and frame rate.
- **Actionable 0–100 Score + Grade (`A`–`F`)**: Supports Markdown, JSON, and CI gating (`--fail-under`).

## Requirements

- Python 3.10+ (zero external Python dependencies)
- `ffmpeg` and `ffprobe` on `PATH`

## Quick Start

```bash
# Install locally
pip install -e .

# Audit a video (Markdown report)
yt-retention-audit my_short.mp4

# Machine-readable JSON + CI quality gate
yt-retention-audit my_short.mp4 --json --fail-under 75

# Adjust scene-cut sensitivity
yt-retention-audit my_video.mp4 --scene-threshold 0.25
```

Or run directly without installing:

```bash
PYTHONPATH=src python3 -m yt_retention_audit.cli my_short.mp4
```

## Development & Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT © 2026 [i42239059-wq](https://github.com/i42239059-wq)
