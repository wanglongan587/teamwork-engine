# teamwork-engine

Code-enforced multi-milestone engineering workflow for **Antigravity**, inspired by `/teamwork`'s architecture.

> **Core Philosophy**: Treat the LLM context window as volatile, scarce RAM; treat structured on-disk artifacts (`REQUEST.md`, `PLAN.md`, `PROGRESS.md`, `state.json`) as the durable source of truth; treat every milestone and adversarial reviewer as a clean-slate, isolated execution compartment enforced by deterministic Python code rather than prompt obedience alone.

---

## Why `teamwork-engine`?

Long-running coding sessions degrade for two reasons: **context bloat** and **goal drift / reward hacking** (weakening tests, mocking core logic, claiming completion without real command output). `teamwork-engine` prevents both at the **code layer**:

1. **Razor-Thin Main Chat (`Sentinel`)**: The primary conversation only handles Phase 1 scoping, milestone approval gates, and final delivery — it never reads dozens of repo files or accumulates implementation transcripts.
2. **Externalized State & Isolated Git Worktree**: All run artifacts and a dedicated task Git worktree live outside the target repository under `~/.teamwork-runs/<repo-slug>/<task-id>/` — zero repository pollution and zero interference with your active working tree.
3. **SHA-256 Locked Immutable North Star (`REQUEST.md`)**: Phase 1 freezes 5 mandatory sections (Goals/Non-Goals, Requirements, Verification Commands, Integrity Mode, Forbidden Paths) and locks `REQUEST.md`'s SHA-256 hash in `state.json`. Every milestone verifies the hash before running; mid-flight changes require an explicit user-triggered `amend` (`REQUEST.v1.md` backup + new hash).
4. **Milestone-Level Fresh Successors**: Phase 1.5 (`plan_workflow.py`), each Milestone (`milestone_workflow.py`), and final sign-off (`final_audit_workflow.py`) execute as independent `run_workflow` Python scripts starting from clean contexts.
5. **Strict File Ownership + Controlled Scope Expansion**: The Milestone `Orchestrator` decomposes work into non-overlapping Tracks with explicit `owned_files`. Python validates `git diff` + untracked files before every Track commit, immediately reverting out-of-scope edits (with one controlled `scope_expansion_request` review path) and immediately circuit-breaking on `forbidden_paths`.
6. **Two-Layer Deterministic Audit + Full Adversarial Tri-Gate**:
   - **Python Hard Evidence Layer (unbypassable)**: Checks `REQUEST.md` SHA-256, scans `git diff` for forbidden paths, added `.skip`/`xit`/`@pytest.mark.skip`/`t.Skip`/`#[ignore]` patterns, and removed test assertions, and **directly executes** all verification commands with full stdout/stderr/exit-code logs.
   - **Parallel Read-Only Tri-Gate**:
     - `Critic` — independent code & architecture review (`blocker` / `major` / `minor` / `nit`; only `blocker` & `major` trigger fix rounds).
     - `Challenger` — writes & runs real adversarial edge-case probes strictly in an external `challenger-probes/` directory (zero worktree mutation asserted); confirmed bugs are handed to the fix `Worker` to codify as permanent regression tests.
     - `Auditor` — semantic anti-reward-hacking review against active Integrity Mode (`development` / `demo` / `benchmark`).
   - **Circuit Breakers & Resume**: Caps auto-fix loops (default 3 rounds) and immediately escalates on 2 consecutive identical failure signatures, any Integrity red-line violation, or requirement ambiguity — preserving `state.json` for breakpoint resume.
7. **Safe Human-Controlled Delivery**: Ends with a clean-slate `Success Auditor` generating `DELIVERY.md` (requirement traceability matrix + real evidence + manual merge/cleanup guide). Never auto-merges, rebases, pushes, or deletes worktrees.

---

## Architecture Overview

