"""Unified async orchestration engine for `teamwork-engine`.

Single source of truth shared by:
  - Antigravity native `run_workflow` scripts (`plan_workflow.py`, `milestone_workflow.py`, `final_audit_workflow.py`)
  - Cross-agent standalone CLI runner (`tw_runner.py` -> Claude Code / Codex / Agy / mixed `role_backends`)

All hard state guarantees, SHA-256 checks, scope guards, read-only assertions,
deterministic command evidence, adversarial tri-gates, fix loops, and circuit
breakers execute identically regardless of which agent backend runs the LLM roles.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import tw_core as tw  # noqa: E402
from tw_backends import AntigravityWorkflowAdapter, RuntimeAdapter  # noqa: E402

# ---------------------------------------------------------------------------
# Strict JSON Schemas (compatible with Antigravity, Claude Code, and Codex)
# ---------------------------------------------------------------------------

PLAN_EXPLORE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "repo_overview": {"type": "string", "description": "Concise summary of project layout, language, build/test setup."},
        "relevant_files": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "purpose": {"type": "string"},
                },
                "required": ["path", "purpose"],
                "additionalProperties": False,
            },
        },
        "existing_test_conventions": {"type": "string"},
        "risks_and_constraints": {"type": "array", "items": {"type": "string"}},
        "requirement_ambiguity": {"type": "boolean"},
        "ambiguity_detail": {"type": "string"},
    },
    "required": [
        "repo_overview",
        "relevant_files",
        "existing_test_conventions",
        "risks_and_constraints",
        "requirement_ambiguity",
        "ambiguity_detail",
    ],
    "additionalProperties": False,
}

PLAN_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "milestones": {
            "type": "array",
            "minItems": 1,
            "maxItems": 5,
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "description": "e.g. M1, M2, M3"},
                    "title": {"type": "string"},
                    "goal": {"type": "string"},
                    "depends_on": {"type": "array", "items": {"type": "string"}},
                    "target_areas": {"type": "array", "items": {"type": "string"}},
                    "acceptance_criteria": {"type": "array", "items": {"type": "string"}},
                    "verification_commands": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                },
                "required": [
                    "id",
                    "title",
                    "goal",
                    "depends_on",
                    "target_areas",
                    "acceptance_criteria",
                    "verification_commands",
                ],
                "additionalProperties": False,
            },
        },
        "risks": {"type": "array", "items": {"type": "string"}},
        "requirement_ambiguity": {"type": "boolean"},
        "ambiguity_detail": {"type": "string"},
    },
    "required": ["title", "summary", "milestones", "risks", "requirement_ambiguity", "ambiguity_detail"],
    "additionalProperties": False,
}

MS_EXPLORE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "files_inspected": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "notes": {"type": "string"},
                },
                "required": ["path", "notes"],
                "additionalProperties": False,
            },
        },
        "interfaces_and_contracts": {"type": "array", "items": {"type": "string"}},
        "test_notes": {"type": "string"},
        "requirement_ambiguity": {"type": "boolean"},
        "ambiguity_detail": {"type": "string"},
    },
    "required": [
        "summary",
        "files_inspected",
        "interfaces_and_contracts",
        "test_notes",
        "requirement_ambiguity",
        "ambiguity_detail",
    ],
    "additionalProperties": False,
}

TRACKS_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "strategy": {"type": "string"},
        "tracks": {
            "type": "array",
            "minItems": 1,
            "maxItems": 6,
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "description": "e.g. T1, T2"},
                    "title": {"type": "string"},
                    "goal": {"type": "string"},
                    "owned_files": {
                        "type": "array",
                        "minItems": 1,
                        "items": {"type": "string"},
                    },
                    "instructions": {"type": "string"},
                    "test_expectations": {"type": "string"},
                },
                "required": ["id", "title", "goal", "owned_files", "instructions", "test_expectations"],
                "additionalProperties": False,
            },
        },
        "requirement_ambiguity": {"type": "boolean"},
        "ambiguity_detail": {"type": "string"},
    },
    "required": ["strategy", "tracks", "requirement_ambiguity", "ambiguity_detail"],
    "additionalProperties": False,
}

EXPANSION_DECISION_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "approved": {"type": "boolean"},
        "approved_files": {"type": "array", "items": {"type": "string"}},
        "reason": {"type": "string"},
    },
    "required": ["approved", "approved_files", "reason"],
    "additionalProperties": False,
}

WORKER_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["completed", "needs_scope_expansion", "blocked"]},
        "summary": {"type": "string"},
        "files_changed": {"type": "array", "items": {"type": "string"}},
        "local_checks_run": {"type": "array", "items": {"type": "string"}},
        "scope_expansion_request": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["path", "reason"],
                "additionalProperties": False,
            },
        },
        "requirement_ambiguity": {"type": "boolean"},
        "ambiguity_detail": {"type": "string"},
    },
    "required": [
        "status",
        "summary",
        "files_changed",
        "local_checks_run",
        "scope_expansion_request",
        "requirement_ambiguity",
        "ambiguity_detail",
    ],
    "additionalProperties": False,
}

FINDING_ITEM_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "severity": {"type": "string", "enum": ["blocker", "major", "minor", "nit"]},
        "title": {"type": "string"},
        "files": {"type": "array", "items": {"type": "string"}},
        "detail": {"type": "string"},
        "repro_command": {"type": "string"},
        "probe_file": {"type": "string"},
        "regression_test_needed": {"type": "boolean"},
        "integrity_violation": {"type": "boolean"},
    },
    "required": [
        "severity",
        "title",
        "files",
        "detail",
        "repro_command",
        "probe_file",
        "regression_test_needed",
        "integrity_violation",
    ],
    "additionalProperties": False,
}

REVIEW_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["PASS", "FAIL"]},
        "summary": {"type": "string"},
        "findings": {"type": "array", "items": FINDING_ITEM_SCHEMA},
        "probes_executed": {"type": "array", "items": {"type": "string"}},
        "requirement_ambiguity": {"type": "boolean"},
        "ambiguity_detail": {"type": "string"},
    },
    "required": ["verdict", "summary", "findings", "probes_executed", "requirement_ambiguity", "ambiguity_detail"],
    "additionalProperties": False,
}

AUDITOR_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["PASS", "FAIL"]},
        "integrity_violation": {"type": "boolean"},
        "summary": {"type": "string"},
        "findings": {"type": "array", "items": FINDING_ITEM_SCHEMA},
        "requirement_ambiguity": {"type": "boolean"},
        "ambiguity_detail": {"type": "string"},
    },
    "required": ["verdict", "integrity_violation", "summary", "findings", "requirement_ambiguity", "ambiguity_detail"],
    "additionalProperties": False,
}

FINAL_AUDIT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["PASS", "FAIL"]},
        "integrity_violation": {"type": "boolean"},
        "executive_summary": {"type": "string"},
        "requirement_matrix": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "properties": {
                    "requirement": {"type": "string"},
                    "status": {"type": "string", "enum": ["SATISFIED", "PARTIAL", "MISSING"]},
                    "evidence": {"type": "string"},
                },
                "required": ["requirement", "status", "evidence"],
                "additionalProperties": False,
            },
        },
        "blocking_gaps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "severity": {"type": "string", "enum": ["blocker", "major", "minor", "nit"]},
                    "title": {"type": "string"},
                    "files": {"type": "array", "items": {"type": "string"}},
                    "detail": {"type": "string"},
                },
                "required": ["severity", "title", "files", "detail"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["verdict", "integrity_violation", "executive_summary", "requirement_matrix", "blocking_gaps"],
    "additionalProperties": False,
}


# ---------------------------------------------------------------------------
# Phase 1.5: Plan Workflow
# ---------------------------------------------------------------------------


async def run_plan(
    *,
    runtime: RuntimeAdapter,
    run_dir: Path,
    skill_dir: Path,
    user_notes: str = "",
) -> Dict[str, Any]:
    runtime.phase("Preflight & Request Lock")
    hash_info = tw.verify_request_hash(run_dir)
    state = tw.load_state(run_dir)
    worktree = Path(state["worktree_path"]).resolve()
    request_md = (run_dir / "REQUEST.md").read_text(encoding="utf-8")
    role_models = state.get("role_models") or tw.DEFAULT_ROLE_MODELS
    plan_artifacts = run_dir / "artifacts" / "plan"
    plan_artifacts.mkdir(parents=True, exist_ok=True)
    runtime.log(f"REQUEST.md v{hash_info['version']} verified ({hash_info['sha256'][:12]}...) [backend={runtime.backend_name}]")

    # 1. Read-only Explorer
    runtime.phase("Phase 1.5a: Codebase Exploration")
    before_exp = tw.snapshot_worktree(worktree)
    explorer_sys = tw.load_prompt_template(skill_dir, "explorer")
    explorer_prompt = f"""{explorer_sys}

