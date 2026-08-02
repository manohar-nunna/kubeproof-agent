from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

from .evaluator import assess_crd_change
from .io import InputError, collect_live, load_object, load_resources
from .model import Report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kubeproof",
        description="Prove whether a Kubernetes CRD change is safe.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    assess = subparsers.add_parser(
        "assess",
        help="compare an installed/current CRD with a proposed CRD",
    )
    assess.add_argument("--proposed", required=True, help="proposed CRD JSON or YAML")
    source = assess.add_mutually_exclusive_group(required=True)
    source.add_argument("--current", help="current CRD JSON or YAML")
    source.add_argument(
        "--live",
        metavar="CRD_NAME",
        help="read the current CRD and all of its resources using kubectl",
    )
    assess.add_argument(
        "--resources",
        help="resource JSON/YAML, Kubernetes List, or JSON array (offline mode)",
    )
    assess.add_argument("--context", help="kubectl context for --live")
    assess.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="report format (default: text)",
    )
    assess.add_argument(
        "--fail-on",
        choices=("block", "review", "never"),
        default="block",
        help="when to return a non-zero exit status (default: block)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        proposed = load_object(args.proposed)
        if args.live:
            current, resources = collect_live(args.live, context=args.context)
        else:
            current = load_object(args.current)
            resources = load_resources(args.resources) if args.resources else []
        report = assess_crd_change(current, proposed, resources)
    except InputError as exc:
        print(f"kubeproof: {exc}", file=sys.stderr)
        return 3

    if args.format == "json":
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
    else:
        print(_render_text(report))

    if args.fail_on == "never":
        return 0
    if report.verdict == "BLOCK":
        return 2
    if args.fail_on == "review" and report.verdict == "REVIEW":
        return 1
    return 0


def _render_text(report: Report) -> str:
    lines = [
        f"KubeProof: {report.verdict} (risk {report.risk_score}/100)",
        report.summary,
        f"CRD: {report.crd or '<unknown>'}",
        f"Proposal: {report.proposed_generation}",
    ]
    if not report.findings:
        lines.append("No compatibility findings.")
        return "\n".join(lines)

    lines.append("")
    for finding in report.findings:
        location = f" at {finding.path}" if finding.path else ""
        resources = (
            f" [{', '.join(finding.resources)}]" if finding.resources else ""
        )
        lines.append(
            f"- {finding.severity.upper()} {finding.code}{location}: "
            f"{finding.message}{resources}"
        )
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
