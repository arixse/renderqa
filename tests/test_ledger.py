"""Tests for the project-local finding ledger (issue #4).

End to end through the CLI with ffmpeg-synthesized videos: auto-ledger on
check, default diff between the two latest entries, --against historical
diff, history filtering by type/shot/video. Only stdlib + ffmpeg required.

    python -m unittest tests.test_ledger -v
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

from renderqa import ledger as ledger_mod  # noqa: E402

D = 3.0

SPEC = {
    "version": 1,
    "fps": 10,
    "expected_duration_s": D,
    "audio": {"required": True},
    "shots": [
        {"id": "shot-01", "start_s": 0.0, "end_s": 1.5, "note": "a"},
        {"id": "shot-02", "start_s": 1.5, "end_s": D, "note": "b"},
    ],
}


def _ffmpeg(args: list[str]) -> None:
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args],
                   check=True, capture_output=True)


def make_bad_video(path: str) -> None:
    """Black frames, no audio -> error findings."""
    _ffmpeg(["-f", "lavfi", "-i", f"color=c=black:d={D}:s=320x180:r=10",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", path])


def make_good_video(path: str) -> None:
    """Moving test pattern + sine audio -> clean."""
    _ffmpeg([
        "-f", "lavfi", "-i", f"testsrc2=d={D}:s=320x180:r=10",
        "-f", "lavfi", "-i", f"sine=d={D}",
        "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-c:a", "aac", path,
    ])


def _run_cli(*args: str, cwd: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "renderqa.cli", *args],
        cwd=cwd or str(REPO_ROOT), capture_output=True, text=True,
    )


class TestLedger(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.ledger = self.root / ".renderqa" / "ledger"
        self.spec = self.root / "spec.json"
        self.spec.write_text(json.dumps(SPEC), encoding="utf-8")
        self.bad = str(self.root / "bad.mp4")
        self.good = str(self.root / "good.mp4")
        make_bad_video(self.bad)
        make_good_video(self.good)

    def test_check_auto_writes_ledger_with_meta(self) -> None:
        proc = _run_cli("check", self.bad, "--spec", str(self.spec),
                        "--ledger-dir", str(self.ledger))
        self.assertEqual(proc.returncode, 1)  # error findings expected
        self.assertIn("ledger entry ->", proc.stdout)
        entries = ledger_mod.list_entries(self.ledger)
        self.assertEqual(len(entries), 1)
        entry = json.loads(entries[0].read_text(encoding="utf-8"))
        self.assertEqual(entry["schema"], "renderqa/ledger@1")
        meta = entry["meta"]
        self.assertRegex(meta["timestamp"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertEqual(meta["spec_version"], 1)
        self.assertEqual(meta["spec"], str(self.spec))
        self.assertEqual(meta["video"], self.bad)
        self.assertTrue(meta["renderqa_version"])
        self.assertIn("findings", entry["report"])

    def test_no_ledger_flag(self) -> None:
        proc = _run_cli("check", self.good, "--spec", str(self.spec),
                        "--ledger-dir", str(self.ledger), "--no-ledger")
        self.assertEqual(proc.returncode, 0)
        self.assertNotIn("ledger entry ->", proc.stdout)
        self.assertEqual(ledger_mod.list_entries(self.ledger), [])

    def test_check_then_default_diff_no_out_needed(self) -> None:
        # acceptance: check -> diff with no manual --out bookkeeping
        self.assertEqual(_run_cli("check", self.bad, "--spec", str(self.spec),
                                  "--ledger-dir", str(self.ledger)).returncode, 1)
        self.assertEqual(_run_cli("check", self.good, "--spec", str(self.spec),
                                  "--ledger-dir", str(self.ledger)).returncode, 0)
        proc = _run_cli("diff", "--ledger-dir", str(self.ledger))
        self.assertEqual(proc.returncode, 0)
        self.assertIn("regression diff:", proc.stdout)
        self.assertIn("new findings:", proc.stdout)
        # bad -> good: the black/no-audio errors got resolved, none new
        self.assertNotIn("error-level finding(s)", proc.stdout)
        entries = ledger_mod.list_entries(self.ledger)
        self.assertIn(entries[-2].name, proc.stdout)
        self.assertIn(entries[-1].name, proc.stdout)

    def test_diff_against_index_and_prefix(self) -> None:
        for v in (self.bad, self.good, self.bad):
            _run_cli("check", str(v), "--spec", str(self.spec),
                     "--ledger-dir", str(self.ledger))
        entries = ledger_mod.list_entries(self.ledger)
        self.assertEqual(len(entries), 3)

        proc = _run_cli("diff", "--ledger-dir", str(self.ledger), "--against", "2")
        self.assertEqual(proc.returncode, 0)
        self.assertIn(entries[0].name, proc.stdout)  # two runs back
        self.assertIn(entries[-1].name, proc.stdout)

        proc = _run_cli("diff", "--ledger-dir", str(self.ledger),
                        "--against", entries[0].stem)  # unique prefix
        self.assertEqual(proc.returncode, 0)
        self.assertIn(entries[0].name, proc.stdout)

    def test_diff_with_fewer_than_two_entries_fails_cleanly(self) -> None:
        _run_cli("check", self.good, "--spec", str(self.spec),
                 "--ledger-dir", str(self.ledger))
        proc = _run_cli("diff", "--ledger-dir", str(self.ledger))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("error:", proc.stderr)

    def test_history_filters(self) -> None:
        _run_cli("check", self.bad, "--spec", str(self.spec),
                 "--ledger-dir", str(self.ledger))
        _run_cli("check", self.good, "--spec", str(self.spec),
                 "--ledger-dir", str(self.ledger))

        proc = _run_cli("history", "--ledger-dir", str(self.ledger))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.count("video="), 2)

        proc = _run_cli("history", "--ledger-dir", str(self.ledger),
                        "--type", "black_frames")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.count("black_frames"), 1)

        proc = _run_cli("history", "--ledger-dir", str(self.ledger),
                        "--shot", "shot-02")
        self.assertEqual(proc.returncode, 0)
        # shot-02 holds no findings in either entry: headers still printed
        self.assertEqual(proc.stdout.count("video="), 2)

        proc = _run_cli("history", "--ledger-dir", str(self.ledger),
                        "--video", self.good)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.count("video="), 1)
        self.assertIn("good.mp4", proc.stdout)

    def test_load_findings_reads_ledger_entry(self) -> None:
        from renderqa.diff import load_findings
        _run_cli("check", self.bad, "--spec", str(self.spec),
                 "--ledger-dir", str(self.ledger))
        entry = ledger_mod.list_entries(self.ledger)[0]
        findings = load_findings(str(entry))
        self.assertTrue(findings)
        self.assertTrue(all(f.id for f in findings))


if __name__ == "__main__":
    unittest.main()
