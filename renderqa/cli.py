"""renderqa command line interface."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .checks import run_all_checks
from .diff import diff_findings, load_findings
from .findings import SEVERITIES, Finding, _SEV_RANK, summarize
from .sampling import extract_frames
from .spec import SpecError, load_spec
from .vlm import resolve_config, run_vlm_checks


def cmd_check(args: argparse.Namespace) -> int:
    video = args.video
    if not Path(video).is_file():
        print(f"error: video not found: {video}", file=sys.stderr)
        return 2
    try:
        spec = load_spec(args.spec)
    except SpecError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    findings, facts = run_all_checks(video, spec)

    frames = None
    if args.frames_dir:
        frames = extract_frames(video, args.frames_dir, interval_s=args.frame_interval)
        print(f"extracted {len(frames)} frames -> {args.frames_dir}")

    vlm_note = None
    if args.vlm:
        try:
            cfg = resolve_config(args)
        except Exception as e:  # misconfigured BYOK -> degrade, never block
            cfg = None
            vlm_note = f"VLM spot check skipped: {e}"
            findings.append(Finding(
                type="vlm_unavailable", severity="warning", message=vlm_note))
        if cfg is not None:
            vlm_findings, vlm_note = run_vlm_checks(
                video, spec, interval_s=args.frame_interval,
                frames_dir=args.frames_dir, frames=frames, cfg=cfg,
            )
            findings += vlm_findings
            if vlm_note:
                print(f"warning: {vlm_note}", file=sys.stderr)

    report = {
        "video": video,
        "spec": spec.path,
        "facts": facts,
        "findings": [f.to_dict() for f in findings],
        "summary": summarize(findings),
    }

    if args.out:
        out_path = Path(args.out)
        out_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"findings written to {out_path}")

    _print_summary(report)

    fail_rank = _SEV_RANK[args.fail_on]
    failed = [f for f in findings if _SEV_RANK[f.severity] >= fail_rank]
    return 1 if failed else 0


def _print_summary(report: dict) -> None:
    summary = report["summary"]
    facts = report.get("facts") or {}
    print("=" * 60)
    print(f"renderqa report: {report['video']}")
    if facts:
        dur = facts.get("video_duration_s")
        fps = facts.get("fps")
        print(
            f"  {facts.get('width')}x{facts.get('height')} @ {fps and round(fps, 2)}fps, "
            f"duration {dur and round(dur, 2)}s, audio={'yes' if facts.get('has_audio') else 'no'}"
        )
    print(
        f"  findings: {summary['error']} error, {summary['warning']} warning, "
        f"{summary['info']} info"
    )
    print("=" * 60)
    if not report["findings"]:
        print("clean. no findings.")
        return
    for f in sorted(report["findings"],
                    key=lambda x: _SEV_RANK[x["severity"]], reverse=True):
        where = f"[{f['shot']}]" if f.get("shot") else ""
        span = ""
        if f.get("start_s") is not None:
            span = f" @ {f['start_s']:.2f}s"
            if f.get("end_s") is not None:
                span += f"-{f['end_s']:.2f}s"
        print(f"  {f['severity'].upper():7s} {f['type']}{where}{span}: {f['message']}")


def cmd_diff(args: argparse.Namespace) -> int:
    old = load_findings(args.old)
    new = load_findings(args.new)
    result = diff_findings(old, new)

    print("=" * 60)
    print(f"regression diff: {args.old} -> {args.new}")
    print(f"  new findings:       {len(result.new)}")
    print(f"  resolved findings:  {len(result.resolved)}")
    print(f"  unchanged findings: {len(result.unchanged)}")
    print("=" * 60)

    for label, items in (("NEW", result.new), ("RESOLVED", result.resolved)):
        if not items:
            continue
        print(f"{label}:")
        for f in items:
            shot = f"[{f.shot}]" if f.shot else ""
            print(f"  {f.severity.upper():7s} {f.type}{shot}: {f.message}")

    new_errors = [f for f in result.new if f.severity == "error"]
    if args.fail_on_new_error and new_errors:
        print(f"\n{len(new_errors)} new error-level finding(s) — fail")
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="renderqa",
        description="Engine-agnostic render acceptance & regression checker",
    )
    parser.add_argument("--version", action="version",
                        version=f"renderqa {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="accept a rendered video against a spec")
    p_check.add_argument("video", help="path to the rendered video")
    p_check.add_argument("--spec", default="spec.json", help="spec json (default: spec.json)")
    p_check.add_argument("--out", help="write findings json report to this path")
    p_check.add_argument("--frames-dir", help="extract uniform frames to this directory")
    p_check.add_argument("--frame-interval", type=float, default=1.0,
                         help="seconds between sampled frames (default: 1.0)")
    p_check.add_argument("--fail-on", choices=SEVERITIES, default="error",
                         help="minimum severity that fails the run (default: error)")
    p_check.add_argument("--vlm", action="store_true",
                         help="run optional VLM spot checks over sampled frames "
                              "(BYOK: requires RENDERQA_VLM_API_KEY; off by default, "
                              "failures degrade to a warning finding)")
    p_check.add_argument("--vlm-base-url", default=None,
                         help="OpenAI-compatible base URL (default: "
                              "$RENDERQA_VLM_BASE_URL or https://api.openai.com/v1)")
    p_check.add_argument("--vlm-model", default=None,
                         help="vision model name (default: $RENDERQA_VLM_MODEL "
                              "or gpt-4o-mini)")
    p_check.set_defaults(func=cmd_check)

    p_diff = sub.add_parser("diff", help="compare two findings ledgers")
    p_diff.add_argument("old", help="findings json from the previous version")
    p_diff.add_argument("new", help="findings json from the current version")
    p_diff.add_argument("--fail-on-new-error", action="store_true", default=True,
                        help="exit 1 when new error-level findings appear (default: on)")
    p_diff.set_defaults(func=cmd_diff)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
