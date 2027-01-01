"""Finding model: one reportable issue about the rendered video."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass

SEVERITIES = ("info", "warning", "error")
_SEV_RANK = {s: i for i, s in enumerate(SEVERITIES)}


@dataclass
class Finding:
    type: str
    severity: str
    message: str
    shot: str | None = None
    start_s: float | None = None
    end_s: float | None = None
    evidence: dict | None = None
    id: str = ""

    def __post_init__(self) -> None:
        if self.severity not in _SEV_RANK:
            raise ValueError(f"unknown severity: {self.severity}")
        if not self.id:
            self.id = stable_id(self.type, self.shot, self.start_s, self.end_s)

    def to_dict(self) -> dict:
        d = asdict(self)
        # keep key order stable for diffing
        return {
            "id": d["id"],
            "type": d["type"],
            "severity": d["severity"],
            "shot": d["shot"],
            "start_s": d["start_s"],
            "end_s": d["end_s"],
            "message": d["message"],
            "evidence": d["evidence"],
        }


def stable_id(
    type_: str, shot: str | None, start_s: float | None, end_s: float | None
) -> str:
    """Stable across versions: same problem at (nearly) the same place keeps its id.

    Timecodes are bucketed to 0.1s so tiny render-to-render shifts don't churn the ledger.
    """
    start_bucket = round(start_s, 1) if start_s is not None else None
    end_bucket = round(end_s, 1) if end_s is not None else None
    key = json.dumps([type_, shot, start_bucket, end_bucket], separators=(",", ":"))
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]


def max_severity(findings: list[Finding]) -> str | None:
    if not findings:
        return None
    return max(findings, key=lambda f: _SEV_RANK[f.severity]).severity


def summarize(findings: list[Finding]) -> dict[str, int]:
    out = {s: 0 for s in SEVERITIES}
    for f in findings:
        out[f.severity] += 1
    return out
