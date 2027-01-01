"""ffprobe wrapper: stream facts about the rendered file."""

from __future__ import annotations

import json
import subprocess


class ProbeError(RuntimeError):
    pass


def run_ffprobe(video: str) -> dict:
    cmd = [
        "ffprobe",
        "-v", "error",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        video,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except FileNotFoundError as e:
        raise ProbeError("ffprobe not found on PATH; install ffmpeg first") from e
    if proc.returncode != 0:
        raise ProbeError(f"ffprobe failed: {proc.stderr.strip()[:500]}")
    return json.loads(proc.stdout)


def media_facts(video: str) -> dict:
    """Extract the facts renderqa checks care about."""
    data = run_ffprobe(video)
    fmt = data.get("format", {})
    streams = data.get("streams", [])

    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    def _dur(s: dict | None) -> float | None:
        if s is None:
            return None
        for key in ("duration",):
            if s.get(key) is not None:
                try:
                    return float(s[key])
                except (TypeError, ValueError):
                    pass
        return None

    fps: float | None = None
    if video_stream:
        rate = video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate")
        if rate and "/" in rate:
            num, den = rate.split("/", 1)
            try:
                if float(den) != 0:
                    fps = float(num) / float(den)
            except (TypeError, ValueError):
                fps = None

    return {
        "container_duration_s": _float_or_none(fmt.get("duration")),
        "video_duration_s": _dur(video_stream),
        "audio_duration_s": _dur(audio_stream),
        "has_video": video_stream is not None,
        "has_audio": audio_stream is not None,
        "width": video_stream.get("width") if video_stream else None,
        "height": video_stream.get("height") if video_stream else None,
        "fps": fps,
        "nb_streams": len(streams),
    }


def _float_or_none(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None
