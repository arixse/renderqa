"""Smoke tests for design-intent checks (issue #3).

safe_area / subtitle reading speed / low contrast, end to end through the CLI
with ffmpeg-synthesized videos. Only stdlib + ffmpeg required.

    python -m unittest tests.test_intent_checks -v
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from renderqa.diff import diff_findings, load_findings  # noqa: E402
from renderqa.intent import _effective_chars  # noqa: E402
from renderqa.spec import SpecError, load_spec  # noqa: E402

D = 5.0


def _ffmpeg(args: list[str]) -> None:
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args],
                   check=True, capture_output=True)


def make_safe_area_violation(path: str) -> None:
    # black canvas with a white bar inside the top 5% margin (text-like content)
    _ffmpeg([
        "-f", "lavfi", "-i", f"color=c=black:d={D}:s=320x180:r=10",
        "-vf", "drawbox=x=40:y=0:w=240:h=6:color=white:t=fill",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", path,
    ])


def make_safe_area_clean(path: str) -> None:
    _ffmpeg(["-f", "lavfi", "-i", f"color=c=black:d={D}:s=320x180:r=10",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", path])


def make_low_contrast(path: str) -> None:
    _ffmpeg(["-f", "lavfi", "-i", f"color=c=0x202020:d={D}:s=320x180:r=10",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", path])


def make_rich(path: str) -> None:
    _ffmpeg(["-f", "lavfi", "-i", f"testsrc=duration={D}:size=320x180:rate=10",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", path])


def base_spec(**extra) -> dict:
    spec = {
        "version": 1,
        "expected_duration_s": D,
        "duration_tolerance_s": 0.3,
        "audio": {"required": False},
        "black": {"enabled": False},
        "freeze": {"enabled": False},
    }
    spec.update(extra)
    return spec


class IntentChecksTest(unittest.TestCase):
    tmp: Path

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        make_safe_area_violation(str(cls.tmp / "violation.mp4"))
        make_safe_area_clean(str(cls.tmp / "clean.mp4"))
        make_low_contrast(str(cls.tmp / "lowc.mp4"))
        make_rich(str(cls.tmp / "rich.mp4"))

    def _write_spec(self, name: str, data: dict) -> str:
        p = self.tmp / name
        p.write_text(json.dumps(data), encoding="utf-8")
        return str(p)

    def _check(self, video: str, spec_path: str, out: str) -> tuple[int, dict]:
        proc = subprocess.run(
            [sys.executable, "-m", "renderqa.cli", "check",
             str(self.tmp / video), "--spec", spec_path, "--out", str(self.tmp / out)],
            capture_output=True, text=True, cwd=str(REPO_ROOT))
        report = json.loads((self.tmp / out).read_text(encoding="utf-8"))
        return proc.returncode, report

    def _types(self, report: dict) -> list[str]:
        return [f["type"] for f in report["findings"]]

    def test_effective_chars(self):
        self.assertEqual(_effective_chars("你好世界"), 4)
        self.assertEqual(_effective_chars("abcd"), 2)
        self.assertEqual(_effective_chars("你好ab"), 3)

    def test_safe_area_violation_detected(self):
        spec = self._write_spec("sa_v.json", base_spec(
            safe_area={"enabled": True, "top": 0.05, "left": 0.1, "right": 0.1,
                       "bottom": 0.05}))
        code, report = self._check("violation.mp4", spec, "sa_v.json.out")
        self.assertEqual(code, 0)  # warning severity
        types = self._types(report)
        self.assertIn("safe_area_violation", types)
        f = next(f for f in report["findings"]
                 if f["type"] == "safe_area_violation")
        self.assertEqual(f["evidence"]["margin"], "top")
        self.assertGreater(f["end_s"] - f["start_s"], 0.3)

    def test_safe_area_clean_passes(self):
        spec = self._write_spec("sa_c.json", base_spec(safe_area={"enabled": True}))
        code, report = self._check("clean.mp4", spec, "sa_c.json.out")
        self.assertEqual(code, 0, report["findings"])
        self.assertNotIn("safe_area_violation", self._types(report))

    def test_safe_area_disabled_by_default(self):
        spec = self._write_spec("sa_off.json", base_spec())
        code, report = self._check("violation.mp4", spec, "sa_off.json.out")
        self.assertEqual(code, 0)
        self.assertNotIn("safe_area_violation", self._types(report))

    def test_low_contrast_detected(self):
        spec = self._write_spec("lc.json", base_spec(contrast={"enabled": True}))
        code, report = self._check("lowc.mp4", spec, "lc.json.out")
        self.assertEqual(code, 0)
        types = self._types(report)
        self.assertIn("low_contrast", types)
        f = next(f for f in report["findings"] if f["type"] == "low_contrast")
        self.assertGreater(f["end_s"] - f["start_s"], 0.5)

    def test_low_contrast_clean_passes(self):
        spec = self._write_spec("lc_c.json", base_spec(contrast={"enabled": True}))
        code, report = self._check("rich.mp4", spec, "lc_c.json.out")
        self.assertEqual(code, 0, report["findings"])
        self.assertNotIn("low_contrast", self._types(report))

    def test_subtitle_reading_speed(self):
        spec = self._write_spec("sub.json", base_spec(subtitles={
            "min_chars_per_second": 4.0,
            "cues": [
                {"start_s": 0.5, "end_s": 2.0, "text": "字太少了"},      # 4 chars / 1.5s = 2.67
                {"start_s": 3.0, "end_s": 5.0,
                 "text": "这条字幕字符数足够多不会触发"},                # 14 chars / 2s = 7.0
            ],
        }))
        code, report = self._check("clean.mp4", spec, "sub.json.out")
        self.assertEqual(code, 0)
        speeds = [f for f in report["findings"]
                  if f["type"] == "subtitle_reading_speed"]
        self.assertEqual(len(speeds), 1)
        self.assertAlmostEqual(speeds[0]["evidence"]["chars_per_second"], 2.67,
                               delta=0.01)

    def test_subtitle_with_shots_mapping(self):
        spec = self._write_spec("sub2.json", base_spec(
            subtitles={"cues": [{"start_s": 0.5, "end_s": 4.5, "text": "慢"}]},
            shots=[{"id": "a", "start_s": 0.0, "end_s": 2.0},
                   {"id": "b", "start_s": 2.0, "end_s": 5.0}]))
        _, report = self._check("clean.mp4", spec, "sub2.json.out")
        f = next(f for f in report["findings"]
                 if f["type"] == "subtitle_reading_speed")
        self.assertEqual(f["shot"], "a")

    def test_subtitle_ok_cue_passes(self):
        spec = self._write_spec("sub3.json", base_spec(subtitles={
            "cues": [{"start_s": 0.0, "end_s": 5.0,
                      "text": "这条字幕的阅读速度足够快，完全不会触发任何报警提示"}]}))
        code, report = self._check("clean.mp4", spec, "sub3.json.out")
        self.assertEqual(code, 0)
        self.assertNotIn("subtitle_reading_speed", self._types(report))

    def test_intent_findings_enter_diff_ledger(self):
        dirty = self._write_spec("d.json", base_spec(subtitles={
            "cues": [{"start_s": 0.5, "end_s": 2.0, "text": "慢字幕"}]}))
        clean = self._write_spec("c.json", base_spec(subtitles={
            "cues": [{"start_s": 0.5, "end_s": 2.0, "text": "这条字幕速度足够快了"}]}))
        self._check("clean.mp4", dirty, "old.json")
        self._check("clean.mp4", clean, "new.json")
        result = diff_findings(load_findings(str(self.tmp / "old.json")),
                               load_findings(str(self.tmp / "new.json")))
        self.assertTrue(any(f.type == "subtitle_reading_speed"
                            for f in result.resolved))

    def test_spec_validation(self):
        bad1 = self._write_spec("bad1.json", base_spec(
            safe_area={"enabled": True, "top": 0.9}))
        with self.assertRaises(SpecError):
            load_spec(bad1)
        bad2 = self._write_spec("bad2.json", base_spec(
            subtitles={"cues": [{"start_s": 2.0, "end_s": 1.0, "text": "x"}]}))
        with self.assertRaises(SpecError):
            load_spec(bad2)

    def test_default_path_unaffected(self):
        # no new spec sections -> no intent findings, same as v0.1
        spec = self._write_spec("plain.json", base_spec())
        code, report = self._check("rich.mp4", spec, "plain.json.out")
        self.assertEqual(code, 0, report["findings"])
        intent_types = {"safe_area_violation", "safe_area_unknown",
                        "subtitle_reading_speed", "subtitle_invalid",
                        "low_contrast", "contrast_unknown"}
        self.assertEqual([f for f in report["findings"]
                          if f["type"] in intent_types], [])


if __name__ == "__main__":
    unittest.main()