```text
Main Chat (Thin Sentinel)
  ├── Phase 1: Scoping Interview -> tw_cli.py freeze (SHA-256 lock + isolated git worktree)
  ├── Phase 1.5: run_workflow(plan_workflow.py) -> Explorer + Planner -> PLAN.md [User Approval]
  ├── Phase 2 (per milestone, Fresh Successor): run_workflow(milestone_workflow.py)
  │     ├── Explorer (read-only asserted)
  │     ├── Orchestrator (exclusive owned_files validated in Python)
  │     ├── Workers (serial per Track + scope guard + per-Track Git commit)
  │     └── Adversarial Verification Loop (up to max_fix_rounds):
  │           ├── Python Deterministic Evidence (SHA-256 + diff scan + real command runs)
  │           ├── Parallel Read-Only Critic + Challenger (external probes) + Auditor
  │           └── Targeted Fix Worker (with regression tests) or Circuit-Breaker Escalation
  └── Phase 3: run_workflow(final_audit_workflow.py) -> Success Auditor -> DELIVERY.md
```

---

## Installation (Antigravity Global Skill)

Requirements:
- **Antigravity** (with `run_workflow` support)
- **Python 3.10+** (standard library only — zero pip dependencies)
- **Git 2.25+**

Clone directly into your global Antigravity skills directory:

```bash
git clone https://github.com/wanglongan587/teamwork-engine.git ~/.gemini/config/skills/teamwork-engine
```

Windows PowerShell:

```powershell
git clone https://github.com/wanglongan587/teamwork-engine.git "$env:USERPROFILE\.gemini\config\skills\teamwork-engine"
```

---

## Quick Start

In any local Git repository, start an Antigravity conversation and say:

> Use `teamwork-engine` to implement `<your multi-milestone task>`.

`Sentinel` will guide you through:
1. Phase 1 scoping interview & freezing `REQUEST.md`,
2. Phase 1.5 isolated milestone planning (`PLAN.md`),
3. Milestone-by-milestone approval & execution (`M1`, `M2`, ...),
4. Final independent `Success Auditor` sign-off (`DELIVERY.md`) and manual merge instructions.

### Operator CLI (`scripts/tw_cli.py`)

```bash
python scripts/tw_cli.py init --repo <REPO_PATH> --task-name <NAME>
python scripts/tw_cli.py freeze --run-dir <RUN_DIR> --request-file <DRAFT_MD> --verify-cmd "<CMD>"
python scripts/tw_cli.py approve-plan --run-dir <RUN_DIR>
python scripts/tw_cli.py status --run-dir <RUN_DIR>
python scripts/tw_cli.py amend --run-dir <RUN_DIR> --request-file <NEW_MD> --reason "<WHY>"
python scripts/tw_cli.py merge-guide --run-dir <RUN_DIR>
python scripts/tw_cli.py cleanup --run-dir <RUN_DIR> [--delete-branch]
```

---

## Repository Structure

```text
teamwork-engine/
├── SKILL.md                       # Sentinel operating manual & lifecycle protocol
├── prompts/                       # 8 self-contained role prompts
│   ├── explorer.md
│   ├── planner.md
│   ├── orchestrator.md
│   ├── worker.md
│   ├── critic.md
│   ├── challenger.md
│   ├── auditor.md
│   └── success_auditor.md
├── templates/                     # REQUEST.md / PLAN.md / PROGRESS.md / DELIVERY.md
├── scripts/
│   ├── tw_core.py                 # Deterministic engine, worktree/diff guards, evidence runner
│   ├── tw_cli.py                  # Operator CLI
│   ├── plan_workflow.py           # Phase 1.5 run_workflow script
│   ├── milestone_workflow.py      # Single-milestone Fresh Successor run_workflow script
│   └── final_audit_workflow.py    # Final Success Auditor run_workflow script
└── tests/
    └── test_tw_core.py            # Deterministic unit & integration test suite
```

## Running Tests

```bash
python tests/test_tw_core.py -v
```

## License

[MIT](./LICENSE)
