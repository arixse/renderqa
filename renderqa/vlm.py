"""Optional VLM spot-check worker (BYOK, OpenAI-compatible chat completions API).

Design goals (issue #2):
- Strictly opt-in: only runs when `renderqa check --vlm` is passed. The default
  zero-cost path never touches the network.
- BYOK: the API key never goes on the command line. It is read from the
  RENDERQA_VLM_API_KEY environment variable.
- Findings share the exact same Finding schema as the pure-signal checks, so
  they land in the same ledger and diff like everything else. VLM finding types
  are prefixed with `vlm_` to make their provenance explicit.
- Graceful degradation: if the VLM is unreachable / misconfigured / returns
  garbage, we emit one `vlm_unavailable` warning finding and keep the
  pure-signal results. A missing VLM must never block a check run.

Pure Python stdlib: urllib.request for HTTP, no third-party dependency.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from .findings import SEVERITIES, Finding
from .sampling import extract_frames

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"

VLM_FINDING_TYPES = (
    "element_occlusion",     # 元素遮挡
    "text_cropped",          # 文字裁切
    "low_contrast",          # 低对比
    "composition_violation",  # 构图越界
)

_SYSTEM_PROMPT = (
    "You are a strict video QC reviewer. You inspect a single frame from an "
    "AI-generated video and report visible design defects. Answer with ONLY a "
    "JSON object, no prose. Schema:\n"
    '{"findings": [{"type": "<element_occlusion|text_cropped|low_contrast|'
    'composition_violation>", "severity": "<info|warning|error>", '
    '"message": "<short English or Chinese description>", "confidence": <0..1>}]}\n'
    "Report only defects you actually see in the frame. If the frame is clean, "
    'return {"findings": []}. Never invent findings.'
)

_FRAME_TIMEOUT_S = 120


class VlmConfigError(RuntimeError):
    """VLM requested but misconfigured (e.g. no API key)."""


class VlmUnavailableError(RuntimeError):
    """VLM endpoint failed (network, HTTP error, unparseable answer)."""


def resolve_config(args=None) -> dict:
    """Collect VLM settings from CLI args (fallback) then environment."""
    env_key = os.environ.get("RENDERQA_VLM_API_KEY", "")
    cfg = {
        "api_key": env_key,
        "base_url": (getattr(args, "vlm_base_url", None)
                     or os.environ.get("RENDERQA_VLM_BASE_URL")
                     or DEFAULT_BASE_URL).rstrip("/"),
        "model": (getattr(args, "vlm_model", None)
                  or os.environ.get("RENDERQA_VLM_MODEL")
                  or DEFAULT_MODEL),
    }
    if not cfg["api_key"]:
        raise VlmConfigError(
            "VLM API key is empty; set RENDERQA_VLM_API_KEY "
            "(BYOK: renderqa never ships or stores your key)"
        )
    return cfg


def _chat_completion(cfg: dict, frame_path: str, timestamp_s: float) -> dict:
    with open(frame_path, "rb") as fh:
        b64 = base64.b64encode(fh.read()).decode("ascii")
    payload = {
        "model": cfg["model"],
        "temperature": 0,
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            f"Frame extracted at t={timestamp_s:.2f}s. "
                            "Report defects as JSON."
                        ),
                    },
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                    },
                ],
            },
        ],
    }
    req = urllib.request.Request(
        f"{cfg['base_url']}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {cfg['api_key']}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=_FRAME_TIMEOUT_S) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    content = data["choices"][0]["message"]["content"]
    return _parse_json_block(content)


def _parse_json_block(content: str) -> dict:
    """Leniently extract the JSON object from a model answer."""
    text = content.strip()
    if text.startswith("```"):
        # strip a markdown fence if the model added one despite instructions
        text = text.split("`", 2)[-1]
        if text.startswith("json"):
            text = text[4:]
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError(f"no JSON object in VLM answer: {content[:200]!r}")
    return json.loads(text[start:end + 1])


def _findings_from_frame(
    answer: dict, timestamp_s: float, frame_path: str, spec, model: str
) -> list[Finding]:
    out: list[Finding] = []
    raw_items = answer.get("findings")
    if not isinstance(raw_items, list):
        raw_items = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        vtype = str(item.get("type", "other"))
        if vtype not in VLM_FINDING_TYPES:
            vtype = "other"
        severity = str(item.get("severity", "warning"))
        if severity not in SEVERITIES:
            severity = "warning"
        try:
            confidence = float(item.get("confidence", 1.0))
        except (TypeError, ValueError):
            confidence = 1.0
        message = str(item.get("message", "VLM reported a defect")).strip()
        out.append(
            Finding(
                type=f"vlm_{vtype}",
                severity=severity,
                message=f"[frame @ {timestamp_s:.2f}s] {message}",
                shot=spec.shot_for(timestamp_s),
                start_s=timestamp_s,
                evidence={
                    "frame": Path(frame_path).name,
                    "confidence": round(confidence, 2),
                    "model": model,
                },
            )
        )
    return out


def run_vlm_checks(
    video: str,
    spec,
    interval_s: float = 1.0,
    frames_dir: str | None = None,
    frames: list[str] | None = None,
    cfg: dict | None = None,
) -> tuple[list[Finding], str | None]:
    """Run VLM spot checks over sampled frames.

    Returns (findings, note). `note` is a human-readable degradation reason or
    None when the VLM pass completed normally. Findings are always valid
    Finding objects sharing the main ledger schema.
    """
    if cfg is None:
        cfg = resolve_config()

    temp_dir: str | None = None
    try:
        if frames is None:
            if frames_dir:
                frames = extract_frames(video, frames_dir, interval_s=interval_s)
            else:
                temp_dir = tempfile.mkdtemp(prefix="renderqa_vlm_")
                frames = extract_frames(video, temp_dir, interval_s=interval_s)
        if not frames:
            return [], "no frames sampled; VLM pass skipped"

        findings: list[Finding] = []
        step = max(1, len(frames) // 12)  # cap cost: at most ~12 frames per run
        sampled = frames[::step]
        for frame_path in sampled:
            idx = int(Path(frame_path).stem.split("_")[-1])
            timestamp_s = idx * interval_s
            try:
                answer = _chat_completion(cfg, frame_path, timestamp_s)
            except (urllib.error.URLError, OSError, ValueError, KeyError,
                    json.JSONDecodeError) as e:
                note = (
                    f"VLM unavailable at frame {Path(frame_path).name} "
                    f"({type(e).__name__}: {str(e)[:160]}); "
                    f"keeping {len(findings)} finding(s) collected so far"
                )
                findings.append(
                    Finding(
                        type="vlm_unavailable",
                        severity="warning",
                        message=f"VLM spot check degraded: {note}",
                        shot=spec.shot_for(timestamp_s),
                        start_s=timestamp_s,
                    )
                )
                return findings, note
            findings += _findings_from_frame(
                answer, timestamp_s, frame_path, spec, cfg["model"]
            )
        return findings, None
    finally:
        if temp_dir and Path(temp_dir).is_dir():
            shutil.rmtree(temp_dir, ignore_errors=True)
