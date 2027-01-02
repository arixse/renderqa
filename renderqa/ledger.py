"""Project-local finding ledger.

Every `renderqa check` run is auto-persisted under `<project>/.renderqa/ledger/`
as a timestamped JSON entry, so a subsequent `renderqa diff` works with no
manual --out bookkeeping. Pure stdlib; entries are plain files, safe to commit
or delete.

Entry layout (renderqa/ledger@1):

    {
      "schema": "renderqa/ledger@1",
      "meta": {
        "timestamp": "2027-01-02T03:11:22Z",   # UTC, ISO 8601
        "renderqa_version": "0.2.0",
        "spec": "spec.json",
        "spec_version": 1,
        "video": "out.mp4"
      },
      "report": { ...same shape as the --out findings JSON... }
    }
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import __version__
from .findings import Finding

LEDGER_SCHEMA = "renderqa/ledger@1"
DEFAULT_LEDGER_DIR = ".renderqa/ledger"

_FILENAME_RE = re.compile(r"^(\d{8}T\d{6}Z)(?:-(\d+))?(-check\.json)$")


def save_entry(report: dict, ledger_dir: str | Path,
               spec_version: int = 1) -> Path:
    """Write one ledger entry; returns the path it was written to."""
    import datetime as _dt

    d = Path(ledger_dir)
    d.mkdir(parents=True, exist_ok=True)
    now = _dt.datetime.now(_dt.timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    # same-second runs: disambiguate with -2, -3, ...
    path = d / f"{stamp}-check.json"
    n = 2
    while path.exists():
        path = d / f"{stamp}-{n}-check.json"
        n += 1

    entry = {
        "schema": LEDGER_SCHEMA,
        "meta": {
            "timestamp": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "renderqa_version": __version__,
            "spec": report.get("spec"),
            "spec_version": spec_version,
            "video": report.get("video"),
        },
        "report": report,
    }
    path.write_text(json.dumps(entry, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    return path


def list_entries(ledger_dir: str | Path) -> list[Path]:
    """Ledger entries sorted oldest -> newest (timestamp, then same-second
    disambiguation suffix)."""
    d = Path(ledger_dir)
    if not d.is_dir():
        return []
    return sorted((p for p in d.iterdir() if p.is_file() and _FILENAME_RE.match(p.name)),
                  key=_entry_sort_key)


def _entry_sort_key(path: Path) -> tuple[str, int]:
    m = _FILENAME_RE.match(path.name)
    if not m:
        return (path.name, 0)
    return (m.group(1), int(m.group(2) or 0))


def load_entry(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def findings_from_entry(entry: dict) -> list[Finding]:
    """Findings of a ledger entry (or of a legacy --out report / bare list)."""
    data = entry
    if isinstance(data, dict) and "report" in data:
        data = data["report"]
    items = data["findings"] if isinstance(data, dict) else data
    return [Finding(**{k: v for k, v in item.items()
                       if k in Finding.__dataclass_fields__})
            for item in items]


def latest_two(ledger_dir: str | Path) -> tuple[Path, Path]:
    """(previous, latest) entry paths; raises ValueError if fewer than 2."""
    entries = list_entries(ledger_dir)
    if len(entries) < 2:
        raise ValueError(
            f"ledger {ledger_dir} has {len(entries)} entr"
            f"{'y' if len(entries) == 1 else 'ies'}; run `renderqa check` at "
            f"least twice (or pass two paths to `renderqa diff`) first"
        )
    return entries[-2], entries[-1]


def resolve_against(ledger_dir: str | Path, ref: str) -> Path:
    """Resolve --against: integer index (1 = previous run, 2 = two back, ...)
    or a ledger filename (unique prefix match is enough)."""
    entries = list_entries(ledger_dir)
    if not entries:
        raise ValueError(f"empty ledger: {ledger_dir}")

    if re.fullmatch(r"-?\d+", ref):
        back = int(ref)
        back = abs(back)  # accept "1" and "-1" as "one run back"
        if back < 1 or back > len(entries) - 1:
            raise ValueError(
                f"--against {ref}: only 1..{len(entries) - 1} run(s) back exist")
        return entries[-1 - back]

    matches = [p for p in entries if p.name.startswith(ref)]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise ValueError(f"--against {ref}: ambiguous prefix, "
                         f"{len(matches)} entries match")
    raise ValueError(f"--against {ref}: no ledger entry matches")


def iter_findings(entries: list[Path], shot: str | None = None,
                  type_: str | None = None):
    """Yield (entry_path, Finding) filtered by shot id and/or finding type."""
    for p in entries:
        entry = load_entry(p)
        for f in findings_from_entry(entry):
            if shot is not None and f.shot != shot:
                continue
            if type_ is not None and f.type != type_:
                continue
            yield p, f