---
## Runtime Context
- `WORKTREE_DIR`: `{worktree}`
- `RUN_DIR`: `{run_dir}`
- `FORBIDDEN_PATHS`: {json.dumps(state.get("forbidden_paths", []), ensure_ascii=False)}
- `VERIFICATION_COMMANDS`: {json.dumps(state.get("verification_commands", []), ensure_ascii=False)}

## Frozen REQUEST.md
{request_md}

## Additional User Notes
{user_notes or "None"}

Inspect `WORKTREE_DIR` (READ-ONLY!) and return a concise exploration dossier for milestone planning.
"""
    explore_result = await runtime.run_agent(
        prompt=explorer_prompt,
        schema=PLAN_EXPLORE_SCHEMA,
        role="Phase 1.5 Explorer",
        role_key="explorer",
        model=role_models.get("explorer", "inherit"),
        cwd=worktree,
        mode="readonly",
        extra_dirs=(run_dir,),
    )
    ro_check = tw.assert_readonly_unchanged(worktree, before_exp, role_name="phase15_explorer")
    tw.write_json(plan_artifacts / "explore.json", {"result": explore_result, "readonly_check": ro_check})
    if not ro_check["clean"]:
        raise tw.IntegrityViolationError(f"Explorer mutated read-only worktree: {ro_check}")
    runtime.log(f"Explorer indexed {len(explore_result.get('relevant_files', []))} relevant file(s).")

    if explore_result.get("requirement_ambiguity"):
        state["status"] = "plan_blocked_ambiguity"
        tw.save_state(run_dir, state)
        return {
            "status": "AMBIGUITY_ESCALATED",
            "source": "explorer",
            "detail": explore_result.get("ambiguity_detail", ""),
            "run_dir": str(run_dir),
        }

    # 2. Read-only Planner
    runtime.phase("Phase 1.5b: Milestone Planning")
    before_plan = tw.snapshot_worktree(worktree)
    planner_sys = tw.load_prompt_template(skill_dir, "planner")
    planner_prompt = f"""{planner_sys}

---
## Runtime Context
- `WORKTREE_DIR`: `{worktree}`
- `RUN_DIR`: `{run_dir}`
- `FORBIDDEN_PATHS`: {json.dumps(state.get("forbidden_paths", []), ensure_ascii=False)}
- `DEFAULT_VERIFICATION_COMMANDS`: {json.dumps(state.get("verification_commands", []), ensure_ascii=False)}
- {tw.integrity_mode_rules(state.get("integrity_mode", "development"))}

## Frozen REQUEST.md
{request_md}

## Explorer Dossier
```json
{json.dumps(explore_result, ensure_ascii=False, indent=2)}
```

## Additional User Notes
{user_notes or "None"}

