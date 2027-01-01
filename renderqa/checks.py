"""Pure-signal checks over the rendered file. Zero model calls, zero cost."""

from __future__ import annotations

import re
import subprocess

from .findings import Finding
from .intent import run_intent_checks
from .probe import media_facts
from .spec import Spec

_TIMEOUT = 600


def _run_ffmpeg(args: list[str]) -> str:
    cmd = ["ffmpeg", "-hide_banner", "-nostats", *args, "-f", "null", "-"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=_TIMEOUT)
    except FileNotFoundError as e:
        raise RuntimeError("ffmpeg not found on PATH; install ffmpeg first") from e
    return proc.stderr


def check_duration(video: str, spec: Spec, facts: dict) -> list[Finding]:
    out: list[Finding] = []
    if spec.expected_duration_s is None:
        return out
    actual = facts.get("video_duration_s")
    if actual is None:
        actual = facts.get("container_duration_s")
    if actual is None:
        out.append(
            Finding(type="duration_unknown", severity="warning",
                    message="could not determine video duration")
        )
        return out
    delta = abs(actual - spec.expected_duration_s)
    if delta > spec.duration_tolerance_s:
        out.append(
            Finding(type="duration_mismatch", severity="error",
                    start_s=0.0, end_s=actual,
                    message=(
                        f"duration {actual:.2f}s vs expected {spec.expected_duration_s:.2f}s "
                        f"(tolerance {spec.duration_tolerance_s:.2f}s)"
                    ),
                    evidence={"actual_s": round(actual, 3),
                              "expected_s": spec.expected_duration_s},
                )
        )
    return out


def check_audio(video: str, spec: Spec, facts: dict) -> list[Finding]:
    out: list[Finding] = []
    if not facts.get("has_audio"):
        if spec.audio.required:
            out.append(
                Finding(type="audio_missing", severity="error",
                        message="no audio stream but spec requires audio")
            )
        else:
            out.append(
                Finding(type="audio_missing", severity="info",
                        message="no audio stream (spec: audio optional)")
            )
        return out

    vd = facts.get("video_duration_s")
    ad = facts.get("audio_duration_s")
    if vd is not None and ad is not None and abs(vd - ad) > 0.1:
        out.append(
            Finding(type="av_duration_drift", severity="warning",
                    start_s=0.0, end_s=max(vd, ad),
                    message=(
                        f"video/audio duration drift {abs(vd - ad):.2f}s "
                        f"(video {vd:.2f}s, audio {ad:.2f}s) — possible A/V desync"
                    ),
                    evidence={"video_s": round(vd, 3), "audio_s": round(ad, 3)},
                )
        )
    return out


_BLACK_RE = re.compile(
    r"black_start:(?P<start>[\d.]+)\s+black_end:(?P<end>[\d.]+)\s+black_duration:(?P<dur>[\d.]+)"
)


def check_black(video: str, spec: Spec) -> list[Finding]:
    if not spec.black.enabled:
        return []
    stderr = _run_ffmpeg(["-i", video, "-an",
                          "-vf", f"blackdetect=d={spec.black.min_duration_s}:pix_th=0.10"])
    out: list[Finding] = []
    for m in _BLACK_RE.finditer(stderr):
        start, end, dur = float(m["start"]), float(m["end"]), float(m["dur"])
        out.append(
            Finding(type="black_frames", severity="error",
                    shot=spec.shot_for(start),
                    start_s=start, end_s=end,
                    message=f"black segment {dur:.2f}s (threshold {spec.black.min_duration_s:.2f}s)",
                    evidence={"black_duration": round(dur, 3)},
                )
        )
    return out


_FREEZE_START_RE = re.compile(r"freeze_start:\s*(?P<start>[\d.]+)")
_FREEZE_DUR_RE = re.compile(r"freeze_duration:\s*(?P<dur>[\d.]+)")


def check_freeze(video: str, spec: Spec) -> list[Finding]:
    if not spec.freeze.enabled:
        return []
    stderr = _run_ffmpeg(["-i", video, "-an",
                          "-vf", f"freezedetect=n=0.003:d={spec.freeze.min_duration_s}"])
    out: list[Finding] = []
    pending_start: float | None = None
    for line in stderr.splitlines():
        ms = _FREEZE_START_RE.search(line)
        if ms:
            pending_start = float(ms["start"])
            continue
        md = _FREEZE_DUR_RE.search(line)
        if md and pending_start is not None:
            dur = float(md["dur"])
            start = pending_start
            out.append(
                Finding(type="frozen_frames", severity="warning",
                        shot=spec.shot_for(start),
                        start_s=start, end_s=start + dur,
                        message=(
                            f"frozen segment {dur:.2f}s (threshold {spec.freeze.min_duration_s:.2f}s)"
                        ),
                        evidence={"freeze_duration": round(dur, 3)},
                    )
            )
            pending_start = None
    return out


_MEAN_RE = re.compile(r"mean_volume:\s*(-?[\d.]+)\s*dB")


def check_loudness(video: str, spec: Spec, facts: dict) -> list[Finding]:
    if spec.loudness.max_mean_volume_db is None or not facts.get("has_audio"):
        return []
    stderr = _run_ffmpeg(["-i", video, "-vn", "-af", "volumedetect"])
    m = _MEAN_RE.search(stderr)
    if not m:
        return [Finding(type="loudness_unknown", severity="warning",
                        message="volumedetect produced no mean_volume")]
    mean_db = float(m.group(1))
    limit = spec.loudness.max_mean_volume_db
    if mean_db > limit:
        out_type = "loudness_exceeded"
        out = [
            Finding(type=out_type, severity="warning",
                    message=(
                        f"mean volume {mean_db:.1f} dB exceeds limit {limit:.1f} dB "
                        "(check for clipping / over-loud music)"
                    ),
                    evidence={"mean_volume_db": mean_db, "limit_db": limit},
                )
        ]
        return out
    return []


def run_all_checks(video: str, spec: Spec) -> tuple[list[Finding], dict]:
    facts = media_facts(video)
    findings: list[Finding] = []
    if not facts.get("has_video"):
        findings.append(Finding(type="video_missing", severity="error",
                                message="no video stream in file"))
        return findings, facts
    findings += check_duration(video, spec, facts)
    findings += check_audio(video, spec, facts)
    findings += check_black(video, spec)
    findings += check_freeze(video, spec)
    findings += check_loudness(video, spec, facts)
    findings += run_intent_checks(video, spec, facts)
    return findings, facts
