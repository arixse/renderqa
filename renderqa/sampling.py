"""Uniform frame sampling to disk — the hook for future VLM spot checks / human review."""

from __future__ import annotations

import subprocess
from pathlib import Path


def extract_frames(
    video: str, frames_dir: str | Path, interval_s: float = 1.0
) -> list[str]:
    """Extract one frame every `interval_s` seconds as JPEGs.

    Returns the list of written file paths (sorted). Does NOT put frames into
    any model context — that decision belongs to a later, explicit step.
    """
    out_dir = Path(frames_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pattern = str(out_dir / "frame_%05d.jpg")
    cmd = [
        "ffmpeg",
        "-hide_banner", "-nostats", "-loglevel", "error",
        "-i", video,
        "-vf", f"fps=1/{interval_s}",
        "-q:v", "2",
        "-y",
        pattern,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        raise RuntimeError(f"frame extraction failed: {proc.stderr.strip()[:500]}")
    return sorted(str(p) for p in out_dir.glob("frame_*.jpg"))
