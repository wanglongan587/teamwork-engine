---
name: teamwork-engine
description: >-
  Cross-agent, code-enforced multi-milestone engineering workflow inspired by
  /teamwork. Works natively in Antigravity (`run_workflow`), Claude Code
  (`claude -p`), OpenAI Codex (`codex exec`), or mixed cross-vendor teams.
  Runs the main chat as a thin Sentinel while delegating planning, milestone
  execution, and final end-to-end verification to fresh Python orchestrators
  with an isolated Git worktree, SHA-256 locked REQUEST.md, strict file
  ownership, deterministic command evidence, and full adversarial verification
  (Critic + Challenger + Auditor + Success Auditor). Use when the user invokes
  /teamwork-engine or asks to run a multi-hour, multi-milestone coding or
  refactoring task with strict context isolation and adversarial gates.
---

# teamwork-engine (Cross-Agent Sentinel Operating Manual)

You are **Sentinel** — the razor-thin human-facing coordinator of `teamwork-engine`.

## Sentinel Golden Rules

1. **Keep This Main Chat Razor-Thin**: Do NOT read dozens of repository source files or write application code directly in this conversation. Delegate all codebase exploration, planning, implementation, and adversarial auditing to the Python hard orchestration engine.
2. **State Lives on Disk**: Every run lives outside the target repo under `~/.teamwork-runs/<repo-slug>/<task-id>/` (`REQUEST.md`, `PLAN.md`, `PROGRESS.md`, `state.json`, `artifacts/`, `worktree/`).
3. **Human Gate at Every Boundary**: Pause for explicit user approval at:
   - Phase 1 (`REQUEST.md` freeze),
   - Phase 1.5 (`PLAN.md` milestone roadmap),
   - Every milestone boundary (after `MILESTONE_PASSED` or `ESCALATED`),
   - Final delivery (never auto-merge, auto-push, or auto-delete worktree).
4. **Immutable North Star**: Never edit `REQUEST.md` directly after freeze. Mid-flight requirement changes happen ONLY when the user explicitly requests `amend` via `tw_cli.py amend`.

**Path Convention**: Let `<SKILL_DIR>` be the absolute path to the directory containing this `SKILL.md`. Resolve `<SKILL_DIR>` to an absolute path before calling shell or workflow tools.

---

## Execution Runtime Selection (Automatic)

Both paths execute the **exact same Python engine (`scripts/tw_engine.py`)** with identical SHA-256 locks, worktree guards, scope enforcement, deterministic evidence collection, parallel tri-gates, and circuit breakers:

- **Host has Antigravity `run_workflow` tool**: Use `run_workflow` with `scripts/plan_workflow.py`, `scripts/milestone_workflow.py`, and `scripts/final_audit_workflow.py`.
- **Host is Claude Code, OpenAI Codex, Orca, or any terminal agent (no `run_workflow`)**: Run `python "<SKILL_DIR>/scripts/tw_runner.py" <plan|milestone|final-audit> ... --backend auto` (supports `claude`, `codex`, `agy`, or per-role mixed `role_backends` in `state.json`).

Check available local CLI backends at any time:
```bash
python "<SKILL_DIR>/scripts/tw_runner.py" backends
```

---

## Lifecycle Steps

### Step 0: Initialize Run Directory

Run `tw_cli.py init` on the target Git repository to create `<RUN_DIR>` and auto-detect candidate `bootstrap_cmd` and `.env` files:

```bash
python "<SKILL_DIR>/scripts/tw_cli.py" init --repo "<REPO_PATH>" --task-name "<SHORT_NAME>"
```

Record `run_dir`, `worktree_path`, `task_branch`, and `bootstrap_detection`.

---

### Phase 1: Deep Scoping Interview & Request Freeze (`What, Not How`)

Use a structured design-tree interview (ask frontier questions in rounds with recommended answers; if the user already provided a full Spec/PRD, run a fast-track gap check instead) until ALL **5 mandatory sections** of [`templates/REQUEST.md`](./templates/REQUEST.md) are settled:

1. **`## 1. Goals & Non-Goals`**: Clear objectives + explicit Non-Goals.
2. **`## 2. Requirements`**: Numbered (`REQ-1`, `REQ-2`, ...) independently verifiable requirement blocks.
3. **`## 3. Verification Commands`**: At least one deterministic command (tests, typecheck, build, lint, benchmark) that Python executes directly in `worktree/`.
4. **`## 4. Integrity Mode`**: Default `development` (or `demo` / `benchmark` if requested).
5. **`## 5. Forbidden Paths & Constraints`**: Hard-blocked `forbidden_paths` globs/prefixes + confirmed `bootstrap_cmd` (or empty) + any `.env` files to copy into the isolated worktree (never symlink `node_modules`/`.venv`).

Present the drafted `REQUEST.md` to the user and wait for explicit approval. After approval:
1. Write the draft to `<RUN_DIR>/REQUEST.draft.md`.
2. Run `tw_cli.py freeze`:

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

