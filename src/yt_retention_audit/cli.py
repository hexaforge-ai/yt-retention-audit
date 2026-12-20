"""Command-line entry point for yt-retention-audit."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .auditor import audit_video, format_markdown


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="yt-retention-audit",
        description="Zero-VRAM YouTube Shorts & Long-Form pre-publish retention and technical QC auditor.",
    )
    p.add_argument("video", type=Path, help="Path to local video file (.mp4, .mov, .mkv, etc.)")
    p.add_argument("--json", action="store_true", help="Print structured JSON report")
    p.add_argument("--markdown", action="store_true", help="Print Markdown report (default)")
    p.add_argument("--scene-threshold", type=float, default=0.28, help="ffmpeg scene cut threshold (0.05-0.95)")
    p.add_argument("--fail-under", type=int, default=0, help="Exit with code 1 if score is below this threshold")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        report = audit_video(args.video, scene_threshold=args.scene_threshold)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_markdown(report), end="")

    if args.fail_under and int(report["verdict"]["score"]) < int(args.fail_under):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
