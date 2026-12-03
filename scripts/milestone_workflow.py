"""Single-milestone Fresh Successor run_workflow script.

Executes one milestone end-to-end with hard Python state enforcement:
  1. Verify REQUEST.md SHA-256 lock + plan approval
  2. Read-only Explorer (zero worktree mutation asserted)
  3. Fresh Milestone Orchestrator -> non-overlapping Tracks with owned_files (validated by Python)
  4. Serial Track Workers with hard owned_files & forbidden_paths check + controlled scope expansion + per-track Git commit
  5. Adversarial Verification Loop (up to max_fix_rounds):
     - Python deterministic evidence (SHA-256, diff scan, real command execution)
     - Parallel strictly read-only Critic + Challenger (external probes dir) + Auditor
     - Deterministic PASS / RETRY / ESCALATE gate with circuit breakers
     - Targeted Fix Worker (codifying Challenger bugs as regression tests) on RETRY

Expected Args:
  run_dir        (str, required): Absolute path to ~/.teamwork-runs/<repo>/<task-id>
  milestone_id   (str, required): Milestone ID from plan.json (e.g. "M1")
  skill_dir      (str, optional): Path to teamwork-engine skill directory
  resume         (bool, optional): True when resuming an escalated milestone
  user_guidance  (str, optional): Explicit user guidance when starting/resuming
"""

import importlib.util
import json
import sys
from pathlib import Path

run_dir = Path(args["run_dir"]).expanduser().resolve()
milestone_id = str(args["milestone_id"]).strip()
skill_dir = Path(
    args.get("skill_dir") or (Path.home() / ".gemini" / "config" / "skills" / "teamwork-engine")
).expanduser().resolve()
resume = bool(args.get("resume", False))
user_guidance = str(args.get("user_guidance") or "").strip()

spec = importlib.util.spec_from_file_location("tw_core", str(skill_dir / "scripts" / "tw_core.py"))
tw = importlib.util.module_from_spec(spec)
sys.modules["tw_core"] = tw
spec.loader.exec_module(tw)

# ---------------------------------------------------------------------------
# JSON Schemas
# ---------------------------------------------------------------------------

EXPLORE_SCHEMA = {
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
}

TRACKS_SCHEMA = {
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
            },
        },
        "requirement_ambiguity": {"type": "boolean"},
        "ambiguity_detail": {"type": "string"},
    },
    "required": ["strategy", "tracks", "requirement_ambiguity", "ambiguity_detail"],
}

EXPANSION_DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "approved": {"type": "boolean"},
        "approved_files": {"type": "array", "items": {"type": "string"}},
        "reason": {"type": "string"},
    },
    "required": ["approved", "approved_files", "reason"],
}

WORKER_SCHEMA = {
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
}

FINDING_ITEM_SCHEMA = {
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
    "required": ["severity", "title", "files", "detail"],
}

REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["PASS", "FAIL"]},
        "summary": {"type": "string"},
        "findings": {"type": "array", "items": FINDING_ITEM_SCHEMA},
        "probes_executed": {"type": "array", "items": {"type": "string"}},
        "requirement_ambiguity": {"type": "boolean"},
        "ambiguity_detail": {"type": "string"},
    },
    "required": ["verdict", "summary", "findings", "requirement_ambiguity", "ambiguity_detail"],
}

AUDITOR_SCHEMA = {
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
}

# ---------------------------------------------------------------------------
# Preflight & State Loading
# ---------------------------------------------------------------------------

phase(f"{milestone_id}: Preflight & State Lock")
hash_info = tw.verify_request_hash(run_dir)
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
plan_md = (run_dir / "PLAN.md").read_text(encoding="utf-8")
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

log(f"Starting {milestone_id} ({milestone_spec['title']}) from base {base_commit[:10]} (resume={resume})")

