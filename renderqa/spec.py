"""Load and validate a renderqa spec (what "correct" looks like)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


class SpecError(ValueError):
    pass


@dataclass
class BlackSpec:
    enabled: bool = True
    min_duration_s: float = 0.1


@dataclass
class FreezeSpec:
    enabled: bool = True
    min_duration_s: float = 1.0


@dataclass
class LoudnessSpec:
    max_mean_volume_db: float | None = None


@dataclass
class AudioSpec:
    required: bool = True


@dataclass
class SafeAreaSpec:
    """Declared margins that must stay clean (opt-in; heuristic proxy)."""
    enabled: bool = False
    top: float = 0.05        # fraction of frame height
    bottom: float = 0.05
    left: float = 0.10       # fraction of frame width
    right: float = 0.10
    luma_threshold: int = 200
    max_bright_ratio: float = 0.005
    min_duration_s: float = 0.3


@dataclass
class SubtitleCue:
    start_s: float
    end_s: float
    text: str


@dataclass
class SubtitlesSpec:
    """Spec-declared subtitle cues with a minimum reading speed (opt-in)."""
    min_chars_per_second: float = 4.0
    cues: list[SubtitleCue] = field(default_factory=list)


@dataclass
class ContrastSpec:
    """Per-frame luma-range floor (opt-in; heuristic proxy)."""
    enabled: bool = False
    min_luma_range: float = 32.0
    min_duration_s: float = 0.5


@dataclass
class Shot:
    id: str
    start_s: float
    end_s: float
    note: str = ""

    def contains(self, t: float) -> bool:
        return self.start_s <= t < self.end_s


@dataclass
class Spec:
    path: str
    version: int = 1
    fps: float | None = None
    expected_duration_s: float | None = None
    duration_tolerance_s: float = 0.2
    audio: AudioSpec = field(default_factory=AudioSpec)
    loudness: LoudnessSpec = field(default_factory=LoudnessSpec)
    black: BlackSpec = field(default_factory=BlackSpec)
    freeze: FreezeSpec = field(default_factory=FreezeSpec)
    safe_area: SafeAreaSpec = field(default_factory=SafeAreaSpec)
    subtitles: SubtitlesSpec = field(default_factory=SubtitlesSpec)
    contrast: ContrastSpec = field(default_factory=ContrastSpec)
    shots: list[Shot] = field(default_factory=list)

    def shot_for(self, t: float) -> str | None:
        for shot in self.shots:
            if shot.contains(t):
                return shot.id
        return None


def load_spec(path: str | Path) -> Spec:
    p = Path(path)
    if not p.is_file():
        raise SpecError(f"spec file not found: {p}")
    raw = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise SpecError("spec root must be a JSON object")
    version = raw.get("version", 1)
    if version != 1:
        raise SpecError(f"unsupported spec version: {version}")

    shots: list[Shot] = []
    seen_ids: set[str] = set()
    prev_end = 0.0
    for i, s in enumerate(raw.get("shots", []) or []):
        sid = str(s.get("id", f"shot-{i + 1:02d}"))
        if sid in seen_ids:
            raise SpecError(f"duplicate shot id: {sid}")
        seen_ids.add(sid)
        start = float(s.get("start_s", prev_end))
        end = float(s.get("end_s", start))
        if end <= start:
            raise SpecError(f"shot {sid}: end_s must be greater than start_s")
        prev_end = end
        shots.append(Shot(id=sid, start_s=start, end_s=end, note=str(s.get("note", ""))))

    audio_raw = raw.get("audio") or {}
    loudness_raw = raw.get("loudness") or {}
    black_raw = raw.get("black") or {}
    freeze_raw = raw.get("freeze") or {}
    safe_area_raw = raw.get("safe_area") or {}
    subtitles_raw = raw.get("subtitles") or {}
    contrast_raw = raw.get("contrast") or {}

    for key in ("top", "bottom", "left", "right"):
        v = float(safe_area_raw.get(key, 0.0)) if key in safe_area_raw else None
        if v is not None and not (0 <= v <= 0.45):
            raise SpecError(f"safe_area.{key} must be a fraction in [0, 0.45]")

    cues: list[SubtitleCue] = []
    for i, c in enumerate(subtitles_raw.get("cues", []) or []):
        start = float(c.get("start_s", 0.0))
        end = float(c.get("end_s", start))
        if end <= start:
            raise SpecError(f"subtitle cue #{i + 1}: end_s must be greater than start_s")
        cues.append(
            SubtitleCue(start_s=start, end_s=end, text=str(c.get("text", "")))
        )

    return Spec(
        path=str(p),
        version=version,
        fps=raw.get("fps"),
        expected_duration_s=raw.get("expected_duration_s"),
        duration_tolerance_s=float(raw.get("duration_tolerance_s", 0.2)),
        audio=AudioSpec(required=bool(audio_raw.get("required", True))),
        loudness=LoudnessSpec(
            max_mean_volume_db=(
                float(loudness_raw["max_mean_volume_db"])
                if loudness_raw.get("max_mean_volume_db") is not None
                else None
            )
        ),
        black=BlackSpec(
            enabled=bool(black_raw.get("enabled", True)),
            min_duration_s=float(black_raw.get("min_duration_s", 0.1)),
        ),
        freeze=FreezeSpec(
            enabled=bool(freeze_raw.get("enabled", True)),
            min_duration_s=float(freeze_raw.get("min_duration_s", 1.0)),
        ),
        safe_area=SafeAreaSpec(
            enabled=bool(safe_area_raw.get("enabled", False)),
            top=float(safe_area_raw.get("top", 0.05)),
            bottom=float(safe_area_raw.get("bottom", 0.05)),
            left=float(safe_area_raw.get("left", 0.10)),
            right=float(safe_area_raw.get("right", 0.10)),
            luma_threshold=int(safe_area_raw.get("luma_threshold", 200)),
            max_bright_ratio=float(safe_area_raw.get("max_bright_ratio", 0.005)),
            min_duration_s=float(safe_area_raw.get("min_duration_s", 0.3)),
        ),
        subtitles=SubtitlesSpec(
            min_chars_per_second=float(
                subtitles_raw.get("min_chars_per_second", 4.0)),
            cues=cues,
        ),
        contrast=ContrastSpec(
            enabled=bool(contrast_raw.get("enabled", False)),
            min_luma_range=float(contrast_raw.get("min_luma_range", 32.0)),
            min_duration_s=float(contrast_raw.get("min_duration_s", 0.5)),
        ),
        shots=shots,
    )
