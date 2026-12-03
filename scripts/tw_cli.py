"""Deterministic CLI for `teamwork-engine` Sentinel & operator commands.

Subcommands:
  init          Initialize a new run directory under ~/.teamwork-runs/<repo>/<task-id>
  freeze        Validate & freeze REQUEST.md with SHA-256 lock + create task worktree
  amend         Explicit user-approved REQUEST.md amendment with version backup & new SHA-256
  verify-hash   Verify REQUEST.md SHA-256 matches state.json
  approve-plan  Mark PLAN.md / plan.json approved by user
  status        Show structured summary of run state
  merge-guide   Print manual diff/merge/cleanup commands
  cleanup       Explicitly remove task worktree (and optionally delete task branch)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import tw_core  # noqa: E402


def _print_json(data: Any) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(data, ensure_ascii=False, indent=2))


def cmd_init(args: argparse.Namespace) -> int:
    res = tw_core.init_run(
        Path(args.repo).resolve(),
        args.task_name,
        runs_dir=args.runs_dir,
        task_id=args.task_id,
    )
    _print_json(res)
    return 0


def cmd_freeze(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir).resolve()
    req_md = Path(args.request_file).resolve().read_text(encoding="utf-8")
    role_models: Dict[str, str] | None = None
    if args.role_models_json:
        role_models = json.loads(args.role_models_json)
    res = tw_core.freeze_request(
        run_dir,
        req_md,
        integrity_mode=args.integrity_mode,
        verification_commands=args.verify_cmd or [],
        forbidden_paths=args.forbidden or [],
        bootstrap_cmd=args.bootstrap_cmd,
        copy_env_files=args.copy_env or [],
        max_fix_rounds=args.max_fix_rounds,
        role_models=role_models,
    )
    _print_json(res)
    return 0


def cmd_amend(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir).resolve()
    new_md = Path(args.request_file).resolve().read_text(encoding="utf-8")
    res = tw_core.amend_request(
        run_dir,
        new_md,
        reason=args.reason,
        integrity_mode=args.integrity_mode,
        verification_commands=args.verify_cmd,
        forbidden_paths=args.forbidden,
        affected_milestones=args.affected or [],
    )
    _print_json(res)
    return 0


def cmd_verify_hash(args: argparse.Namespace) -> int:
    res = tw_core.verify_request_hash(Path(args.run_dir).resolve())
    _print_json(res)
    return 0


def cmd_approve_plan(args: argparse.Namespace) -> int:
    res = tw_core.approve_plan(Path(args.run_dir).resolve())
    _print_json(res)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir).resolve()
    state = tw_core.load_state(run_dir)
    hash_ok = False
    hash_error = None
    if state.get("request_sha256"):
        try:
            tw_core.verify_request_hash(run_dir)
            hash_ok = True
        except Exception as exc:  # noqa: BLE001
            hash_error = str(exc)
    summary = {
        "task_id": state["task_id"],
        "task_name": state["task_name"],
        "status": state["status"],
        "repo_root": state["repo_root"],
        "base_branch": state["base_branch"],
        "task_branch": state["task_branch"],
        "worktree_path": state["worktree_path"],
        "request_version": state["request_version"],
        "request_hash_ok": hash_ok,
        "request_hash_error": hash_error,
        "integrity_mode": state["integrity_mode"],
        "plan_approved": state["plan_approved"],
        "milestones": state.get("milestones", {}),
        "final_audit": state.get("final_audit"),
    }
    _print_json(summary)
    return 0


def cmd_merge_guide(args: argparse.Namespace) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(tw_core.build_merge_guide(Path(args.run_dir).resolve()))
    return 0


def cmd_cleanup(args: argparse.Namespace) -> int:
    res = tw_core.cleanup_worktree(
        Path(args.run_dir).resolve(),
        delete_branch=args.delete_branch,
        force=args.force,
    )
    _print_json(res)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tw_cli", description="teamwork-engine deterministic CLI")
    sub = p.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialize a new teamwork run")
    p_init.add_argument("--repo", required=True, help="Target git repo directory")
    p_init.add_argument("--task-name", required=True, help="Short descriptive task name")
    p_init.add_argument("--task-id", default=None, help="Optional explicit task id")
    p_init.add_argument("--runs-dir", default=None, help="Override ~/.teamwork-runs root")
    p_init.set_defaults(func=cmd_init)

    p_freeze = sub.add_parser("freeze", help="Freeze REQUEST.md and initialize worktree")
    p_freeze.add_argument("--run-dir", required=True)
    p_freeze.add_argument("--request-file", required=True, help="Path to drafted REQUEST.md")
    p_freeze.add_argument("--integrity-mode", default="development", choices=tw_core.VALID_INTEGRITY_MODES)
    p_freeze.add_argument("--verify-cmd", action="append", required=True, help="Deterministic verification command (repeatable)")
    p_freeze.add_argument("--forbidden", action="append", default=[], help="Forbidden path/glob (repeatable)")
    p_freeze.add_argument("--bootstrap-cmd", default="", help="Optional worktree dependency bootstrap command")
    p_freeze.add_argument("--copy-env", action="append", default=[], help="Optional .env file relative path to copy into worktree")
    p_freeze.add_argument("--max-fix-rounds", type=int, default=3)
    p_freeze.add_argument("--role-models-json", default=None, help="Optional JSON dict overriding role models")
    p_freeze.set_defaults(func=cmd_freeze)

    p_amend = sub.add_parser("amend", help="User-approved amendment to frozen REQUEST.md")
    p_amend.add_argument("--run-dir", required=True)
    p_amend.add_argument("--request-file", required=True)
    p_amend.add_argument("--reason", required=True)
    p_amend.add_argument("--integrity-mode", default=None, choices=tw_core.VALID_INTEGRITY_MODES)
    p_amend.add_argument("--verify-cmd", action="append", default=None)
    p_amend.add_argument("--forbidden", action="append", default=None)
    p_amend.add_argument("--affected", action="append", default=[])
    p_amend.set_defaults(func=cmd_amend)

    p_vh = sub.add_parser("verify-hash", help="Verify REQUEST.md SHA-256 lock")
    p_vh.add_argument("--run-dir", required=True)
    p_vh.set_defaults(func=cmd_verify_hash)

    p_ap = sub.add_parser("approve-plan", help="Mark PLAN.md approved by user")
    p_ap.add_argument("--run-dir", required=True)
    p_ap.set_defaults(func=cmd_approve_plan)

    p_st = sub.add_parser("status", help="Show run status")
    p_st.add_argument("--run-dir", required=True)
    p_st.set_defaults(func=cmd_status)

    p_mg = sub.add_parser("merge-guide", help="Print manual review/merge/cleanup instructions")
    p_mg.add_argument("--run-dir", required=True)
    p_mg.set_defaults(func=cmd_merge_guide)

    p_cl = sub.add_parser("cleanup", help="Remove isolated git worktree")
    p_cl.add_argument("--run-dir", required=True)
    p_cl.add_argument("--delete-branch", action="store_true")
    p_cl.add_argument("--force", action="store_true")
    p_cl.set_defaults(func=cmd_cleanup)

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