Produce the vertical milestone roadmap JSON (typically 2-5 milestones, or 1 if the task is truly single-slice).
"""
    plan_result = await runtime.run_agent(
        prompt=planner_prompt,
        schema=PLAN_SCHEMA,
        role="Phase 1.5 Planner",
        role_key="planner",
        model=role_models.get("planner", "inherit"),
        cwd=worktree,
        mode="readonly",
        extra_dirs=(run_dir,),
    )
    ro_plan = tw.assert_readonly_unchanged(worktree, before_plan, role_name="phase15_planner")
    tw.write_json(plan_artifacts / "planner_raw.json", {"result": plan_result, "readonly_check": ro_plan})
    if not ro_plan["clean"]:
        raise tw.IntegrityViolationError(f"Planner mutated read-only worktree: {ro_plan}")

    if plan_result.get("requirement_ambiguity"):
        state["status"] = "plan_blocked_ambiguity"
        tw.save_state(run_dir, state)
        return {
            "status": "AMBIGUITY_ESCALATED",
            "source": "planner",
            "detail": plan_result.get("ambiguity_detail", ""),
            "run_dir": str(run_dir),
        }

    saved = tw.save_plan(run_dir, plan_result, approved=False)
    tw.append_progress(
        run_dir,
        f"- [{tw.utc_now_iso()}] Phase 1.5 generated `PLAN.md` with {saved['milestone_count']} milestone(s); awaiting user approval.",
    )
    runtime.log(f"Saved PLAN.md with {saved['milestone_count']} milestone(s).")
    return {
        "status": "PLAN_READY_FOR_APPROVAL",
        "run_dir": str(run_dir),
        "plan_md": str(run_dir / "PLAN.md"),
        "milestone_count": saved["milestone_count"],
        "milestones": [
            {
                "id": m["id"],
                "title": m["title"],
                "goal": m["goal"],
                "verification_commands": m["verification_commands"],
            }
            for m in plan_result["milestones"]
        ],
    }


# ---------------------------------------------------------------------------
# Phase 2: Single-Milestone Fresh Successor Workflow
# ---------------------------------------------------------------------------


async def run_milestone(
    *,
    runtime: RuntimeAdapter,
    run_dir: Path,
    milestone_id: str,
    skill_dir: Path,
    resume: bool = False,
    user_guidance: str = "",
) -> Dict[str, Any]:
    runtime.phase(f"{milestone_id}: Preflight & State Lock")
    tw.verify_request_hash(run_dir)
    state = tw.load_state(run_dir)
    if not state.get("plan_approved"):
        raise tw.EngineError("PLAN.md is not approved yet. Run `tw_cli.py approve-plan` after user confirmation.")

    plan = tw.read_json(run_dir / "plan.json")
    milestone_spec = next((m for m in plan.get("milestones", []) if m["id"] == milestone_id), None)
    if not milestone_spec:
        raise tw.EngineError(f"Milestone '{milestone_id}' not found in plan.json.")

    worktree = Path(state["worktree_path"]).resolve()
    if not worktree.exists():
        raise tw.EngineError(f"Isolated worktree missing: {worktree}")

    dirty_start = tw.list_dirty_files(worktree)
    if dirty_start["all"]:
        raise tw.EngineError(
            f"Worktree has dirty files before milestone start: {dirty_start['all']}. "
            "Clean or inspect worktree before running milestone."
        )

    request_md = (run_dir / "REQUEST.md").read_text(encoding="utf-8")
    progress_md = (run_dir / "PROGRESS.md").read_text(encoding="utf-8")
    forbidden_paths = state.get("forbidden_paths", [])
    integrity_mode = state.get("integrity_mode", "development")
    integrity_rules = tw.integrity_mode_rules(integrity_mode)
    role_models = state.get("role_models") or tw.DEFAULT_ROLE_MODELS
    max_fix_rounds = int(state.get("max_fix_rounds", 3))

    ms_dir = run_dir / "artifacts" / milestone_id
    ms_dir.mkdir(parents=True, exist_ok=True)

    ms_state = state.setdefault("milestones", {}).setdefault(
        milestone_id,
        {
            "id": milestone_id,
            "title": milestone_spec["title"],
            "status": "pending",
            "base_commit": None,
            "end_commit": None,
            "committed_tracks": [],
            "rounds_completed": 0,
            "last_failure_signature": None,
            "escalation": None,
        },
    )

    if not ms_state.get("base_commit"):
        ms_state["base_commit"] = tw.git_head(worktree)
    base_commit = ms_state["base_commit"]
    ms_state["status"] = "in_progress"
    ms_state["escalation"] = None
    state["status"] = f"running_{milestone_id}"
    tw.save_state(run_dir, state)

    runtime.log(
        f"Starting {milestone_id} ({milestone_spec['title']}) from base {base_commit[:10]} "
        f"(resume={resume}, backend={runtime.backend_name})"
    )

    def _record_escalation(reason: str, detail: str, extra: Dict[str, Any]) -> Dict[str, Any]:
        ms_state["status"] = "escalated"
        ms_state["escalation"] = {
            "reason": reason,
            "detail": detail,
            "timestamp": tw.utc_now_iso(),
            **extra,
        }
        state["status"] = f"escalated_{milestone_id}"
        tw.save_state(run_dir, state)
        tw.append_progress(
            run_dir,
            f"- [{tw.utc_now_iso()}] **{milestone_id} ESCALATED** (`{reason}`): {detail}",
        )
        return {
            "status": "ESCALATED",
            "milestone_id": milestone_id,
            "reason": reason,
            "detail": detail,
            "run_dir": str(run_dir),
            "worktree_path": str(worktree),
            "head_commit": tw.git_head(worktree),
            **extra,
        }

    # 1. Read-Only Explorer
    explore_file = ms_dir / "explore.json"
    saved_explore = tw.read_json(explore_file) if (resume and explore_file.exists()) else None
    if (
        saved_explore
        and saved_explore.get("readonly_check", {}).get("clean")
        and not saved_explore.get("result", {}).get("requirement_ambiguity")
    ):
        explore_result = saved_explore["result"]
        runtime.log("Reusing saved Explorer dossier for resumed milestone.")
    else:
        runtime.phase(f"{milestone_id}: Read-Only Exploration")
        before_exp = tw.snapshot_worktree(worktree)
        explorer_sys = tw.load_prompt_template(skill_dir, "explorer")
        explorer_prompt = f"""{explorer_sys}

---
## Runtime Context
- `WORKTREE_DIR`: `{worktree}`
- `MILESTONE`: `{milestone_id} — {milestone_spec['title']}`
- `TARGET_AREAS`: {json.dumps(milestone_spec.get('target_areas', []), ensure_ascii=False)}
- `FORBIDDEN_PATHS`: {json.dumps(forbidden_paths, ensure_ascii=False)}

## Frozen REQUEST.md
{request_md}

## Current Milestone Spec
```json
{json.dumps(milestone_spec, ensure_ascii=False, indent=2)}
```

## Current PROGRESS.md
{progress_md}

## User Guidance
{user_guidance or "None"}

