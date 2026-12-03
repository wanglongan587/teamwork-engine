"""Phase 1.5 run_workflow script: Read-only Explorer + Planner -> PLAN.md & plan.json.

Expected Args:
  run_dir   (str, required): Absolute path to ~/.teamwork-runs/<repo>/<task-id>
  skill_dir (str, optional): Absolute path to teamwork-engine skill directory
  user_notes (str, optional): Extra planning guidance from user
"""

import importlib.util
import json
import sys
from pathlib import Path

run_dir = Path(args["run_dir"]).expanduser().resolve()
skill_dir = Path(
    args.get("skill_dir") or (Path.home() / ".gemini" / "config" / "skills" / "teamwork-engine")
).expanduser().resolve()
user_notes = str(args.get("user_notes") or "").strip()

spec = importlib.util.spec_from_file_location("tw_core", str(skill_dir / "scripts" / "tw_core.py"))
tw = importlib.util.module_from_spec(spec)
sys.modules["tw_core"] = tw
spec.loader.exec_module(tw)

# 1. Deterministic preflight: verify immutable REQUEST.md hash
phase("Preflight & Request Lock")
hash_info = tw.verify_request_hash(run_dir)
state = tw.load_state(run_dir)
worktree = Path(state["worktree_path"]).resolve()
request_md = (run_dir / "REQUEST.md").read_text(encoding="utf-8")
role_models = state.get("role_models") or tw.DEFAULT_ROLE_MODELS
plan_artifacts = run_dir / "artifacts" / "plan"
plan_artifacts.mkdir(parents=True, exist_ok=True)
log(f"REQUEST.md v{hash_info['version']} verified ({hash_info['sha256'][:12]}...)")

EXPLORE_SCHEMA = {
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
}

PLAN_SCHEMA = {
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
            },
        },
        "risks": {"type": "array", "items": {"type": "string"}},
        "requirement_ambiguity": {"type": "boolean"},
        "ambiguity_detail": {"type": "string"},
    },
    "required": ["title", "summary", "milestones", "risks", "requirement_ambiguity", "ambiguity_detail"],
}

# 2. Read-only Explorer
phase("Phase 1.5a: Codebase Exploration")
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

explore_result = await agent(
    explorer_prompt,
    schema=EXPLORE_SCHEMA,
    role="Phase 1.5 Explorer",
    type_name="self",
    workspace="inherit",
    model=role_models.get("explorer", "inherit"),
)
ro_check = tw.assert_readonly_unchanged(worktree, before_exp, role_name="phase15_explorer")
tw.write_json(plan_artifacts / "explore.json", {"result": explore_result, "readonly_check": ro_check})
if not ro_check["clean"]:
    raise tw.IntegrityViolationError(f"Explorer mutated read-only worktree: {ro_check}")
log(f"Explorer indexed {len(explore_result.get('relevant_files', []))} relevant file(s).")

if explore_result.get("requirement_ambiguity"):
    state["status"] = "plan_blocked_ambiguity"
    tw.save_state(run_dir, state)
    out = {
        "status": "AMBIGUITY_ESCALATED",
        "source": "explorer",
        "detail": explore_result.get("ambiguity_detail", ""),
        "run_dir": str(run_dir),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
else:
    # 3. Read-only Planner
    phase("Phase 1.5b: Milestone Planning")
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
    plan_result = await agent(
        planner_prompt,
        schema=PLAN_SCHEMA,
        role="Phase 1.5 Planner",
        type_name="self",
        workspace="inherit",
        model=role_models.get("planner", "inherit"),
    )
    ro_plan = tw.assert_readonly_unchanged(worktree, before_plan, role_name="phase15_planner")
    tw.write_json(plan_artifacts / "planner_raw.json", {"result": plan_result, "readonly_check": ro_plan})
    if not ro_plan["clean"]:
        raise tw.IntegrityViolationError(f"Planner mutated read-only worktree: {ro_plan}")

    if plan_result.get("requirement_ambiguity"):
        state["status"] = "plan_blocked_ambiguity"
        tw.save_state(run_dir, state)
        out = {
            "status": "AMBIGUITY_ESCALATED",
            "source": "planner",
            "detail": plan_result.get("ambiguity_detail", ""),
            "run_dir": str(run_dir),
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        saved = tw.save_plan(run_dir, plan_result, approved=False)
        tw.append_progress(
            run_dir,
            f"- [{tw.utc_now_iso()}] Phase 1.5 generated `PLAN.md` with {saved['milestone_count']} milestone(s); awaiting user approval.",
        )
        log(f"Saved PLAN.md with {saved['milestone_count']} milestone(s).")
        out = {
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
        print(json.dumps(out, ensure_ascii=False, indent=2))
