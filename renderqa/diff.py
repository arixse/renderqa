"""Regression ledger diff: what got fixed, what got broken between two check runs."""

from __future__ import annotations

import json
from dataclasses import dataclass

from .findings import Finding


@dataclass
class DiffResult:
    new: list[Finding]
    resolved: list[Finding]
    unchanged: list[Finding]


def load_findings(path: str) -> list[Finding]:
    """Load findings from a --out report, a bare list, or a ledger entry."""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, dict) and "report" in data:  # ledger entry
        data = data["report"]
    items = data["findings"] if isinstance(data, dict) else data
    return [Finding(**{k: v for k, v in item.items() if k in Finding.__dataclass_fields__})
            for item in items]


def diff_findings(old: list[Finding], new: list[Finding]) -> DiffResult:
    old_by_id = {f.id: f for f in old}
    new_by_id = {f.id: f for f in new}
    new_ids = set(new_by_id) - set(old_by_id)
    resolved_ids = set(old_by_id) - set(new_by_id)
    unchanged_ids = set(old_by_id) & set(new_by_id)
    return DiffResult(
        new=[new_by_id[i] for i in sorted(new_ids)],
        resolved=[old_by_id[i] for i in sorted(resolved_ids)],
        unchanged=[new_by_id[i] for i in sorted(unchanged_ids)],
    )
