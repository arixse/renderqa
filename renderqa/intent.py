"""Design-intent checks beyond technical parameters (issue #3).

Three check families, all opt-in via the spec (see docs/SPEC_SCHEMA.md):

1. Safe-area violations (`safe_area`): the spec declares margins that must
   stay clean (text / key elements out of bounds). Pure-signal MVP proxy:
   bright pixels (luma > threshold) inside a declared margin strip. Intended
   for motion-graphics / UI-style renders where the margins are designed to
   be empty; a full-bleed video will trip it, so it is disabled by default.

2. Subtitle reading speed (`subtitles`): spec-declared cues with text and
   display duration; flags cues whose chars-per-second is below the minimum
   reading speed. CJK chars count 1, other chars count 1/2 (rounded up).

3. Low contrast (`contrast`): per-frame luma range (YMAX - YMIN from ffmpeg
   `signalstats`) below a floor for longer than `min_duration_s` -> finding.
   Note: segments that are already flagged as black frames will also show a
   collapsed luma range; both findings may appear for the same time range.

All findings share the standard Finding schema and land in the same ledger.
"""

from __future__ import annotations

import re
import subprocess

from .findings import Finding

_TIMEOUT = 600

_SIGSTATS_TIME_RE = re.compile(r"pts_time:([\d.]+)")
_SIGSTATS_KEY_RE = re.compile(r"lavfi\.signalstats\.([A-Z0-9]+)=([-\d.]+)")


def _run_ffmpeg(args: list[str]) -> tuple[str, str]:
    cmd = ["ffmpeg", "-hide_banner", "-nostats", *args, "-f", "null", "-"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=_TIMEOUT)
    except FileNotFoundError as e:
        raise RuntimeError("ffmpeg not found on PATH; install ffmpeg first") from e
    return proc.stdout, proc.stderr


def parse_signalstats(out: str, err: str) -> list[dict]:
    """Parse `signalstats,metadata=print` output into per-frame dicts."""
    frames: list[dict] = []
    current: dict | None = None
    for line in (out + "\n" + err).splitlines():
        mt = _SIGSTATS_TIME_RE.search(line)
        if mt:
            current = {"t": float(mt.group(1))}
            frames.append(current)
            continue
        if current is not None:
            mk = _SIGSTATS_KEY_RE.search(line)
            if mk:
                try:
                    current[mk.group(1)] = float(mk.group(2))
                except ValueError:
                    pass
    return [f for f in frames if "t" in f]


def _segments(samples: list[float], last_t: float) -> list[tuple[float, float]]:
    """Merge consecutive violating sample times into (start, end) segments."""
    if not samples:
        return []
    times = sorted(samples)
    if len(times) >= 2:
        diffs = [b - a for a, b in zip(times, times[1:]) if b > a]
        dt = sorted(diffs)[len(diffs) // 2] if diffs else 0.0
    else:
        dt = max(last_t / 10.0, 0.1)
    segs: list[tuple[float, float]] = []
    start = prev = times[0]
    for t in times[1:]:
        if t - prev > dt * 1.5 + 1e-6:
            segs.append((start, prev + dt))
            start = t
        prev = t
    segs.append((start, prev + dt))
    return segs


def check_safe_area(video: str, spec, facts: dict) -> list[Finding]:
    sa = spec.safe_area
    if not sa.enabled:
        return []
    w, h = facts.get("width"), facts.get("height")
    if not w or not h:
        return [Finding(type="safe_area_unknown", severity="warning",
                        message="safe-area check skipped: frame size unknown")]
    w, h = int(w), int(h)
    strips = [
        ("top", w, max(1, int(h * sa.top)), 0, 0),
        ("bottom", w, max(1, int(h * sa.bottom)), 0, h - max(1, int(h * sa.bottom))),
        ("left", max(1, int(w * sa.left)), h, 0, 0),
        ("right", max(1, int(w * sa.right)), h, w - max(1, int(w * sa.right)), 0),
    ]
    findings: list[Finding] = []
    for name, sw, sh, x, y in strips:
        vf = (
            f"crop={sw}:{sh}:{x}:{y},"
            f"geq=lum='if(gt(lum(X,Y),{int(sa.luma_threshold)}),255,0)':cb=128:cr=128,"
            "signalstats,metadata=print"
        )
        out, err = _run_ffmpeg(["-i", video, "-an", "-vf", vf])
        frames = parse_signalstats(out, err)
        if not frames:
            continue
        last_t = frames[-1]["t"]
        viol = [f["t"] for f in frames
                if f.get("YAVG", 0.0) / 255.0 > sa.max_bright_ratio]
        max_ratio = max((f.get("YAVG", 0.0) / 255.0 for f in frames), default=0.0)
        for start, end in _segments(viol, last_t):
            if end - start >= sa.min_duration_s:
                findings.append(
                    Finding(
                        type="safe_area_violation",
                        severity="warning",
                        shot=spec.shot_for(start),
                        start_s=start, end_s=end,
                        message=(
                            f"bright content inside {name} safe-area margin "
                            f"for {end - start:.2f}s (peak {max_ratio * 100:.2f}% "
                            f"of pixels above luma {int(sa.luma_threshold)}; "
                            f"limit {sa.max_bright_ratio * 100:.2f}%)"
                        ),
                        evidence={
                            "margin": name,
                            "peak_bright_ratio": round(max_ratio, 4),
                            "luma_threshold": int(sa.luma_threshold),
                        },
                    )
                )
    return findings


def _effective_chars(text: str) -> int:
    """CJK chars count 1; other visible chars count 1/2, rounded up."""
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff"
              or "\u3000" <= ch <= "\u303f" or "\uff00" <= ch <= "\uffef")
    other = len(text) - cjk
    return cjk + (other + 1) // 2