Inspect ONLY what is needed for `{milestone_id}` inside `WORKTREE_DIR` (READ-ONLY) and return a focused dossier.
"""
        explore_result = await runtime.run_agent(
            prompt=explorer_prompt,
            schema=MS_EXPLORE_SCHEMA,
            role=f"{milestone_id} Explorer",
            role_key="explorer",
            model=role_models.get("explorer", "inherit"),
            cwd=worktree,
            mode="readonly",
            extra_dirs=(run_dir,),
        )
        ro_exp = tw.assert_readonly_unchanged(worktree, before_exp, role_name=f"{milestone_id}_explorer")
        tw.write_json(explore_file, {"result": explore_result, "readonly_check": ro_exp})
        if not ro_exp["clean"]:
            return _record_escalation("readonly_violation", f"Explorer mutated worktree: {ro_exp}", {"readonly_check": ro_exp})
        if explore_result.get("requirement_ambiguity"):
            return _record_escalation("requirement_ambiguity:explorer", explore_result.get("ambiguity_detail", ""), {})

    # 2. Fresh Milestone Orchestrator (Track Decomposition)
    tracks_file = ms_dir / "tracks.json"
    tracks_data: Dict[str, Any] = {}
    if resume and tracks_file.exists():
        tracks_data = tw.read_json(tracks_file)
        runtime.log(f"Reusing saved track plan ({len(tracks_data['tracks'])} tracks) for resumed milestone.")
    else:
        runtime.phase(f"{milestone_id}: Fresh Orchestrator Decomposition")
        orch_sys = tw.load_prompt_template(skill_dir, "orchestrator")
        validation_feedback = ""
        for attempt in (1, 2):
            before_orch = tw.snapshot_worktree(worktree)
            orch_prompt = f"""{orch_sys}

---
## Runtime Context
- `WORKTREE_DIR`: `{worktree}`
- `MILESTONE`: `{milestone_id} — {milestone_spec['title']}`
- `FORBIDDEN_PATHS`: {json.dumps(forbidden_paths, ensure_ascii=False)}
- {integrity_rules}

## Frozen REQUEST.md
{request_md}

## Current Milestone Spec
```json
{json.dumps(milestone_spec, ensure_ascii=False, indent=2)}
```

## Explorer Dossier
```json
{json.dumps(explore_result, ensure_ascii=False, indent=2)}
```

## User Guidance
{user_guidance or "None"}

{validation_feedback}

Decompose `{milestone_id}` into sequential Tracks with exclusive `owned_files`.
"""
            tracks_data = await runtime.run_agent(
                prompt=orch_prompt,
                schema=TRACKS_SCHEMA,
                role=f"{milestone_id} Orchestrator (try {attempt})",
                role_key="orchestrator",
                model=role_models.get("orchestrator", "inherit"),
                cwd=worktree,
                mode="readonly",
                extra_dirs=(run_dir,),
            )
            ro_orch = tw.assert_readonly_unchanged(worktree, before_orch, role_name=f"{milestone_id}_orchestrator")
            if not ro_orch["clean"]:
                return _record_escalation("readonly_violation", f"Orchestrator mutated worktree: {ro_orch}", {"readonly_check": ro_orch})
            if tracks_data.get("requirement_ambiguity"):
                return _record_escalation("requirement_ambiguity:orchestrator", tracks_data.get("ambiguity_detail", ""), {})
            check = tw.validate_track_ownership(tracks_data.get("tracks", []), forbidden_paths)
            if check["ok"]:
                tw.write_json(tracks_file, tracks_data)
                runtime.log(f"Orchestrator produced {len(tracks_data['tracks'])} validated track(s).")
                break
            validation_feedback = (
                "## PYTHON OWNERSHIP VALIDATION FAILED — FIX THESE ERRORS:\n- "
                + "\n- ".join(check["errors"])
            )
            if attempt == 2:
                return _record_escalation("invalid_track_ownership", "; ".join(check["errors"]), {"errors": check["errors"]})

    # 3. Serial Controlled Track Execution (Workers + Hard Scope Guard)
    runtime.phase(f"{milestone_id}: Scoped Track Implementation")
    worker_sys = tw.load_prompt_template(skill_dir, "worker")
    orch_sys = tw.load_prompt_template(skill_dir, "orchestrator")
    committed_ids = {t["id"] for t in ms_state.get("committed_tracks", [])}

    for tr in tracks_data["tracks"]:
        tid = tr["id"]
        if tid in committed_ids:
            runtime.log(f"Skipping already committed track {tid}.")
            continue

        owned_files = [tw.normalize_rel_path(p) for p in tr["owned_files"]]
        expansion_used = False

        for w_attempt in (1, 2):
            pre_head = tw.git_head(worktree)
            extra_note = ""
            if w_attempt == 2:
                extra_note = (
                    f"\n## UPDATED OWNED FILES (after scope review)\n"
                    f"Strictly edit ONLY these paths: {json.dumps(owned_files, ensure_ascii=False)}\n"
                )
            worker_prompt = f"""{worker_sys}

---
## Runtime Context
- `WORKTREE_DIR`: `{worktree}`
- `MILESTONE`: `{milestone_id}` | `TRACK`: `{tid} — {tr['title']}`
- `OWNED_FILES` (STRICTLY ALLOWED): {json.dumps(owned_files, ensure_ascii=False)}
- `FORBIDDEN_PATHS` (HARD BLOCKED): {json.dumps(forbidden_paths, ensure_ascii=False)}
- {integrity_rules}

## Frozen REQUEST.md
{request_md}

## Track Assignment
```json
{json.dumps(tr, ensure_ascii=False, indent=2)}
```

## Explorer Dossier
```json
{json.dumps(explore_result, ensure_ascii=False, indent=2)}
```

## User Guidance
{user_guidance or "None"}
{extra_note}

