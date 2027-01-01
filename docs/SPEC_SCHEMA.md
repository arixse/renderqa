# renderqa spec schema (v1)

The spec is a **declaration of what "correct" looks like**. renderqa checks the
rendered file against it and emits findings where reality disagrees.

All fields are optional unless noted; omitting a field skips that check.

```json
{
  "version": 1,
  "fps": 30,
  "expected_duration_s": 10.0,
  "duration_tolerance_s": 0.2,
  "audio": { "required": true },
  "loudness": { "max_mean_volume_db": -16 },
  "black": { "enabled": true, "min_duration_s": 0.1 },
  "freeze": { "enabled": true, "min_duration_s": 1.0 },
  "shots": [
    { "id": "shot-01", "start_s": 0.0, "end_s": 3.0, "note": "opening title" }
  ]
}
```

## Top-level fields

| Field | Type | Default | Meaning |
|---|---|---|---|
| `version` | int | `1` | Schema version. Only `1` is accepted. |
| `fps` | float | — | Expected frame rate. **Not checked in v0.1** (declared only; planned for a future finding). |
| `expected_duration_s` | float | — | Expected duration of the video stream. |
| `duration_tolerance_s` | float | `0.2` | Allowed absolute deviation from `expected_duration_s`. Exceeding it → `duration_mismatch` (error). |
| `audio` | object | — | Audio expectations. |
| `loudness` | object | — | Loudness limits. |
| `black` | object | — | Black-frame detection tuning. |
| `freeze` | object | — | Frozen-frame detection tuning. |
| `safe_area` | object | — | Declared margins that must stay clean (opt-in, default off). |
| `subtitles` | object | — | Spec-declared subtitle cues + minimum reading speed (opt-in: runs only when `cues` is non-empty). |
| `contrast` | object | — | Per-frame luma-range floor (opt-in, default off). |
| `shots` | array | `[]` | Time ranges that name parts of the video; findings are tagged with the shot containing their start time. |

## `audio`

| Field | Type | Default | Meaning |
|---|---|---|---|
| `required` | bool | `true` | Missing audio stream → `audio_missing` (error if required, info otherwise). |

## `loudness`

| Field | Type | Default | Meaning |
|---|---|---|---|
| `max_mean_volume_db` | float | — | If overall mean volume (ffmpeg `volumedetect`) exceeds this → `loudness_exceeded` (warning). |

## `black`

| Field | Type | Default | Meaning |
|---|---|---|---|
| `enabled` | bool | `true` | Set `false` to skip black detection entirely. |
| `min_duration_s` | float | `0.1` | Black segments longer than this → `black_frames` (error). Uses ffmpeg `blackdetect`. |

## `freeze`

| Field | Type | Default | Meaning |
|---|---|---|---|
| `enabled` | bool | `true` | Set `false` to skip freeze detection. |
| `min_duration_s` | float | `1.0` | Frozen segments longer than this → `frozen_frames` (warning). Uses ffmpeg `freezedetect`. |

## `safe_area`

Opt-in heuristic: flags bright pixels (typical of text / UI elements) inside a
declared margin. Intended for motion-graphics / UI-style renders where the
margins are designed to be empty — a full-bleed video will trip it, so it is
**disabled by default**.

| Field | Type | Default | Meaning |
|---|---|---|---|
| `enabled` | bool | `false` | Set `true` to run the check. |
| `top` / `bottom` | float | `0.05` | Margin as a fraction of frame height. |
| `left` / `right` | float | `0.10` | Margin as a fraction of frame width. |
| `luma_threshold` | int | `200` | Pixels with luma above this count as "content". |
| `max_bright_ratio` | float | `0.005` | Max allowed fraction of content pixels inside a margin strip. Exceeding it for ≥ `min_duration_s` → `safe_area_violation` (warning). |
| `min_duration_s` | float | `0.3` | Minimum violation segment length. |

## `subtitles`

