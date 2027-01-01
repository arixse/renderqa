"""Smoke tests for the VLM spot-check worker (issue #2).

Runs entirely offline: a local mock OpenAI-compatible server stands in for the
VLM endpoint. Only stdlib + ffmpeg are required.

    python -m unittest tests.test_vlm_worker -v
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from renderqa.diff import diff_findings, load_findings  # noqa: E402
from renderqa.vlm import (  # noqa: E402
    VlmConfigError,
    _parse_json_block,
    resolve_config,
)

VIDEO_W = 320
VIDEO_H = 180
DURATION_S = 10.0  # matches examples/spec.example.json expected_duration_s


def make_test_video(path: str) -> None:
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"testsrc=duration={DURATION_S}:size={VIDEO_W}x{VIDEO_H}:rate=10",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={DURATION_S}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
        path,
    ]
    subprocess.run(cmd, check=True, capture_output=True)


_FINDING_ANSWER = json.dumps({
    "findings": [{
        "type": "text_cropped",
        "severity": "error",
        "message": "subtitle clipped at bottom edge",
        "confidence": 0.9,
    }]
})


class _MockVlmHandler(BaseHTTPRequestHandler):
    answer: str = '{"findings": []}'
    status: int = 200

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.status != 200:
            self.send_response(self.status)
            self.end_headers()
            self.wfile.write(b'{"error": {"message": "boom"}}')
            return
        # sanity: request must carry auth + a base64 image
        assert self.headers.get("Authorization", "").startswith("Bearer ")
        content = body["messages"][-1]["content"]
        assert any(p.get("type") == "image_url" for p in content)
        payload = json.dumps({
            "choices": [{"message": {"content": self.answer}}]
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):  # silence request logging
        pass


class VlmWorkerTest(unittest.TestCase):
    server: ThreadingHTTPServer | None = None

    @classmethod
    def setUpClass(cls):
        tmp = Path(tempfile.mkdtemp())
        cls.video_path = tmp / "test.mp4"
        make_test_video(str(cls.video_path))
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _MockVlmHandler)
        cls.base_url = f"http://127.0.0.1:{cls.server.server_address[1]}/v1"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        if cls.server:
            cls.server.shutdown()
        cls.video_path.unlink(missing_ok=True)

    def _run_check(self, extra_args, env_extra):
        env = os.environ.copy()
        env.pop("RENDERQA_VLM_API_KEY", None)
        env.update(env_extra)
        cmd = [sys.executable, "-m", "renderqa.cli", "check", str(self.video_path),
               "--spec", str(REPO_ROOT / "examples" / "spec.example.json"),
               "--vlm", "--vlm-base-url", self.base_url, *extra_args]
        return subprocess.run(cmd, capture_output=True, text=True, env=env,
                              cwd=str(REPO_ROOT))

    def test_parse_json_block_variants(self):
        self.assertEqual(_parse_json_block('{"findings": []}'), {"findings": []})
        self.assertEqual(
            _parse_json_block('Sure!\n```json\n{"findings": []}\n```'),
            {"findings": []})
        self.assertEqual(
            _parse_json_block('noise {"findings":[{"type":"low_contrast"}]} tail'),
            {"findings": [{"type": "low_contrast"}]})

    def test_resolve_config_requires_key(self):
        with self.assertRaises(VlmConfigError):
            resolve_config()

    def test_check_vlm_happy_path_finding(self):
        _MockVlmHandler.answer = _FINDING_ANSWER
        proc = self._run_check(["--out", str(self._tmp("finding.json"))],
                               {"RENDERQA_VLM_API_KEY": "test-key"})
        self.assertEqual(proc.returncode, 1, proc.stderr)  # VLM error finding fails run
        data = json.loads(Path(self._tmp("finding.json")).read_text("utf-8"))
        vlm_findings = [f for f in data["findings"] if f["type"].startswith("vlm_")]
        self.assertTrue(vlm_findings)
        self.assertEqual(vlm_findings[0]["type"], "vlm_text_cropped")
        self.assertIn("frame", vlm_findings[0]["evidence"])

    def test_check_vlm_error_finding_fails_run(self):
        _MockVlmHandler.answer = _FINDING_ANSWER
        proc = self._run_check([], {"RENDERQA_VLM_API_KEY": "test-key"})
        self.assertEqual(proc.returncode, 1)  # vlm error -> exit 1 like any finding

    def test_check_vlm_clean_answer(self):
        _MockVlmHandler.answer = '{"findings": []}'
        proc = self._run_check([], {"RENDERQA_VLM_API_KEY": "test-key"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("vlm_unavailable", proc.stdout)

    def test_check_vlm_endpoint_error_degrades(self):
        _MockVlmHandler.status = 500
        try:
            out_path = self._tmp("degraded.json")
            proc = self._run_check(["--out", out_path],
                                   {"RENDERQA_VLM_API_KEY": "test-key"})
            self.assertEqual(proc.returncode, 0, proc.stderr)  # degraded, not blocked
            data = json.loads(Path(out_path).read_text("utf-8"))
            types = [f["type"] for f in data["findings"]]
            self.assertIn("vlm_unavailable", types)
            self.assertEqual(data["findings"][
                types.index("vlm_unavailable")]["severity"], "warning")
        finally:
            _MockVlmHandler.status = 200

    def test_check_vlm_missing_key_degrades(self):
        out_path = self._tmp("nokey.json")
        proc = self._run_check(["--out", out_path], {})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(Path(out_path).read_text("utf-8"))
        types = [f["type"] for f in data["findings"]]
        self.assertIn("vlm_unavailable", types)

    def test_vlm_findings_diff_with_pure_signal(self):
        _MockVlmHandler.answer = _FINDING_ANSWER
        old_path = self._tmp("old.json")
        new_path = self._tmp("new.json")
        proc = self._run_check(["--out", old_path], {"RENDERQA_VLM_API_KEY": "k"})
        self.assertEqual(proc.returncode, 1)  # vlm error in new version
        _MockVlmHandler.answer = '{"findings": []}'
        proc = self._run_check(["--out", new_path], {"RENDERQA_VLM_API_KEY": "k"})
        self.assertEqual(proc.returncode, 0)
        result = diff_findings(load_findings(old_path), load_findings(new_path))
        self.assertTrue(any(f.type == "vlm_text_cropped" for f in result.resolved))

    def _tmp(self, name: str) -> str:
        base = Path(self.video_path).parent
        return str(base / name)


if __name__ == "__main__":
    unittest.main()