Implement `{tid}` cleanly inside `WORKTREE_DIR`. Do NOT git commit; leave allowed changes saved on disk.
"""
            w_res = await runtime.run_agent(
                prompt=worker_prompt,
                schema=WORKER_SCHEMA,
                role=f"{milestone_id} Worker {tid} (try {w_attempt})",
                role_key="worker",
                model=role_models.get("worker", "inherit"),
                cwd=worktree,
                mode="write",
                extra_dirs=(run_dir,),
            )
            tw.write_json(ms_dir / f"worker_{tid}_try{w_attempt}.json", w_res)

            if w_res.get("requirement_ambiguity"):
                tw.revert_all_dirty(worktree, pre_head)
                return _record_escalation(f"requirement_ambiguity:worker_{tid}", w_res.get("ambiguity_detail", ""), {})

            scope_check = tw.check_track_scope(worktree, owned_files, forbidden_paths)
            tw.write_json(ms_dir / f"scope_{tid}_try{w_attempt}.json", scope_check)

            if scope_check["forbidden_hits"]:
                tw.revert_all_dirty(worktree, pre_head)
                return _record_escalation(
                    "integrity_violation:forbidden_path",
                    f"Worker {tid} modified forbidden paths: {scope_check['forbidden_hits']}",
                    {"forbidden_hits": scope_check["forbidden_hits"]},
                )

            if scope_check["out_of_scope_files"]:
                tw.revert_specific_files(worktree, scope_check["out_of_scope_files"])
                runtime.log(f"Reverted unauthorized files from {tid}: {scope_check['out_of_scope_files']}")

            exp_reqs = w_res.get("scope_expansion_request") or []
            needs_retry = bool(scope_check["out_of_scope_files"]) or bool(exp_reqs) or w_res.get("status") == "needs_scope_expansion"

            if not needs_retry:
                commit_sha = tw.commit_track(worktree, f"tw({milestone_id}/{tid}): {tr['title']}")
                ms_state.setdefault("committed_tracks", []).append(
                    {
                        "id": tid,
                        "title": tr["title"],
                        "commit": commit_sha,
                        "owned_files": owned_files,
                        "changed_files": scope_check["allowed_files"],
                    }
                )
                tr["owned_files"] = owned_files
                tw.write_json(tracks_file, tracks_data)
                tw.save_state(run_dir, state)
                runtime.log(f"Committed track {tid} -> {(commit_sha or 'no-op')[:10]} ({len(scope_check['allowed_files'])} files)")
                break

            if expansion_used or w_attempt == 2:
                tw.revert_all_dirty(worktree, pre_head)
                return _record_escalation(
                    f"unauthorized_scope_violation:{tid}",
                    f"Worker {tid} violated owned_files boundary after retry: out_of_scope={scope_check['out_of_scope_files']}",
                    {"out_of_scope_files": scope_check["out_of_scope_files"], "owned_files": owned_files},
                )

            expansion_used = True
            req_items = exp_reqs or [
                {"path": p, "reason": "Worker edited outside owned_files without requesting first; reverted by Python."}
                for p in scope_check["out_of_scope_files"]
            ]
            exp_prompt = f"""{orch_sys}

---
## Scope Expansion Review Mode
- `MILESTONE`: `{milestone_id}` | `TRACK`: `{tid}`
- `CURRENT_OWNED_FILES`: {json.dumps(owned_files, ensure_ascii=False)}
- `FORBIDDEN_PATHS` (CAN NEVER BE APPROVED): {json.dumps(forbidden_paths, ensure_ascii=False)}
- `REQUESTED_EXPANSION`: {json.dumps(req_items, ensure_ascii=False)}

Approve ONLY strictly necessary non-forbidden paths (e.g. barrel export, shared index/config). Reject anything unnecessary.
"""
            exp_dec = await runtime.run_agent(
                prompt=exp_prompt,
                schema=EXPANSION_DECISION_SCHEMA,
                role=f"{milestone_id} Scope Approval ({tid})",
                role_key="orchestrator",
                model=role_models.get("orchestrator", "inherit"),
                cwd=worktree,
                mode="readonly",
                extra_dirs=(run_dir,),
            )
            tw.write_json(ms_dir / f"scope_expansion_{tid}.json", exp_dec)
            if exp_dec.get("approved"):
                for fp in exp_dec.get("approved_files") or []:
                    norm_fp = tw.normalize_rel_path(fp)
                    if norm_fp and not tw.matches_any(norm_fp, forbidden_paths) and norm_fp not in owned_files:
                        owned_files.append(norm_fp)
                runtime.log(f"Orchestrator expanded {tid} owned_files -> {owned_files}")

    # 4. Adversarial Verification Gate & Fix Loop
    all_milestone_owned = sorted(
        {tw.normalize_rel_path(p) for tr in tracks_data["tracks"] for p in tr.get("owned_files", [])}
    )
    verify_cmds = list(milestone_spec.get("verification_commands") or state.get("verification_commands") or [])

    start_round = int(ms_state.get("rounds_completed", 0)) + 1
    end_round = start_round + max_fix_rounds
    prev_sig = None if resume else ms_state.get("last_failure_signature")

    critic_sys = tw.load_prompt_template(skill_dir, "critic")
    challenger_sys = tw.load_prompt_template(skill_dir, "challenger")
    auditor_sys = tw.load_prompt_template(skill_dir, "auditor")

    for round_num in range(start_round, end_round + 1):
        round_dir = ms_dir / f"round-{round_num}"
        evidence_dir = round_dir / "evidence"
        probes_dir = round_dir / "challenger-probes"
        probes_dir.mkdir(parents=True, exist_ok=True)

        if resume and round_num == start_round and ms_state.get("last_blocking_issues"):
            runtime.phase(f"{milestone_id} R{round_num}: Resumed Targeted Fix")
            pre_fix_head = tw.git_head(worktree)
            fix_prompt = f"""{worker_sys}

---
## Runtime Context (Resumed Fix Round)
- `WORKTREE_DIR`: `{worktree}`
- `MILESTONE`: `{milestone_id}`
- `ALLOWED_MILESTONE_FILES`: {json.dumps(all_milestone_owned, ensure_ascii=False)} (you may also add/update test files cleanly; NEVER touch `FORBIDDEN_PATHS`)
- `FORBIDDEN_PATHS` (HARD BLOCKED): {json.dumps(forbidden_paths, ensure_ascii=False)}
- {integrity_rules}

## User Resume Guidance
{user_guidance or "Fix all blocking issues cleanly and add regression tests for Challenger findings."}

## Previous Blocking Issues
```json
{json.dumps(ms_state.get("last_blocking_issues", []), ensure_ascii=False, indent=2)}
```

