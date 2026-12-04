"""Standalone cross-agent CLI runner for `teamwork-engine`.

Runs the exact same hard orchestration engine (`tw_engine.py`) outside Antigravity,
using any installed local coding agent CLI backend:
  - `claude` (Claude Code CLI: `claude -p --output-format json --json-schema ...`)
  - `codex`  (OpenAI Codex CLI: `codex exec --ephemeral --output-schema ... -o ... -`)
  - `agy`    (Antigravity headless CLI, when installed on PATH)
  - `auto`   (Auto-detects active host / available CLI)

Supports mixed per-role backends via `state.json`'s `role_backends` map
(e.g., Codex implements while Claude reviews & audits).

Usage:
  python tw_runner.py backends
  python tw_runner.py plan --run-dir <RUN_DIR> [--backend auto|claude|codex|agy]
  python tw_runner.py milestone --run-dir <RUN_DIR> --milestone M1 [--backend auto|claude|codex|agy] [--resume] [--user-guidance "..."]
  python tw_runner.py final-audit --run-dir <RUN_DIR> [--backend auto|claude|codex|agy]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any, List

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import tw_backends  # noqa: E402
import tw_core  # noqa: E402
import tw_engine  # noqa: E402


def _print_json(data: Any) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _make_runtime(run_dir: Path, backend_arg: str, timeout: int) -> tw_backends.CompositeBackendAdapter:
    state = tw_core.load_state(run_dir)
    eff_backend = backend_arg if backend_arg and backend_arg != "auto" else state.get("default_backend", "auto")
    role_backends = state.get("role_backends") or {}
    return tw_backends.CompositeBackendAdapter(
        default_backend=eff_backend,
        role_backends=role_backends,
        timeout=timeout,
    )


def cmd_backends(_args: argparse.Namespace) -> int:
    avail = tw_backends.detect_available_backends()
    default_resolved = None
    try:
        default_resolved = tw_backends.resolve_default_backend("auto")
    except tw_core.EngineError:
        default_resolved = None
    _print_json({"available": avail, "auto_selected": default_resolved})
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir).expanduser().resolve()
    runtime = _make_runtime(run_dir, args.backend, args.timeout)
    res = asyncio.run(
        tw_engine.run_plan(
            runtime=runtime,
            run_dir=run_dir,
            skill_dir=SKILL_DIR,
            user_notes=args.user_notes or "",
        )
    )
    _print_json(res)
    return 0 if res.get("status") == "PLAN_READY_FOR_APPROVAL" else 3


def cmd_milestone(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir).expanduser().resolve()
    runtime = _make_runtime(run_dir, args.backend, args.timeout)
    res = asyncio.run(
        tw_engine.run_milestone(
            runtime=runtime,
            run_dir=run_dir,
            milestone_id=args.milestone,
            skill_dir=SKILL_DIR,
            resume=bool(args.resume),
            user_guidance=args.user_guidance or "",
        )
    )
    _print_json(res)
    return 0 if res.get("status") == "MILESTONE_PASSED" else 3


def cmd_final_audit(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir).expanduser().resolve()
    runtime = _make_runtime(run_dir, args.backend, args.timeout)
    res = asyncio.run(
        tw_engine.run_final_audit(
            runtime=runtime,
            run_dir=run_dir,
            skill_dir=SKILL_DIR,
        )
    )
    _print_json(res)
    return 0 if res.get("verdict") == "PASS" else 3


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tw_runner", description="Cross-agent hard orchestrator for teamwork-engine")
    sub = p.add_subparsers(dest="command", required=True)

    p_bk = sub.add_parser("backends", help="Detect available local agent CLI backends")
    p_bk.set_defaults(func=cmd_backends)

    p_plan = sub.add_parser("plan", help="Run Phase 1.5 isolated Explorer + Planner")
    p_plan.add_argument("--run-dir", required=True)
    p_plan.add_argument("--backend", default="auto", choices=("auto", "claude", "codex", "agy"))
    p_plan.add_argument("--user-notes", default="")
    p_plan.add_argument("--timeout", type=int, default=900)
    p_plan.set_defaults(func=cmd_plan)

    p_ms = sub.add_parser("milestone", help="Run a single milestone with Fresh Successor + adversarial gates")
    p_ms.add_argument("--run-dir", required=True)
    p_ms.add_argument("--milestone", required=True, help="Milestone ID (e.g. M1)")
    p_ms.add_argument("--backend", default="auto", choices=("auto", "claude", "codex", "agy"))
    p_ms.add_argument("--resume", action="store_true")
    p_ms.add_argument("--user-guidance", default="")
    p_ms.add_argument("--timeout", type=int, default=900)
    p_ms.set_defaults(func=cmd_milestone)

    p_fa = sub.add_parser("final-audit", help="Run final independent Success Auditor")
    p_fa.add_argument("--run-dir", required=True)
    p_fa.add_argument("--backend", default="auto", choices=("auto", "claude", "codex", "agy"))
    p_fa.add_argument("--timeout", type=int, default=900)
    p_fa.set_defaults(func=cmd_final_audit)

    return p


def main(argv: List[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except tw_core.EngineError as exc:
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8")
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