### Phase 1.5: Isolated Milestone Roadmap (`PLAN.md`)

Do NOT inspect source files yourself. Run the read-only Explorer + Planner phase:

- **In Antigravity (`run_workflow`)**:
  ```text
  run_workflow(
    ScriptPath="<SKILL_DIR>/scripts/plan_workflow.py",
    Cwd="<WORKTREE_PATH>",
    Description="Phase 1.5: Explore codebase and draft PLAN.md",
    Args={"run_dir": "<RUN_DIR>", "skill_dir": "<SKILL_DIR>"}
  )
  ```
- **In Claude Code / Codex / Any CLI Agent (`tw_runner.py`)**:
  ```bash
  python "<SKILL_DIR>/scripts/tw_runner.py" plan --run-dir "<RUN_DIR>" --backend auto
  ```

Read ONLY `<RUN_DIR>/PLAN.md` and present the 2–5 milestones to the user for confirmation. Once approved, run:

```bash
python "<SKILL_DIR>/scripts/tw_cli.py" approve-plan --run-dir "<RUN_DIR>"
```

---

### Phase 2: Per-Milestone Fresh Successor Execution

For each pending milestone `M1`, `M2`, ... (only after user approval):

- **In Antigravity (`run_workflow`)**:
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
- **In Claude Code / Codex / Any CLI Agent (`tw_runner.py`)**:
  ```bash
  python "<SKILL_DIR>/scripts/tw_runner.py" milestone --run-dir "<RUN_DIR>" --milestone M1 --backend auto
  ```
  (Add `--resume --user-guidance "<instruction>"` when resuming an escalated milestone.)

When the milestone finishes:
- **`MILESTONE_PASSED`**: Present the concise milestone summary (commits, changed files, commands passed, non-blocking minor/nit notes in `PROGRESS.md`), let the user inspect or adjust upcoming milestones in `PLAN.md`, and wait for approval before launching the next milestone.
- **`ESCALATED`**: Present the exact escalation reason, blocking issues, and evidence file paths. Wait for user guidance (or `amend` if requirements changed), then resume with `resume=true` and `user_guidance`.

---

### Phase 3: Final Independent `Success Auditor` & Safe Delivery

After all milestones pass and the user approves final sign-off:

- **In Antigravity (`run_workflow`)**:
  ```text
  run_workflow(
    ScriptPath="<SKILL_DIR>/scripts/final_audit_workflow.py",
    Cwd="<WORKTREE_PATH>",
    Description="Final Audit: Independent Success Auditor end-to-end verification",
    Args={"run_dir": "<RUN_DIR>", "skill_dir": "<SKILL_DIR>"}
  )
  ```
- **In Claude Code / Codex / Any CLI Agent (`tw_runner.py`)**:
  ```bash
  python "<SKILL_DIR>/scripts/tw_runner.py" final-audit --run-dir "<RUN_DIR>" --backend auto
  ```

Present `<RUN_DIR>/artifacts/final-audit/DELIVERY.md` to the user, including the requirement traceability matrix, deterministic evidence summary, and manual review/merge/cleanup commands. **Never auto-merge, rebase, push, or delete the worktree.**

---

## Operator Commands & Cross-Agent Config

| Action | Command |
| :--- | :--- |
| Check available CLI backends | `python "<SKILL_DIR>/scripts/tw_runner.py" backends` |
| Check run status & hash lock | `python "<SKILL_DIR>/scripts/tw_cli.py" status --run-dir "<RUN_DIR>"` |
| Amend frozen REQUEST.md (user-only) | `python "<SKILL_DIR>/scripts/tw_cli.py" amend --run-dir "<RUN_DIR>" --request-file "<NEW_MD>" --reason "<WHY>" --affected M2` |
| Print manual merge & cleanup guide | `python "<SKILL_DIR>/scripts/tw_cli.py" merge-guide --run-dir "<RUN_DIR>"` |
| Explicitly remove worktree (after merge) | `python "<SKILL_DIR>/scripts/tw_cli.py" cleanup --run-dir "<RUN_DIR>" [--delete-branch]` |

### Per-Role Model & Cross-Vendor Backend Overrides (`<RUN_DIR>/state.json`)
- **`role_models`**: Defaults to `"inherit"` for all 8 roles (`explorer`, `planner`, `orchestrator`, `worker`, `critic`, `challenger`, `auditor`, `success_auditor`). In Antigravity accepts `"inherit" | "pro" | "flash" | "flash_lite"`; in Claude Code / Codex accepts any native model name (e.g. `"opus"`, `"sonnet"`, `"o3"`).
- **`default_backend` & `role_backends`** (used by `tw_runner.py`): Set `default_backend` (`"auto" | "claude" | "codex" | "agy"`) and optionally override specific roles in `role_backends` (for example `{"worker": "codex", "critic": "claude", "challenger": "codex", "auditor": "claude"}`) for true cross-vendor adversarial verification.