Fix the root causes inside `WORKTREE_DIR`. Do NOT commit.
"""
            fix_res = await runtime.run_agent(
                prompt=fix_prompt,
                schema=WORKER_SCHEMA,
                role=f"{milestone_id} Resume Fix Worker R{round_num}",
                role_key="worker",
                model=role_models.get("worker", "inherit"),
                cwd=worktree,
                mode="write",
                extra_dirs=(run_dir,),
            )
            tw.write_json(round_dir / "resume_fix_worker.json", fix_res)
            dirty_now = tw.list_dirty_files(worktree)["all"]
            forb = [p for p in dirty_now if tw.matches_any(p, forbidden_paths)]
            if forb:
                tw.revert_all_dirty(worktree, pre_fix_head)
                return _record_escalation("integrity_violation:forbidden_path", f"Fix worker touched forbidden paths: {forb}", {"forbidden_hits": forb})
            tw.commit_track(worktree, f"tw({milestone_id}): resumed fix round {round_num}")

        # 4a. Deterministic Python Evidence
        runtime.phase(f"{milestone_id} R{round_num}: Python Deterministic Evidence")
        evidence = tw.collect_deterministic_evidence(
            run_dir=run_dir,
            worktree=worktree,
            base_commit=base_commit,
            commands=verify_cmds,
            evidence_dir=evidence_dir,
        )
        runtime.log(
            f"R{round_num} Evidence: hard_gate_passed={evidence['hard_gate_passed']}, "
            f"commands_passed={evidence['all_commands_passed']}, "
            f"changed_files={len(evidence['changed_files'])}"
        )

        # 4b. Parallel Adversarial Tri-Gate
        runtime.phase(f"{milestone_id} R{round_num}: Parallel Critic + Challenger + Auditor")
        before_gate = tw.snapshot_worktree(worktree)
        diff_excerpt = (evidence_dir / "milestone.diff").read_text(encoding="utf-8")[:40000]
        evidence_compact = {k: v for k, v in evidence.items() if k != "commands"}
        evidence_compact["commands"] = [
            {
                "command": c["command"],
                "exit_code": c["exit_code"],
                "passed": c["passed"],
                "stdout_file": c["stdout_file"],
                "stderr_file": c["stderr_file"],
                "stdout_tail": c["stdout_tail"][-1200:],
                "stderr_tail": c["stderr_tail"][-1200:],
            }
            for c in evidence["commands"]
        ]

        shared_context = f"""## Runtime Context
- `WORKTREE_DIR`: `{worktree}` (STRICTLY READ-ONLY!)
- `DIFF_FILE`: `{evidence['diff_file']}`
- `EVIDENCE_FILE`: `{evidence_dir / 'evidence.json'}`
- `MILESTONE`: `{milestone_id} — {milestone_spec['title']}` (Round {round_num})
- `FORBIDDEN_PATHS`: {json.dumps(forbidden_paths, ensure_ascii=False)}
- {integrity_rules}

## Frozen REQUEST.md
{request_md}

## Current Milestone Spec
```json
{json.dumps(milestone_spec, ensure_ascii=False, indent=2)}
```

## User Guidance (Authoritative Clarifications)
{user_guidance or "None"}

## Deterministic Evidence Summary
```json
{json.dumps(evidence_compact, ensure_ascii=False, indent=2)}
```

## Milestone Unified Diff (truncated to 40k chars; full file at DIFF_FILE)
```diff
{diff_excerpt}
```
"""

        critic_prompt = f"{critic_sys}\n\n---\n{shared_context}\nReview code correctness, contracts, and architecture (READ-ONLY)."
        challenger_prompt = (
            f"{challenger_sys}\n\n---\n"
            f"- `PROBES_DIR` (WRITE & RUN ALL ADVERSARIAL PROBES HERE ONLY): `{probes_dir}`\n"
            f"{shared_context}\n"
            f"Write and run real adversarial edge-case/failure probes strictly inside `{probes_dir}` without touching `{worktree}`."
        )
        auditor_prompt = f"{auditor_sys}\n\n---\n{shared_context}\nAudit integrity red lines, real evidence, and anti-reward-hacking compliance (READ-ONLY)."

        gate_specs = [
            {
                "role_key": "critic",
                "prompt": critic_prompt,
                "schema": REVIEW_SCHEMA,
                "role": f"{milestone_id} R{round_num} Critic",
                "model": role_models.get("critic", "inherit"),
                "mode": "readonly",
                "extra_dirs": (run_dir,),
            },
            {
                "role_key": "challenger",
                "prompt": challenger_prompt,
                "schema": REVIEW_SCHEMA,
                "role": f"{milestone_id} R{round_num} Challenger",
                "model": role_models.get("challenger", "inherit"),
                "mode": "challenger",
                "extra_dirs": (probes_dir, run_dir),
            },
            {
                "role_key": "auditor",
                "prompt": auditor_prompt,
                "schema": AUDITOR_SCHEMA,
                "role": f"{milestone_id} R{round_num} Auditor",
                "model": role_models.get("auditor", "inherit"),
                "mode": "readonly",
                "extra_dirs": (run_dir,),
            },
        ]

        if isinstance(runtime, AntigravityWorkflowAdapter):
            critic_res, challenger_res, auditor_res = await runtime.run_parallel(
                gate_specs,
                lambda s: runtime.make_agent_awaitable(
                    prompt=s["prompt"],
                    schema=s["schema"],
                    role=s["role"],
                    model=s["model"],
                ),
            )
        else:
            critic_res, challenger_res, auditor_res = await runtime.run_parallel(
                gate_specs,
                lambda s: runtime.run_agent(
                    prompt=s["prompt"],
                    schema=s["schema"],
                    role=s["role"],
                    role_key=s["role_key"],
                    model=s["model"],
                    cwd=worktree,
                    mode=s["mode"],
                    extra_dirs=s["extra_dirs"],
                ),
            )

        ro_gate = tw.assert_readonly_unchanged(worktree, before_gate, role_name=f"{milestone_id}_R{round_num}_tri_gate")
        tw.write_json(round_dir / "critic.json", critic_res)
        tw.write_json(round_dir / "challenger.json", challenger_res)
        tw.write_json(round_dir / "auditor.json", auditor_res)
        tw.write_json(round_dir / "readonly_check.json", ro_gate)

        if not ro_gate["clean"]:
            return _record_escalation(
                "readonly_violation:tri_gate",
                f"Adversarial verification role mutated read-only worktree (reverted): {ro_gate['mutated_files']}",
                {"readonly_check": ro_gate, "round": round_num},
            )

        relative_round = round_num - start_round + 1
        decision = tw.evaluate_gate_decision(
            round_num=relative_round,
            max_fix_rounds=max_fix_rounds,
            prev_failure_signature=prev_sig,
            critic=critic_res,
            challenger=challenger_res,
            auditor=auditor_res,
            evidence=evidence,
        )
        tw.write_json(round_dir / "decision.json", decision)

        for nb in decision["non_blocking_issues"]:
            tw.append_progress(
                run_dir,
                f"- [{milestone_id} R{round_num} | {nb['source']} | {nb['severity']}] **{nb['title']}** "
                f"({', '.join(nb.get('files') or ['general'])}): {nb.get('detail', '')[:240]}",
                section="## Non-Blocking Observations (Minor / Nit)",
            )

        ms_state["rounds_completed"] = round_num
        ms_state["last_failure_signature"] = decision["failure_signature"]
        ms_state["last_blocking_issues"] = decision["blocking_issues"]
        tw.save_state(run_dir, state)

        runtime.log(
            f"R{round_num} Gate -> {decision['action']} ({decision['reason']}); "
            f"blocking={len(decision['blocking_issues'])}, non_blocking={len(decision['non_blocking_issues'])}"
        )

        if decision["action"] == "PASS":
            ms_state["status"] = "completed"
            ms_state["end_commit"] = tw.git_head(worktree)
            ms_state["last_blocking_issues"] = []
            state["status"] = f"milestone_completed_{milestone_id}"
            tw.save_state(run_dir, state)
            tw.append_progress(
                run_dir,
                f"- [{tw.utc_now_iso()}] **{milestone_id} PASSED** in {relative_round} verification round(s) "
                f"(commits `{base_commit[:8]}..{ms_state['end_commit'][:8]}`, "
                f"changed files: {len(evidence['changed_files'])}, non-blocking notes: {len(decision['non_blocking_issues'])}).",
            )
            return {
                "status": "MILESTONE_PASSED",
                "milestone_id": milestone_id,
                "title": milestone_spec["title"],
                "rounds_used": relative_round,
                "base_commit": base_commit,
                "end_commit": ms_state["end_commit"],
                "changed_files": evidence["changed_files"],
                "commands_passed": [c["command"] for c in evidence["commands"] if c["passed"]],
                "non_blocking_count": len(decision["non_blocking_issues"]),
                "artifacts_dir": str(ms_dir),
                "run_dir": str(run_dir),
            }

        if decision["action"] == "ESCALATE":
            return _record_escalation(
                decision["reason"],
                f"Blocked at round {round_num} with {len(decision['blocking_issues'])} blocking issue(s).",
                {
                    "round": round_num,
                    "failure_signature": decision["failure_signature"],
                    "blocking_issues": decision["blocking_issues"],
                    "evidence_dir": str(evidence_dir),
                },
            )

        # 4d. RETRY -> Fresh Fix Worker
        prev_sig = decision["failure_signature"]
        runtime.phase(f"{milestone_id} R{round_num}: Targeted Fix Worker")
        pre_fix_head = tw.git_head(worktree)
        fix_prompt = f"""{worker_sys}

