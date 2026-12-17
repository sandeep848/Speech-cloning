"""Offline research commands. Use 'python scripts/research.py COMMAND --help' for options."""

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from dotenv import load_dotenv
from research.protocol import MODELS, STAGES, cases


def main():
    load_dotenv(ROOT / "backend" / ".env", override=False)
    data = Path(
        os.environ.get("VOICE_STUDIO_DATA", ROOT / "backend" / "data")
    ).expanduser()
    studies = Path(os.environ.get("RESEARCH_DIR", data / "research")).expanduser()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=studies,
        help="Directory containing run folders and listening data",
    )
    subs = parser.add_subparsers(dest="command", required=True)
    subs.add_parser(
        "plan", help="Count the original three stages without audio or models"
    )
    audit = subs.add_parser(
        "audit", help="Check historical artifact coverage without changing originals"
    )
    audit.add_argument("source", type=Path)
    prepare = subs.add_parser(
        "prepare", help="Freeze authorized inputs in a NEW run folder"
    )
    prepare.add_argument("source", type=Path)
    prepare.add_argument(
        "--stages", nargs="+", choices=STAGES, type=int, default=[1, 2, 3]
    )
    prepare.add_argument(
        "--cached-pitch",
        action="store_true",
        help="Use original precomputed pitch inputs",
    )
    prepare.add_argument(
        "--nested", action="store_true", help="Verify exact nested reference prefixes"
    )
    prepare.add_argument(
        "--consent",
        action="store_true",
        required=True,
        help="Confirm permission to process these voices",
    )
    generate = subs.add_parser("run", help="Run or resume one engine")
    generate.add_argument("--model", choices=MODELS, required=True)
    generate.add_argument(
        "--revision",
        required=True,
        help="Record the actual checkpoint version or checksum",
    )
    generate.add_argument("--generation", choices=("paper", "studio"), default="paper")
    evaluate = subs.add_parser("evaluate")
    evaluate.add_argument("--checkpoint", type=Path)
    report = subs.add_parser("report")
    report.add_argument(
        "--strict", action="store_true", help="Fail on incomplete coverage"
    )
    for p in (evaluate, report):
        p.add_argument(
            "--metrics", choices=("acoustic", "studio", "paper"), default="acoustic"
        )
    for p in (generate, evaluate):
        p.add_argument("--limit", type=int)
    invite = subs.add_parser(
        "invite", help="Create private listener codes. Do not pipe into public logs."
    )
    invite.add_argument("--listeners", type=int, required=True)
    invite.add_argument("--items", type=int, required=True)
    invite.add_argument("--stage", type=int, choices=STAGES, default=1)
    invite.add_argument("--days", type=int, default=7)
    invite.add_argument(
        "--consent",
        action="store_true",
        required=True,
        help="Confirm permission to share study audio",
    )
    for p in (prepare, generate, evaluate, report, invite):
        p.add_argument("name", help="Run identifier, for example study-01")
    subs.add_parser(
        "ratings",
        help="Export pseudonymous scores and all overlapping rater pairs to stdout",
    )
    revoke = subs.add_parser("revoke", help="Disable an invitation by participant ID")
    revoke.add_argument("participant")
    purge = subs.add_parser("purge", help="Remove expired listener data offline")
    purge.add_argument("--service-stopped", action="store_true", required=True)
    args = parser.parse_args()
    action = args.command
    root = args.root.expanduser().resolve()
    listeners = root / "listening"
    if hasattr(args, "name"):
        import re

        if (
            not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", args.name)
            or args.name.lower() == "listening"
        ):
            parser.error(
                "Choose a short alphanumeric name with optional underscores and hyphens"
            )
        run = root / args.name
        if run.is_symlink() or (
            action != "prepare" and not (run / "plan.json").is_file()
        ):
            parser.error("Invalid run directory or missing plan")
    if action == "plan":
        return {
            "stages": dict(Counter(c.stage for c in cases())),
            "planned": sum(1 for _ in cases()),
        }
    if action == "audit":
        from research.prepare import audit_legacy

        return audit_legacy(args.source)
    if action == "prepare":
        from research.prepare import prepare

        return {
            "prepared": prepare(
                args.source,
                run,
                args.stages,
                consented=args.consent,
                nested=args.nested,
                cache=args.cached_pitch,
            )
        }
    if action == "run":
        from research.generate import generate

        return generate(
            run, args.model, args.revision, profile=args.generation, limit=args.limit
        )
    if action == "evaluate":
        from research.evaluate import evaluate

        return evaluate(run, args.metrics, args.checkpoint, args.limit)
    if action == "report":
        from research.report import report

        return report(run, args.metrics, args.strict)
    from research import listening

    if action == "invite":
        return listening.invite(
            run,
            listeners,
            args.listeners,
            args.items,
            args.days,
            consented=args.consent,
            stage=args.stage,
        )
    if not (listeners / "listening.sqlite3").is_file():
        parser.error("No listening study found")
    if action == "ratings":
        return listening.results(listeners)
    listening.expire(
        listeners, getattr(args, "participant", None), delete=action == "purge"
    )
    return {"operation": action, "completed": True}


if __name__ == "__main__":
    try:
        print(json.dumps(main(), indent=2, ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        raise SystemExit(str(exc)) from exc
