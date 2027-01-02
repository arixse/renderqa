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
from . import ledger as ledger_mod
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

    if not args.no_ledger:
        entry_path = ledger_mod.save_entry(
            report, args.ledger_dir, spec_version=spec.version)
        print(f"ledger entry -> {entry_path}")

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
    if args.old is not None and args.new is not None:
        old_path, new_path = Path(args.old), Path(args.new)
        labels = (str(old_path), str(new_path))
        old = load_findings(args.old)
        new = load_findings(args.new)
    else:
        try:
            latest = ledger_mod.list_entries(args.ledger_dir)[-1]
            if args.against is not None:
                prev = ledger_mod.resolve_against(args.ledger_dir, args.against)
            else:
                prev, _ = ledger_mod.latest_two(args.ledger_dir)
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        old_path, new_path = prev, latest
        labels = (old_path.name, new_path.name)
        old = ledger_mod.findings_from_entry(ledger_mod.load_entry(old_path))
        new = ledger_mod.findings_from_entry(ledger_mod.load_entry(new_path))

    result = diff_findings(old, new)

    print("=" * 60)
    print(f"regression diff: {labels[0]} -> {labels[1]}")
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


def cmd_history(args: argparse.Namespace) -> int:
    entries = ledger_mod.list_entries(args.ledger_dir)
    if not entries:
        print(f"no ledger entries in {args.ledger_dir}")
        return 0

    if args.video:
        filtered = []
        for p in entries:
            meta = ledger_mod.load_entry(p).get("meta", {})
            if meta.get("video") == args.video:
                filtered.append(p)
        entries = filtered

    if args.limit:
        entries = entries[-args.limit:]

    print(f"ledger: {args.ledger_dir} ({len(entries)} entr"
          f"{'y' if len(entries) == 1 else 'ies'})")
    has_filters = args.shot is not None or args.type is not None
    for p in entries:
        entry = ledger_mod.load_entry(p)
        meta = entry.get("meta", {})
        report = entry.get("report", {})
        summary = report.get("summary", {})
        print(f"  {meta.get('timestamp', p.name)}  {p.name}  "
              f"video={meta.get('video')}  "
              f"spec={meta.get('spec')} (v{meta.get('spec_version')})  "
              f"e/w/i={summary.get('error')}/{summary.get('warning')}/{summary.get('info')}")
        if not has_filters:
            continue
        for _, f in ledger_mod.iter_findings(
                [p], shot=args.shot, type_=args.type):
            where = f"[{f.shot}]" if f.shot else ""
            print(f"      {f.severity.upper():7s} {f.type}{where}: {f.message}")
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
    p_check.add_argument("--no-ledger", action="store_true",
                         help="skip the automatic .renderqa/ledger entry")
    p_check.add_argument("--ledger-dir", default=ledger_mod.DEFAULT_LEDGER_DIR,
                         help="ledger directory (default: .renderqa/ledger)")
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
    p_diff.add_argument("old", nargs="?", default=None,
                        help="findings json from the previous version "
                             "(omit to diff the two latest ledger entries)")
    p_diff.add_argument("new", nargs="?", default=None,
                        help="findings json from the current version "
                             "(omit to diff the two latest ledger entries)")
    p_diff.add_argument("--against", default=None,
                        help="ledger mode only: which entry to diff against the "
                             "latest — an integer (1 = previous run, 2 = two runs "
                             "back, ...) or a ledger filename/prefix")
    p_diff.add_argument("--ledger-dir", default=ledger_mod.DEFAULT_LEDGER_DIR,
                        help="ledger directory (default: .renderqa/ledger)")
    p_diff.add_argument("--fail-on-new-error", action="store_true", default=True,
                        help="exit 1 when new error-level findings appear (default: on)")
    p_diff.set_defaults(func=cmd_diff)

    p_hist = sub.add_parser("history", help="list ledger entries, "
                                            "optionally filtered by shot/type")
    p_hist.add_argument("--ledger-dir", default=ledger_mod.DEFAULT_LEDGER_DIR,
                        help="ledger directory (default: .renderqa/ledger)")
    p_hist.add_argument("--shot", default=None,
                        help="only show findings in this shot id")
    p_hist.add_argument("--type", dest="type", default=None,
                        help="only show findings of this type")
    p_hist.add_argument("--video", default=None,
                        help="only show entries for this video path (exact match)")
    p_hist.add_argument("--limit", type=int, default=None,
                        help="show only the last N entries")
    p_hist.set_defaults(func=cmd_history)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