---
## Runtime Context (Fix Round {round_num})
- `WORKTREE_DIR`: `{worktree}`
- `MILESTONE`: `{milestone_id} — {milestone_spec['title']}`
- `MILESTONE_OWNED_FILES`: {json.dumps(all_milestone_owned, ensure_ascii=False)} (you may also add/update repository test files for regression coverage; NEVER touch `FORBIDDEN_PATHS`)
- `FORBIDDEN_PATHS` (HARD BLOCKED): {json.dumps(forbidden_paths, ensure_ascii=False)}
- {integrity_rules}

## Frozen REQUEST.md
{request_md}

## Blocking Issues To Fix (ONLY fix these + add permanent regression tests for Challenger defects)
```json
{json.dumps(decision["blocking_issues"], ensure_ascii=False, indent=2)}
```

Fix every blocking issue cleanly inside `WORKTREE_DIR`. If any issue includes a `probe_file` or `regression_test_needed: true`, add a permanent, clean regression test into the repository's test suite. Do NOT git commit.
"""
        fix_res = await runtime.run_agent(
            prompt=fix_prompt,
            schema=WORKER_SCHEMA,
            role=f"{milestone_id} Fix Worker R{round_num}",
            role_key="worker",
            model=role_models.get("worker", "inherit"),
            cwd=worktree,
            mode="write",
            extra_dirs=(run_dir,),
        )
        tw.write_json(round_dir / "fix_worker.json", fix_res)

        if fix_res.get("requirement_ambiguity"):
            tw.revert_all_dirty(worktree, pre_fix_head)
            return _record_escalation(f"requirement_ambiguity:fix_R{round_num}", fix_res.get("ambiguity_detail", ""), {"round": round_num})

        dirty_fix = tw.list_dirty_files(worktree)["all"]
        forb_fix = [p for p in dirty_fix if tw.matches_any(p, forbidden_paths)]
        if forb_fix:
            tw.revert_all_dirty(worktree, pre_fix_head)
            return _record_escalation(
                "integrity_violation:forbidden_path",
                f"Fix worker R{round_num} touched forbidden paths: {forb_fix}",
                {"forbidden_hits": forb_fix, "round": round_num},
            )

        fix_sha = tw.commit_track(worktree, f"tw({milestone_id}): fix round {round_num}")
        runtime.log(f"Fix round {round_num} committed -> {(fix_sha or 'no-op')[:10]}")

    return _record_escalation("max_fix_rounds_exceeded", "Exited fix loop without PASS.", {})


# ---------------------------------------------------------------------------
# Phase 3: Final Independent Success Auditor Workflow
# ---------------------------------------------------------------------------


async def run_final_audit(
    *,
    runtime: RuntimeAdapter,
    run_dir: Path,
    skill_dir: Path,
) -> Dict[str, Any]:
    runtime.phase("Final Audit: Deterministic Full-Repo Evidence")
    hash_info = tw.verify_request_hash(run_dir)
    state = tw.load_state(run_dir)
    worktree = Path(state["worktree_path"]).resolve()
    base_commit = state["base_commit"]
    verify_cmds = list(state.get("verification_commands") or [])
    role_models = state.get("role_models") or tw.DEFAULT_ROLE_MODELS

    final_dir = run_dir / "artifacts" / "final-audit"
    evidence_dir = final_dir / "evidence"
    evidence = tw.collect_deterministic_evidence(
        run_dir=run_dir,
        worktree=worktree,
        base_commit=base_commit,
        commands=verify_cmds,
        evidence_dir=evidence_dir,
    )
    runtime.log(
        f"Full evidence collected over {base_commit[:8]}..{evidence['head_commit'][:8]}: "
        f"hard_gate_passed={evidence['hard_gate_passed']} [backend={runtime.backend_name}]"
    )

    runtime.phase("Final Audit: Independent Success Auditor")
    before_sa = tw.snapshot_worktree(worktree)
    request_md = (run_dir / "REQUEST.md").read_text(encoding="utf-8")
    sa_sys = tw.load_prompt_template(skill_dir, "success_auditor")
    diff_excerpt = (evidence_dir / "milestone.diff").read_text(encoding="utf-8")[:50000]

    evidence_compact = {k: v for k, v in evidence.items() if k != "commands"}
    evidence_compact["commands"] = [
        {
            "command": c["command"],
            "exit_code": c["exit_code"],
            "passed": c["passed"],
            "duration_sec": c["duration_sec"],
            "stdout_file": c["stdout_file"],
            "stderr_file": c["stderr_file"],
            "stdout_tail": c["stdout_tail"][-1500:],
            "stderr_tail": c["stderr_tail"][-1500:],
        }
        for c in evidence["commands"]
    ]

    sa_prompt = f"""{sa_sys}

