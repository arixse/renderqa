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
| `duration_unknown` / `loudness_unknown` | warning | A check could not run on this file. |
| `vlm_unavailable` | warning | `--vlm` was requested but the VLM pass degraded (no key, endpoint error, unparseable answer). Never blocks the run. |
| `vlm_element_occlusion` / `vlm_text_cropped` / `vlm_low_contrast` / `vlm_composition_violation` / `vlm_other` | info / warning / error | Optional `--vlm` spot checks: design-intent defects reported by the vision model over sampled frames. Same schema and ledger as pure-signal findings; `evidence` carries `frame`, `confidence`, `model`. |

## Finding ID stability

`id` = first 8 hex chars of sha1 over `type | shot | start_s | end_s` with
timecodes rounded to 0.1s. The same problem at the same place keeps the same id
across renders, so `renderqa diff` reports it as "unchanged" instead of
churning "new + resolved" pairs.