def check_subtitles(video: str, spec, facts: dict) -> list[Finding]:
    sub = spec.subtitles
    if not sub.cues:
        return []
    findings: list[Finding] = []
    for i, cue in enumerate(sub.cues):
        dur = cue.end_s - cue.start_s
        if dur <= 0:
            findings.append(
                Finding(type="subtitle_invalid", severity="warning",
                        shot=spec.shot_for(cue.start_s),
                        start_s=cue.start_s, end_s=cue.end_s,
                        message=f"subtitle cue #{i + 1} has non-positive duration")
            )
            continue
        chars = _effective_chars(cue.text)
        cps = chars / dur
        if cps < sub.min_chars_per_second:
            findings.append(
                Finding(
                    type="subtitle_reading_speed",
                    severity="warning",
                    shot=spec.shot_for(cue.start_s),
                    start_s=cue.start_s, end_s=cue.end_s,
                    message=(
                        f"subtitle cue #{i + 1}: {chars} chars in {dur:.2f}s "
                        f"= {cps:.2f} chars/s < minimum {sub.min_chars_per_second:.2f}"
                    ),
                    evidence={
                        "chars": chars,
                        "duration_s": round(dur, 3),
                        "chars_per_second": round(cps, 2),
                        "min_chars_per_second": sub.min_chars_per_second,
                    },
                )
            )
    return findings


def check_contrast(video: str, spec, facts: dict) -> list[Finding]:
    c = spec.contrast
    if not c.enabled:
        return []
    out, err = _run_ffmpeg(["-i", video, "-an", "-vf",
                            "signalstats,metadata=print"])
    frames = parse_signalstats(out, err)
    if not frames:
        return [Finding(type="contrast_unknown", severity="warning",
                        message="contrast check skipped: no signalstats output")]
    last_t = frames[-1]["t"]
    low = [f["t"] for f in frames
           if f.get("YMAX", 0.0) - f.get("YMIN", 0.0) < c.min_luma_range]
    findings: list[Finding] = []
    for start, end in _segments(low, last_t):
        if end - start >= c.min_duration_s:
            findings.append(
                Finding(
                    type="low_contrast",
                    severity="warning",
                    shot=spec.shot_for(start),
                    start_s=start, end_s=end,
                    message=(
                        f"low luma contrast (YMAX-YMIN below "
                        f"{c.min_luma_range:.0f}) for {end - start:.2f}s"
                    ),
                    evidence={"min_luma_range": c.min_luma_range},
                )
            )
    return findings


def run_intent_checks(video: str, spec, facts: dict) -> list[Finding]:
    findings: list[Finding] = []
    findings += check_safe_area(video, spec, facts)
    findings += check_subtitles(video, spec, facts)
    findings += check_contrast(video, spec, facts)
    return findings