---
## Runtime Context
- `WORKTREE_DIR`: `{worktree}` (STRICTLY READ-ONLY!)
- `DIFF_FILE`: `{evidence['diff_file']}`
- `EVIDENCE_FILE`: `{evidence_dir / 'evidence.json'}`
- `BASE_COMMIT`: `{base_commit}` -> `HEAD_COMMIT`: `{evidence['head_commit']}`
- `FORBIDDEN_PATHS`: {json.dumps(state.get("forbidden_paths", []), ensure_ascii=False)}
- {tw.integrity_mode_rules(state.get("integrity_mode", "development"))}

## Original Immutable REQUEST.md (v{hash_info['version']}, sha256={hash_info['sha256']})
{request_md}

## Full Deterministic Evidence
```json
{json.dumps(evidence_compact, ensure_ascii=False, indent=2)}
```

## Full Branch Diff (truncated to 50k chars; full file at DIFF_FILE)
```diff
{diff_excerpt}
```

Perform an independent end-to-end audit strictly against the original REQUEST.md and real evidence.
"""
    sa_res = await runtime.run_agent(
        prompt=sa_prompt,
        schema=FINAL_AUDIT_SCHEMA,
        role="Success Auditor",
        role_key="success_auditor",
        model=role_models.get("success_auditor", "inherit"),
        cwd=worktree,
        mode="readonly",
        extra_dirs=(run_dir,),
    )
    ro_sa = tw.assert_readonly_unchanged(worktree, before_sa, role_name="success_auditor")
    tw.write_json(final_dir / "success_auditor.json", {"result": sa_res, "readonly_check": ro_sa})

    unsatisfied = [r for r in sa_res.get("requirement_matrix", []) if r.get("status") != "SATISFIED"]
    final_pass = (
        sa_res.get("verdict") == "PASS"
        and not sa_res.get("integrity_violation")
        and bool(evidence.get("hard_gate_passed"))
        and bool(ro_sa.get("clean"))
        and not unsatisfied
    )
    final_verdict = "PASS" if final_pass else "FAIL"

    matrix_rows = "\n".join(
        f"| {r['requirement']} | `{r['status']}` | {r['evidence']} |"
        for r in sa_res.get("requirement_matrix", [])
    )
    cmd_rows = "\n".join(
        f"| {c['index']} | `{c['command']}` | `{c['exit_code']}` | {c['duration_sec']}s | `{c['stdout_file']}` |"
        for c in evidence.get("commands", [])
    )
    changed_list = "\n".join(f"- `{f}`" for f in evidence.get("changed_files", [])) or "- _None_"
    gaps_md = (
        "\n".join(
            f"- **[{g['severity'].upper()}] {g['title']}** ({', '.join(g.get('files') or ['general'])}): {g['detail']}"
            for g in sa_res.get("blocking_gaps", [])
        )
        or "_None._"
    )
    merge_guide = tw.build_merge_guide(run_dir)

    delivery_md = f"""# Delivery Report — {state['task_name']}

- **Task ID**: `{state['task_id']}`
- **Final Verdict**: **`{final_verdict}`**
- **Task Branch**: `{state['task_branch']}` (base `{state['base_branch']}` @ `{base_commit[:10]}` -> HEAD `{evidence['head_commit'][:10]}`)
- **Worktree**: `{worktree}`
- **Integrity Mode**: `{state['integrity_mode']}`
- **Request Version & Hash**: `v{hash_info['version']}` (`{hash_info['sha256']}`)
- **Hard Evidence Gate**: `{"PASSED" if evidence['hard_gate_passed'] else "FAILED"}`

## Executive Summary

{sa_res.get('executive_summary', '')}

## 1. Requirement Traceability Matrix

| Requirement | Status | Evidence |
| :--- | :--- | :--- |
{matrix_rows}

## 2. Deterministic Verification Evidence

| # | Command | Exit Code | Duration | Stdout Log |
| :--- | :--- | :--- | :--- | :--- |
{cmd_rows}

## 3. Changed Files (`{base_commit[:8]}..{evidence['head_commit'][:8]}`)

{changed_list}

## 4. Remaining Gaps / Audit Notes

{gaps_md}

## 5. Non-Blocking Observations

See full log in `{run_dir / 'PROGRESS.md'}`.

{merge_guide}
"""

    delivery_path = final_dir / "DELIVERY.md"
    tw.write_text_utf8(delivery_path, delivery_md)

    state["final_audit"] = {
        "verdict": final_verdict,
        "timestamp": tw.utc_now_iso(),
        "head_commit": evidence["head_commit"],
        "hard_gate_passed": evidence["hard_gate_passed"],
        "integrity_violation": bool(sa_res.get("integrity_violation")) or bool(evidence["diff_scan"]["integrity_red_line"]),
        "delivery_report": str(delivery_path),
    }
    state["status"] = "completed_ready_for_merge" if final_pass else "final_audit_failed"
    tw.save_state(run_dir, state)
    tw.append_progress(
        run_dir,
        f"- [{tw.utc_now_iso()}] **FINAL AUDIT {final_verdict}** -> Delivery report saved at `{delivery_path}`.",
    )

    return {
        "status": f"FINAL_AUDIT_{final_verdict}",
        "verdict": final_verdict,
        "delivery_report": str(delivery_path),
        "task_branch": state["task_branch"],
        "worktree_path": str(worktree),
        "head_commit": evidence["head_commit"],
        "hard_gate_passed": evidence["hard_gate_passed"],
        "unsatisfied_requirements": unsatisfied,
        "blocking_gaps": sa_res.get("blocking_gaps", []),
    }