# Helper to escalate cleanly and print summary
def record_escalation(reason: str, detail: str, extra: dict) -> None:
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
    payload = {
        "status": "ESCALATED",
        "milestone_id": milestone_id,
        "reason": reason,
        "detail": detail,
        "run_dir": str(run_dir),
        "worktree_path": str(worktree),
        "head_commit": tw.git_head(worktree),
        **extra,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------------------
# Phase 1: Read-Only Explorer (reuse saved dossier on resume if present)
# ---------------------------------------------------------------------------

explore_file = ms_dir / "explore.json"
escalated = False

if resume and explore_file.exists():
    explore_result = tw.read_json(explore_file)["result"]
    log("Reusing saved Explorer dossier for resumed milestone.")
else:
    phase(f"{milestone_id}: Read-Only Exploration")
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
    explore_result = await agent(
        explorer_prompt,
        schema=EXPLORE_SCHEMA,
        role=f"{milestone_id} Explorer",
        type_name="self",
        workspace="inherit",
        model=role_models.get("explorer", "inherit"),
    )
    ro_exp = tw.assert_readonly_unchanged(worktree, before_exp, role_name=f"{milestone_id}_explorer")
    tw.write_json(explore_file, {"result": explore_result, "readonly_check": ro_exp})
    if not ro_exp["clean"]:
        record_escalation("readonly_violation", f"Explorer mutated worktree: {ro_exp}", {"readonly_check": ro_exp})
        escalated = True
    elif explore_result.get("requirement_ambiguity"):
        record_escalation("requirement_ambiguity:explorer", explore_result.get("ambiguity_detail", ""), {})
        escalated = True

# ---------------------------------------------------------------------------
# Phase 2: Fresh Milestone Orchestrator (Track Decomposition)
# ---------------------------------------------------------------------------

tracks_file = ms_dir / "tracks.json"
tracks_data = None
if not escalated:
    if resume and tracks_file.exists():
        tracks_data = tw.read_json(tracks_file)
        log(f"Reusing saved track plan ({len(tracks_data['tracks'])} tracks) for resumed milestone.")
    else:
        phase(f"{milestone_id}: Fresh Orchestrator Decomposition")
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
            tracks_data = await agent(
                orch_prompt,
                schema=TRACKS_SCHEMA,
                role=f"{milestone_id} Orchestrator (try {attempt})",
                type_name="self",
                workspace="inherit",
                model=role_models.get("orchestrator", "inherit"),
            )
            ro_orch = tw.assert_readonly_unchanged(worktree, before_orch, role_name=f"{milestone_id}_orchestrator")
            if not ro_orch["clean"]:
                record_escalation("readonly_violation", f"Orchestrator mutated worktree: {ro_orch}", {"readonly_check": ro_orch})
                escalated = True
                break
            if tracks_data.get("requirement_ambiguity"):
                record_escalation("requirement_ambiguity:orchestrator", tracks_data.get("ambiguity_detail", ""), {})
                escalated = True
                break
            check = tw.validate_track_ownership(tracks_data.get("tracks", []), forbidden_paths)
            if check["ok"]:
                tw.write_json(tracks_file, tracks_data)
                log(f"Orchestrator produced {len(tracks_data['tracks'])} validated track(s).")
                break
            validation_feedback = (
                "## PYTHON OWNERSHIP VALIDATION FAILED — FIX THESE ERRORS:\n- "
                + "\n- ".join(check["errors"])
            )
            if attempt == 2:
                record_escalation("invalid_track_ownership", "; ".join(check["errors"]), {"errors": check["errors"]})
                escalated = True

# ---------------------------------------------------------------------------
# Phase 3: Serial Controlled Track Execution (Workers + Hard Scope Guard)
# ---------------------------------------------------------------------------

if not escalated:
    phase(f"{milestone_id}: Scoped Track Implementation")
    worker_sys = tw.load_prompt_template(skill_dir, "worker")
    orch_sys = tw.load_prompt_template(skill_dir, "orchestrator")
    committed_ids = {t["id"] for t in ms_state.get("committed_tracks", [])}

    for tr in tracks_data["tracks"]:
        tid = tr["id"]
        if tid in committed_ids:
            log(f"Skipping already committed track {tid}.")
            continue

        owned_files = [tw.normalize_rel_path(p) for p in tr["owned_files"]]
        expansion_used = False
        track_done = False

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
            w_res = await agent(
                worker_prompt,
                schema=WORKER_SCHEMA,
                role=f"{milestone_id} Worker {tid} (try {w_attempt})",
                type_name="self",
                workspace="inherit",
                model=role_models.get("worker", "inherit"),
            )
            tw.write_json(ms_dir / f"worker_{tid}_try{w_attempt}.json", w_res)

            if w_res.get("requirement_ambiguity"):
                tw.revert_all_dirty(worktree, pre_head)
                record_escalation(f"requirement_ambiguity:worker_{tid}", w_res.get("ambiguity_detail", ""), {})
                escalated = True
                break

            scope_check = tw.check_track_scope(worktree, owned_files, forbidden_paths)
            tw.write_json(ms_dir / f"scope_{tid}_try{w_attempt}.json", scope_check)

            # Hard red line: forbidden_paths touched -> immediate revert + escalate
            if scope_check["forbidden_hits"]:
                tw.revert_all_dirty(worktree, pre_head)
                record_escalation(
                    "integrity_violation:forbidden_path",
                    f"Worker {tid} modified forbidden paths: {scope_check['forbidden_hits']}",
                    {"forbidden_hits": scope_check["forbidden_hits"]},
                )
                escalated = True
                break

            # Out-of-scope edits -> immediately revert ONLY unauthorized files
            if scope_check["out_of_scope_files"]:
                tw.revert_specific_files(worktree, scope_check["out_of_scope_files"])
                log(f"Reverted unauthorized files from {tid}: {scope_check['out_of_scope_files']}")

            # Controlled scope expansion request (max once per track)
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
                log(f"Committed track {tid} -> {(commit_sha or 'no-op')[:10]} ({len(scope_check['allowed_files'])} files)")
                track_done = True
                break

            if expansion_used or w_attempt == 2:
                tw.revert_all_dirty(worktree, pre_head)
                record_escalation(
                    f"unauthorized_scope_violation:{tid}",
                    f"Worker {tid} violated owned_files boundary after retry: out_of_scope={scope_check['out_of_scope_files']}",
                    {"out_of_scope_files": scope_check["out_of_scope_files"], "owned_files": owned_files},
                )
                escalated = True
                break

            expansion_used = True
            # Build candidate expansion list from explicit request (or reverted out-of-scope if worker forgot to request)
            req_items = exp_reqs or [
                {"path": p, "reason": "Worker edited outside owned_files without requesting first; reverted by Python."}
                for p in scope_check["out_of_scope_files"]
            ]
            # Ask Orchestrator to approve/reject
            exp_prompt = f"""{orch_sys}

---
## Scope Expansion Review Mode
- `MILESTONE`: `{milestone_id}` | `TRACK`: `{tid}`
- `CURRENT_OWNED_FILES`: {json.dumps(owned_files, ensure_ascii=False)}
- `FORBIDDEN_PATHS` (CAN NEVER BE APPROVED): {json.dumps(forbidden_paths, ensure_ascii=False)}
- `REQUESTED_EXPANSION`: {json.dumps(req_items, ensure_ascii=False)}

Approve ONLY strictly necessary non-forbidden paths (e.g. barrel export, shared index/config). Reject anything unnecessary.
"""
            exp_dec = await agent(
                exp_prompt,
                schema=EXPANSION_DECISION_SCHEMA,
                role=f"{milestone_id} Scope Approval ({tid})",
                type_name="self",
                workspace="inherit",
                model=role_models.get("orchestrator", "inherit"),
            )
            tw.write_json(ms_dir / f"scope_expansion_{tid}.json", exp_dec)
            if exp_dec.get("approved"):
                for fp in exp_dec.get("approved_files") or []:
                    norm_fp = tw.normalize_rel_path(fp)
                    if norm_fp and not tw.matches_any(norm_fp, forbidden_paths) and norm_fp not in owned_files:
                        owned_files.append(norm_fp)
                log(f"Orchestrator expanded {tid} owned_files -> {owned_files}")

        if escalated or not track_done:
            break

# ---------------------------------------------------------------------------
# Phase 4: Adversarial Verification Gate & Fix Loop (Q13, Q14, Q15, Q19)
# ---------------------------------------------------------------------------

if not escalated:
    all_milestone_owned = sorted(
        {tw.normalize_rel_path(p) for tr in tracks_data["tracks"] for p in tr.get("owned_files", [])}
    )
    verify_cmds = list(milestone_spec.get("verification_commands") or state.get("verification_commands") or [])

    # When resuming after an escalation, grant a fresh budget of max_fix_rounds starting from next round
    start_round = int(ms_state.get("rounds_completed", 0)) + 1
    end_round = start_round + max_fix_rounds  # round start_round = initial verify; up to max_fix_rounds fixes
    prev_sig = None if resume else ms_state.get("last_failure_signature")

    critic_sys = tw.load_prompt_template(skill_dir, "critic")
    challenger_sys = tw.load_prompt_template(skill_dir, "challenger")
    auditor_sys = tw.load_prompt_template(skill_dir, "auditor")
    worker_sys = tw.load_prompt_template(skill_dir, "worker")

    for round_num in range(start_round, end_round + 1):
        round_dir = ms_dir / f"round-{round_num}"
        evidence_dir = round_dir / "evidence"
        probes_dir = round_dir / "challenger-probes"
        probes_dir.mkdir(parents=True, exist_ok=True)

        # If resuming straight into a fix round with user guidance and prior blocking issues exist
        if resume and round_num == start_round and ms_state.get("last_blocking_issues"):
            phase(f"{milestone_id} R{round_num}: Resumed Targeted Fix")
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
            fix_res = await agent(
                fix_prompt,
                schema=WORKER_SCHEMA,
                role=f"{milestone_id} Resume Fix Worker R{round_num}",
                type_name="self",
                workspace="inherit",
                model=role_models.get("worker", "inherit"),
            )
            tw.write_json(round_dir / "resume_fix_worker.json", fix_res)
            dirty_now = tw.list_dirty_files(worktree)["all"]
            forb = [p for p in dirty_now if tw.matches_any(p, forbidden_paths)]
            if forb:
                tw.revert_all_dirty(worktree, pre_fix_head)
                record_escalation("integrity_violation:forbidden_path", f"Fix worker touched forbidden paths: {forb}", {"forbidden_hits": forb})
                escalated = True
                break
            tw.commit_track(worktree, f"tw({milestone_id}): resumed fix round {round_num}")

        # 4a. Python Deterministic Hard Evidence Layer
        phase(f"{milestone_id} R{round_num}: Python Deterministic Evidence")
        evidence = tw.collect_deterministic_evidence(
            run_dir=run_dir,
            worktree=worktree,
            base_commit=base_commit,
            commands=verify_cmds,
            evidence_dir=evidence_dir,
        )
        log(
            f"R{round_num} Evidence: hard_gate_passed={evidence['hard_gate_passed']}, "
            f"commands_passed={evidence['all_commands_passed']}, "
            f"changed_files={len(evidence['changed_files'])}"
        )

        # 4b. Parallel Adversarial Tri-Gate (Critic + Challenger + Auditor — all strictly read-only on worktree)
        phase(f"{milestone_id} R{round_num}: Parallel Critic + Challenger + Auditor")
        before_gate = tw.snapshot_worktree(worktree)
        diff_excerpt = (evidence_dir / "milestone.diff").read_text(encoding="utf-8")[:40000]
        evidence_compact = {
            k: v
            for k, v in evidence.items()
            if k != "commands"
        }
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
            ("critic", critic_prompt, REVIEW_SCHEMA, f"{milestone_id} R{round_num} Critic", role_models.get("critic", "inherit")),
            ("challenger", challenger_prompt, REVIEW_SCHEMA, f"{milestone_id} R{round_num} Challenger", role_models.get("challenger", "inherit")),
            ("auditor", auditor_prompt, AUDITOR_SCHEMA, f"{milestone_id} R{round_num} Auditor", role_models.get("auditor", "inherit")),
        ]
        critic_res, challenger_res, auditor_res = await parallel(
            gate_specs,
            lambda s: agent(s[1], schema=s[2], role=s[3], type_name="self", workspace="inherit", model=s[4]),
        )

        ro_gate = tw.assert_readonly_unchanged(worktree, before_gate, role_name=f"{milestone_id}_R{round_num}_tri_gate")
        tw.write_json(round_dir / "critic.json", critic_res)
        tw.write_json(round_dir / "challenger.json", challenger_res)
        tw.write_json(round_dir / "auditor.json", auditor_res)
        tw.write_json(round_dir / "readonly_check.json", ro_gate)

        if not ro_gate["clean"]:
            record_escalation(
                "readonly_violation:tri_gate",
                f"Adversarial verification role mutated read-only worktree (reverted): {ro_gate['mutated_files']}",
                {"readonly_check": ro_gate, "round": round_num},
            )
            escalated = True
            break

        # 4c. Deterministic Gate Evaluation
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

        # Log non-blocking observations (minor / nit) into PROGRESS.md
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

        log(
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
            out = {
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
            print(json.dumps(out, ensure_ascii=False, indent=2))
            break

        if decision["action"] == "ESCALATE":
            record_escalation(
                decision["reason"],
                f"Blocked at round {round_num} with {len(decision['blocking_issues'])} blocking issue(s).",
                {
                    "round": round_num,
                    "failure_signature": decision["failure_signature"],
                    "blocking_issues": decision["blocking_issues"],
                    "evidence_dir": str(evidence_dir),
                },
            )
            escalated = True
            break

        # 4d. RETRY -> Spawn Fresh Fix Worker
        prev_sig = decision["failure_signature"]
        phase(f"{milestone_id} R{round_num}: Targeted Fix Worker")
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
        fix_res = await agent(
            fix_prompt,
            schema=WORKER_SCHEMA,
            role=f"{milestone_id} Fix Worker R{round_num}",
            type_name="self",
            workspace="inherit",
            model=role_models.get("worker", "inherit"),
        )
        tw.write_json(round_dir / "fix_worker.json", fix_res)

        if fix_res.get("requirement_ambiguity"):
            tw.revert_all_dirty(worktree, pre_fix_head)
            record_escalation(f"requirement_ambiguity:fix_R{round_num}", fix_res.get("ambiguity_detail", ""), {"round": round_num})
            escalated = True
            break

        dirty_fix = tw.list_dirty_files(worktree)["all"]
        forb_fix = [p for p in dirty_fix if tw.matches_any(p, forbidden_paths)]
        if forb_fix:
            tw.revert_all_dirty(worktree, pre_fix_head)
            record_escalation(
                "integrity_violation:forbidden_path",
                f"Fix worker R{round_num} touched forbidden paths: {forb_fix}",
                {"forbidden_hits": forb_fix, "round": round_num},
            )
            escalated = True
            break

        fix_sha = tw.commit_track(worktree, f"tw({milestone_id}): fix round {round_num}")
        log(f"Fix round {round_num} committed -> {(fix_sha or 'no-op')[:10]}")
