"""Final End-to-End Success Auditor run_workflow script.

Spawns a completely clean-slate Success Auditor after all milestones complete:
  1. Verifies immutable REQUEST.md SHA-256 lock
  2. Executes ALL REQUEST.md deterministic verification commands from Python over full base_commit..HEAD diff
  3. Runs strictly read-only Success Auditor to build full requirement traceability matrix
  4. Writes DELIVERY.md with manual review/merge/cleanup guide (NEVER auto-merges, pushes, or deletes worktree)

Expected Args:
  run_dir   (str, required): Absolute path to ~/.teamwork-runs/<repo>/<task-id>
  skill_dir (str, optional): Path to teamwork-engine skill directory
"""

import importlib.util
import json
import sys
from pathlib import Path

run_dir = Path(args["run_dir"]).expanduser().resolve()
skill_dir = Path(
    args.get("skill_dir") or (Path.home() / ".gemini" / "config" / "skills" / "teamwork-engine")
).expanduser().resolve()

spec = importlib.util.spec_from_file_location("tw_core", str(skill_dir / "scripts" / "tw_core.py"))
tw = importlib.util.module_from_spec(spec)
sys.modules["tw_core"] = tw
spec.loader.exec_module(tw)

FINAL_AUDIT_SCHEMA = {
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
            },
        },
    },
    "required": ["verdict", "integrity_violation", "executive_summary", "requirement_matrix", "blocking_gaps"],
}

phase("Final Audit: Deterministic Full-Repo Evidence")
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
log(
    f"Full evidence collected over {base_commit[:8]}..{evidence['head_commit'][:8]}: "
    f"hard_gate_passed={evidence['hard_gate_passed']}"
)

phase("Final Audit: Independent Success Auditor")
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

sa_res = await agent(
    sa_prompt,
    schema=FINAL_AUDIT_SCHEMA,
    role="Success Auditor",
    type_name="self",
    workspace="inherit",
    model=role_models.get("success_auditor", "inherit"),
)
ro_sa = tw.assert_readonly_unchanged(worktree, before_sa, role_name="success_auditor")
tw.write_json(final_dir / "success_auditor.json", {"result": sa_res, "readonly_check": ro_sa})

# Deterministic override: cannot PASS if hard gate failed, readonly violated, integrity violated, or any requirement != SATISFIED
unsatisfied = [r for r in sa_res.get("requirement_matrix", []) if r.get("status") != "SATISFIED"]
final_pass = (
    sa_res.get("verdict") == "PASS"
    and not sa_res.get("integrity_violation")
    and bool(evidence.get("hard_gate_passed"))
    and bool(ro_sa.get("clean"))
    and not unsatisfied
)
final_verdict = "PASS" if final_pass else "FAIL"

# Build DELIVERY.md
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

out = {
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
print(json.dumps(out, ensure_ascii=False, indent=2))
