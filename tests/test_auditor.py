import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from yt_retention_audit.auditor import (
    audit_video,
    detect_format,
    format_markdown,
    parse_fps,
    parse_scene_times,
    parse_silence_onset,
    parse_volume_stats,
    score_metrics,
)
from yt_retention_audit.cli import main as cli_main


class ParserTests(unittest.TestCase):
    def test_parse_fps(self):
        self.assertEqual(parse_fps("30/1"), 30.0)
        self.assertEqual(parse_fps("30000/1001"), 29.97)
        self.assertEqual(parse_fps("0/0"), 0.0)
        self.assertEqual(parse_fps("bad"), 0.0)

    def test_parse_silence_onset(self):
        self.assertEqual(parse_silence_onset(""), 0.0)
        self.assertEqual(
            parse_silence_onset("silence_start: 0\nsilence_end: 1.42 | silence_duration: 1.42"),
            1.42,
        )
        # Silence starting mid-video is not leading dead air
        self.assertEqual(
            parse_silence_onset("silence_start: 3.5\nsilence_end: 4.1 | silence_duration: 0.6"),
            0.0,
        )

    def test_parse_volume_stats(self):
        out = "mean_volume: -15.4 dB\nmax_volume: -1.2 dB\n"
        self.assertEqual(parse_volume_stats(out), {"mean_volume_db": -15.4, "max_volume_db": -1.2})

    def test_parse_scene_times(self):
        err = "n:0 pts:10 pts_time:2.0\nn:1 pts:20 pts_time:5.0\n"
        stats = parse_scene_times(err, duration_sec=10.0)
        self.assertEqual(stats["cut_count"], 2)
        self.assertEqual(stats["shot_count"], 3)
        self.assertEqual(stats["cuts_per_min"], 12.0)
        self.assertEqual(stats["max_static_gap_sec"], 5.0)


class ScoringTests(unittest.TestCase):
    def test_detect_format(self):
        self.assertEqual(detect_format(1080, 1920, 45.0), "shorts_9x16")
        self.assertEqual(detect_format(1920, 1080, 600.0), "long_16x9")
        self.assertEqual(detect_format(0, 0, 10.0), "other")

    def test_strong_short_scores_high(self):
        m = {
            "width": 1080, "height": 1920, "fps": 30.0, "duration_sec": 40.0,
            "has_audio": True, "first_audio_onset_sec": 0.05,
            "mean_volume_db": -15.0, "max_volume_db": -1.0,
            "av_sync_delta_sec": 0.05, "pix_fmt": "yuv420p",
            "color_space": "bt709", "color_range": "tv",
            "cuts_per_min": 24.0, "max_static_gap_sec": 3.5,
        }
        v = score_metrics(m)
        self.assertEqual(v["grade"], "A")
        self.assertGreaterEqual(v["score"], 95)

    def test_flawed_short_penalized(self):
        m = {
            "width": 1080, "height": 1920, "fps": 20.0, "duration_sec": 40.0,
            "has_audio": True, "first_audio_onset_sec": 1.8,
            "mean_volume_db": -30.0, "max_volume_db": 0.0,
            "av_sync_delta_sec": 2.5, "pix_fmt": "yuv444p",
            "color_space": "bt601", "color_range": "pc",
            "cuts_per_min": 3.0, "max_static_gap_sec": 14.0,
        }
        v = score_metrics(m)
        self.assertLess(v["score"], 50)
        self.assertEqual(v["grade"], "F")
        self.assertGreaterEqual(len(v["recommendations"]), 5)


class EndToEndTests(unittest.TestCase):
    def test_audit_synthetic_video_and_cli(self):
        with tempfile.TemporaryDirectory() as td:
            mp4 = Path(td) / "sample_short.mp4"
            cmd = [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "color=c=blue:s=360x640:r=30:d=2",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-colorspace", "bt709", "-color_range", "tv",
                "-c:a", "aac", "-shortest", str(mp4),
            ]
            subprocess.run(cmd, check=True)
            report = audit_video(mp4)
            self.assertEqual(report["metrics"]["width"], 360)
            self.assertEqual(report["metrics"]["height"], 640)
            self.assertTrue(report["metrics"]["has_audio"])
            md = format_markdown(report)
            self.assertIn("sample_short.mp4", md)
            self.assertIn("Score:", md)

            rc = cli_main([str(mp4), "--json", "--fail-under", "50"])
            self.assertEqual(rc, 0)
            rc_fail = cli_main([str(mp4), "--json", "--fail-under", "101"])
            self.assertEqual(rc_fail, 1)


if __name__ == "__main__":
    unittest.main()