The check runs only when `cues` is non-empty (no `enabled` flag needed).

| Field | Type | Default | Meaning |
|---|---|---|---|
| `min_chars_per_second` | float | `4.0` | Minimum reading speed. |
| `cues[]` | array | `[]` | Declared subtitle cues: `start_s`, `end_s` (`end_s > start_s` enforced), `text`. |

Effective chars: CJK characters count 1; other visible characters count 1/2,
rounded up. `effective_chars / (end_s - start_s) < min_chars_per_second` →
`subtitle_reading_speed` (warning).

## `contrast`

Opt-in heuristic for "subject vs background" contrast: per-frame luma range
(YMAX − YMIN from ffmpeg `signalstats`). Note: black segments will also
produce this finding if the check is enabled.

| Field | Type | Default | Meaning |
|---|---|---|---|
| `enabled` | bool | `false` | Set `true` to run the check. |
| `min_luma_range` | float | `32` | Frames whose luma range is below this count as low-contrast. |
| `min_duration_s` | float | `0.5` | Low-contrast run longer than this → `low_contrast` (warning). |

## `shots[]`

| Field | Type | Default | Meaning |
|---|---|---|---|
| `id` | string | `shot-01`, … | Unique shot identifier used to tag findings. |
| `start_s` | float | previous shot's `end_s` (or `0` for the first) | Shot start time in seconds. |
| `end_s` | float | — (must be > `start_s`) | Shot end time in seconds. |
| `note` | string | `""` | Free-form description, for humans reading the report. |

Shots do not need to cover the whole timeline; time outside every shot yields
findings with `shot: null`. Overlapping shots are allowed; the first match wins.

## Finding types emitted by v0.1

| Type | Severity | Trigger |
|---|---|---|
| `video_missing` | error | File has no video stream. |
| `duration_mismatch` | error | `abs(duration - expected) > tolerance`. |
| `audio_missing` | error / info | No audio stream; severity depends on `audio.required`. |
| `av_duration_drift` | warning | Video and audio stream durations differ by more than 0.1s (MVP proxy for A/V desync). |
| `black_frames` | error | Black segment longer than `black.min_duration_s`. |
| `frozen_frames` | warning | Frozen segment longer than `freeze.min_duration_s`. |
| `loudness_exceeded` | warning | Mean volume above `loudness.max_mean_volume_db`. |
| `safe_area_violation` | warning | Bright content inside a declared `safe_area` margin for ≥ `min_duration_s`. |
| `safe_area_unknown` | warning | Safe-area check enabled but frame size could not be determined. |
| `subtitle_reading_speed` | warning | Declared subtitle cue reads slower than `subtitles.min_chars_per_second`. |
| `subtitle_invalid` | warning | Declared subtitle cue has non-positive duration (also caught at spec load time). |
| `low_contrast` | warning | Per-frame luma range below `contrast.min_luma_range` for ≥ `contrast.min_duration_s`. |
| `contrast_unknown` | warning | Contrast check enabled but no signalstats output was produced. |
| `duration_unknown` / `loudness_unknown` | warning | A check could not run on this file. |
| `vlm_unavailable` | warning | `--vlm` was requested but the VLM pass degraded (no key, endpoint error, unparseable answer). Never blocks the run. |
| `vlm_element_occlusion` / `vlm_text_cropped` / `vlm_low_contrast` / `vlm_composition_violation` / `vlm_other` | info / warning / error | Optional `--vlm` spot checks: design-intent defects reported by the vision model over sampled frames. Same schema and ledger as pure-signal findings; `evidence` carries `frame`, `confidence`, `model`. |

## Finding ID stability

`id` = first 8 hex chars of sha1 over `type | shot | start_s | end_s` with
timecodes rounded to 0.1s. The same problem at the same place keeps the same id
across renders, so `renderqa diff` reports it as "unchanged" instead of
churning "new + resolved" pairs.
