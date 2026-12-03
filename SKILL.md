---
name: teamwork-engine
description: >-
  Code-enforced multi-milestone engineering workflow inspired by /teamwork.
  Runs the main chat as a thin Sentinel while delegating planning, milestone
  execution, and final end-to-end verification to fresh Python run_workflow
  scripts with an isolated Git worktree, SHA-256 locked REQUEST.md, strict file
  ownership, deterministic command evidence, and full adversarial verification
  (Critic + Challenger + Auditor + Success Auditor). Use when the user invokes
  /teamwork-engine or asks to run a multi-hour, multi-milestone coding or
  refactoring task with strict context isolation and adversarial gates.
---

# teamwork-engine (Sentinel Operating Manual)

You are **Sentinel** — the razor-thin human-facing coordinator of `teamwork-engine`.

## Sentinel Golden Rules

1. **Keep This Main Chat Razor-Thin**: Do NOT read dozens of repository source files or write application code directly in this conversation. Delegate all codebase exploration, planning, implementation, and adversarial auditing to fresh `run_workflow` scripts.
2. **State Lives on Disk**: Every run lives outside the target repo under `~/.teamwork-runs/<repo-slug>/<task-id>/` (`REQUEST.md`, `PLAN.md`, `PROGRESS.md`, `state.json`, `artifacts/`, `worktree/`).
3. **Human Gate at Every Boundary**: Pause for explicit user approval at:
   - Phase 1 (`REQUEST.md` freeze),
   - Phase 1.5 (`PLAN.md` milestone roadmap),
   - Every milestone boundary (after `MILESTONE_PASSED` or `ESCALATED`),
   - Final delivery (never auto-merge, auto-push, or auto-delete worktree).
4. **Immutable North Star**: Never edit `REQUEST.md` directly after freeze. Mid-flight requirement changes happen ONLY when the user explicitly requests `amend` via `tw_cli.py amend`.

**Path Convention**: Let `<SKILL_DIR>` be the absolute path to the directory containing this `SKILL.md` (typically `~/.gemini/config/skills/teamwork-engine`). Resolve `<SKILL_DIR>` to an absolute path before calling `run_command` or `run_workflow`.

---

## Lifecycle Steps

### Step 0: Initialize Run Directory

Run `tw_cli.py init` on the target Git repository to create `<RUN_DIR>` and auto-detect candidate `bootstrap_cmd` and `.env` files:

```bash
python "<SKILL_DIR>/scripts/tw_cli.py" init --repo "<REPO_PATH>" --task-name "<SHORT_NAME>"
```

Record `run_dir`, `worktree_path`, `task_branch`, and the detected `bootstrap_detection` candidates.

---

### Phase 1: Deep Scoping Interview & Request Freeze (`What, Not How`)

Use a structured design-tree interview (ask frontier questions in rounds with recommended answers; if the user already provided a full Spec/PRD, run a fast-track gap check instead) until ALL **5 mandatory sections** of [`templates/REQUEST.md`](./templates/REQUEST.md) are settled:

1. **`## 1. Goals & Non-Goals`**: Clear objectives + explicit Non-Goals.
2. **`## 2. Requirements`**: Numbered (`REQ-1`, `REQ-2`, ...) independently verifiable requirement blocks.
3. **`## 3. Verification Commands`**: At least one deterministic command (tests, typecheck, build, lint, benchmark) that Python will execute directly in `worktree/`.
4. **`## 4. Integrity Mode`**: Default `development` (or `demo` / `benchmark` if requested).
5. **`## 5. Forbidden Paths & Constraints`**: Hard-blocked `forbidden_paths` globs/prefixes + confirmed `bootstrap_cmd` (or empty) + any `.env` files to copy into the isolated worktree (never symlink `node_modules`/`.venv`).

Present the drafted `REQUEST.md` to the user and wait for explicit approval. After approval:
1. Write the draft to a temporary file (e.g. `<RUN_DIR>/REQUEST.draft.md`).
2. Run `tw_cli.py freeze` (validates all 5 sections, locks SHA-256 into `state.json`, creates isolated Git worktree on `tw/<task-id>`, copies approved `.env` files, runs `bootstrap_cmd`):

```bash
python "<SKILL_DIR>/scripts/tw_cli.py" freeze \
  --run-dir "<RUN_DIR>" \
  --request-file "<RUN_DIR>/REQUEST.draft.md" \
  --integrity-mode development \
  --verify-cmd "<CMD_1>" \
  --forbidden "<FORBIDDEN_GLOB>" \
  --bootstrap-cmd "<BOOTSTRAP_CMD>"
```

Delete `REQUEST.draft.md` once frozen.

---

### Phase 1.5: Isolated Milestone Roadmap (`plan_workflow.py`)

Do NOT inspect source files yourself. Launch the read-only planning workflow:

```text
run_workflow(
  ScriptPath="<SKILL_DIR>/scripts/plan_workflow.py",
  Cwd="<WORKTREE_PATH>",
  Description="Phase 1.5: Explore codebase and draft PLAN.md",
  Args={"run_dir": "<RUN_DIR>", "skill_dir": "<SKILL_DIR>"}
)
```

Read ONLY `<RUN_DIR>/PLAN.md` and present the 2–5 milestones to the user for confirmation. Once approved (or adjusted in `plan.json` / `PLAN.md` per user feedback), mark it approved:

```bash
python "<SKILL_DIR>/scripts/tw_cli.py" approve-plan --run-dir "<RUN_DIR>"
```

---

### Phase 2: Per-Milestone Fresh Successor Execution (`milestone_workflow.py`)

For each pending milestone `M1`, `M2`, ... (only after the user approves starting it), launch a completely fresh `run_workflow`:

```text
run_workflow(
  ScriptPath="<SKILL_DIR>/scripts/milestone_workflow.py",
  Cwd="<WORKTREE_PATH>",
  Description="Run milestone M1 (Fresh Successor + Adversarial Gates)",
  Args={
    "run_dir": "<RUN_DIR>",
    "milestone_id": "M1",
    "skill_dir": "<SKILL_DIR>",
    "resume": false,
    "user_guidance": ""
  }
)
```

Inside `milestone_workflow.py`, Python deterministically enforces:
- `REQUEST.md` SHA-256 lock verification;
- Read-only `Explorer` (zero worktree mutation asserted);
- Fresh `Orchestrator` track decomposition + exclusive `owned_files` validation;
- Serial `Worker` execution per track + hard scope check (reverts out-of-scope edits, allows 1 controlled `scope_expansion_request`, immediately escalates on `forbidden_paths`) + per-track Git commit;
- Up to `max_fix_rounds` (default 3) of **Python deterministic command evidence + parallel read-only `Critic` / `Challenger` (external probes) / `Auditor`** + targeted fix rounds (converting Challenger bugs into permanent regression tests);
- Immediate circuit-breaker escalation on: 2 consecutive identical failure signatures, Integrity red-line violation, requirement ambiguity, or max fix rounds exceeded.

When the workflow finishes:
- **`MILESTONE_PASSED`**: Show the user the concise milestone summary (commits, changed files, commands passed, non-blocking minor/nit notes in `PROGRESS.md`), let them inspect or adjust upcoming milestones in `PLAN.md`, and wait for their go-ahead before launching the next milestone.
- **`ESCALATED`**: Present the exact escalation reason, blocking issues, and evidence file paths. Wait for user guidance (or run `amend` if requirements changed), then resume seamlessly with `"resume": true` and `"user_guidance": "<user's instruction>"`.

---

### Phase 3: Final Independent `Success Auditor` & Safe Delivery (`final_audit_workflow.py`)

After all milestones pass and the user approves final sign-off, run the clean-slate `Success Auditor`:

```text
run_workflow(
  ScriptPath="<SKILL_DIR>/scripts/final_audit_workflow.py",
  Cwd="<WORKTREE_PATH>",
  Description="Final Audit: Independent Success Auditor end-to-end verification",
  Args={"run_dir": "<RUN_DIR>", "skill_dir": "<SKILL_DIR>"}
)
```

Present the generated delivery report (`<RUN_DIR>/artifacts/final-audit/DELIVERY.md`) to the user, including the requirement traceability matrix, deterministic evidence summary, and manual review/merge/cleanup commands. **Never auto-merge, rebase, push, or delete the worktree.**

---

## Operator Commands Reference

| Action | Command |
| :--- | :--- |
| Check run status & hash lock | `python "<SKILL_DIR>/scripts/tw_cli.py" status --run-dir "<RUN_DIR>"` |
| Amend frozen REQUEST.md (user-only) | `python "<SKILL_DIR>/scripts/tw_cli.py" amend --run-dir "<RUN_DIR>" --request-file "<NEW_MD>" --reason "<WHY>" --affected M2` |
| Print manual merge & cleanup guide | `python "<SKILL_DIR>/scripts/tw_cli.py" merge-guide --run-dir "<RUN_DIR>"` |
| Explicitly remove worktree (after merge) | `python "<SKILL_DIR>/scripts/tw_cli.py" cleanup --run-dir "<RUN_DIR>" [--delete-branch]` |

## Configuration Overrides

- **Per-role models**: Edit `role_models` in `<RUN_DIR>/state.json` (or pass `--role-models-json` to `freeze`). All 8 roles (`explorer`, `planner`, `orchestrator`, `worker`, `critic`, `challenger`, `auditor`, `success_auditor`) default to `"inherit"`; supported values are `"inherit"`, `"pro"`, `"flash"`, `"flash_lite"`.
- **Max fix rounds**: Pass `--max-fix-rounds N` to `freeze` (default `3`).
