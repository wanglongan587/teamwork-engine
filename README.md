# teamwork-engine

**Cross-agent**, code-enforced multi-milestone engineering workflow inspired by `/teamwork`'s architecture — works natively in **Antigravity** (`run_workflow`), **Claude Code** (`claude -p`), **OpenAI Codex** (`codex exec`), or **mixed cross-vendor teams** (e.g. Codex implements while Claude reviews & audits).

> **Core Philosophy**: Treat the LLM context window as volatile, scarce RAM; treat structured on-disk artifacts (`REQUEST.md`, `PLAN.md`, `PROGRESS.md`, `state.json`) as the durable source of truth; treat every milestone and adversarial reviewer as a clean-slate, isolated execution compartment enforced by deterministic Python code rather than prompt obedience alone.

---

## Why `teamwork-engine`?

Long-running coding sessions degrade for two reasons: **context bloat** and **goal drift / reward hacking** (weakening tests, mocking core logic, claiming completion without real command output). `teamwork-engine` prevents both at the **code layer**:

1. **Razor-Thin Main Chat (`Sentinel`)**: The primary conversation only handles Phase 1 scoping, milestone approval gates, and final delivery — it never reads dozens of repo files or accumulates implementation transcripts.
2. **Single Unified Engine, Pluggable Agent Backends**: One Python engine (`scripts/tw_engine.py`) powers both Antigravity's native `run_workflow` AND standalone CLI backends (`claude`, `codex`, `agy`, plus per-role mixed `role_backends` for cross-vendor adversarial checks).
3. **Externalized State & Isolated Git Worktree**: All run artifacts and a dedicated task Git worktree live outside the target repository under `~/.teamwork-runs/<repo-slug>/<task-id>/` — zero repository pollution and zero interference with your active working tree.
4. **SHA-256 Locked Immutable North Star (`REQUEST.md`)**: Phase 1 freezes 5 mandatory sections (Goals/Non-Goals, Requirements, Verification Commands, Integrity Mode, Forbidden Paths) and locks `REQUEST.md`'s SHA-256 hash in `state.json`. Every milestone verifies the hash before running; mid-flight changes require an explicit user-triggered `amend` (`REQUEST.v1.md` backup + new hash).
5. **Milestone-Level Fresh Successors**: Phase 1.5 (`plan`), each Milestone (`milestone`), and final sign-off (`final-audit`) execute as fresh, isolated runs starting from clean contexts.
6. **Strict File Ownership + Controlled Scope Expansion**: The Milestone `Orchestrator` decomposes work into non-overlapping Tracks with explicit `owned_files`. Python validates `git diff` + untracked files before every Track commit, immediately reverting out-of-scope edits (with one controlled `scope_expansion_request` review path) and immediately circuit-breaking on `forbidden_paths`.
7. **Two-Layer Deterministic Audit + Full Adversarial Tri-Gate**:
   - **Python Hard Evidence Layer (unbypassable)**: Checks `REQUEST.md` SHA-256, scans `git diff` for forbidden paths, added `.skip`/`xit`/`@pytest.mark.skip`/`t.Skip`/`#[ignore]` patterns, and removed test assertions, and **directly executes** all verification commands with full stdout/stderr/exit-code logs.
   - **Parallel Read-Only Tri-Gate**:
     - `Critic` — independent code & architecture review (`blocker` / `major` / `minor` / `nit`; only `blocker` & `major` trigger fix rounds).
     - `Challenger` — writes & runs real adversarial edge-case probes strictly in an external `challenger-probes/` directory (zero worktree mutation asserted); confirmed bugs are handed to the fix `Worker` to codify as permanent regression tests.
     - `Auditor` — semantic anti-reward-hacking review against active Integrity Mode (`development` / `demo` / `benchmark`).
   - **Circuit Breakers & Resume**: Caps auto-fix loops (default 3 rounds) and immediately escalates on 2 consecutive identical failure signatures, any Integrity red-line violation, or requirement ambiguity — preserving `state.json` for breakpoint resume.
8. **Safe Human-Controlled Delivery**: Ends with a clean-slate `Success Auditor` generating `DELIVERY.md` (requirement traceability matrix + real evidence + manual merge/cleanup guide). Never auto-merges, rebases, pushes, or deletes worktrees.

---

## Architecture Overview

```text
Main Chat (Thin Sentinel — Antigravity / Claude Code / Codex / Any Agent)
  ├── Phase 1: Scoping Interview -> tw_cli.py freeze (SHA-256 lock + isolated git worktree)
  ├── Phase 1.5: tw_engine.run_plan() -> Explorer + Planner -> PLAN.md [User Approval]
  ├── Phase 2 (per milestone, Fresh Successor): tw_engine.run_milestone()
  │     ├── Explorer (read-only asserted)
  │     ├── Orchestrator (exclusive owned_files validated in Python)
  │     ├── Workers (serial per Track + scope guard + per-Track Git commit)
  │     └── Adversarial Verification Loop (up to max_fix_rounds):
  │           ├── Python Deterministic Evidence (SHA-256 + diff scan + real command runs)
  │           ├── Parallel Read-Only Critic + Challenger (external probes) + Auditor
  │           └── Targeted Fix Worker (with regression tests) or Circuit-Breaker Escalation
  └── Phase 3: tw_engine.run_final_audit() -> Success Auditor -> DELIVERY.md

Runtime Backends (pluggable via tw_backends.py):
  ├── AntigravityWorkflowAdapter -> Native Antigravity `run_workflow` (plan/milestone/final_audit_workflow.py)
  ├── ClaudeCodeAdapter          -> `claude -p --output-format json --json-schema ... --no-session-persistence`
  ├── CodexAdapter               -> `codex exec --ephemeral --output-schema ... -o ... -s read-only|workspace-write -`
  ├── AgyCliAdapter              -> `agy -p` (when installed)
  └── CompositeBackendAdapter    -> Per-role mixed `role_backends` (e.g. Codex builds, Claude audits)
```

---

## Installation (All Local Agents)

Requirements:
- **Python 3.10+** (standard library only — zero pip dependencies)
- **Git 2.25+**
- At least one supported runtime: **Antigravity**, **Claude Code CLI (`claude`)**, or **OpenAI Codex CLI (`codex`)**

### 1. Clone Once

```bash
git clone https://github.com/wanglongan587/teamwork-engine.git ~/.gemini/config/skills/teamwork-engine
```

Windows PowerShell:

```powershell
git clone https://github.com/wanglongan587/teamwork-engine.git "$env:USERPROFILE\.gemini\config\skills\teamwork-engine"
```

### 2. Link Into All Detected Local Agent Skill Directories

Run the built-in cross-platform installer (uses Windows Directory Junctions — no Admin required — or POSIX symlinks) to automatically link `teamwork-engine` into `~/.gemini/config/skills`, `~/.claude/skills`, `~/.codex/skills`, and `~/.agents/skills`:

```bash
python ~/.gemini/config/skills/teamwork-engine/scripts/install_skills.py
```

---

## Quick Start

### In Antigravity, Claude Code, or Codex Chat

Open any local Git repository and say:

> Use `teamwork-engine` to implement `<your multi-milestone task>`.

`Sentinel` automatically picks Antigravity's native `run_workflow` when available, or `scripts/tw_runner.py --backend auto` when running inside Claude Code, Codex, or a terminal.

### Standalone Terminal / Cross-Agent CLI (`scripts/tw_runner.py`)

```bash
# Detect available local CLI agent backends
python scripts/tw_runner.py backends

# Phase 1.5: Plan milestones
python scripts/tw_runner.py plan --run-dir <RUN_DIR> --backend auto

# Phase 2: Run milestone M1 (explicitly choose claude, codex, agy, or auto)
python scripts/tw_runner.py milestone --run-dir <RUN_DIR> --milestone M1 --backend claude

# Resume an escalated milestone with guidance
python scripts/tw_runner.py milestone --run-dir <RUN_DIR> --milestone M1 --resume --user-guidance "Use UTC timestamps"

# Phase 3: Final independent Success Auditor
python scripts/tw_runner.py final-audit --run-dir <RUN_DIR> --backend codex
```

### Cross-Vendor Adversarial Configuration (`<RUN_DIR>/state.json`)

Mix vendors across roles so the judge doesn't share the implementer's blind spots:

```json
{
  "default_backend": "codex",
  "role_backends": {
    "worker": "codex",
    "critic": "claude",
    "challenger": "codex",
    "auditor": "claude",
    "success_auditor": "claude"
  }
}
```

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
├── SKILL.md                       # Cross-agent Sentinel manual & lifecycle protocol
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
│   ├── tw_backends.py             # Pluggable adapters (Antigravity / Claude Code / Codex / Agy)
│   ├── tw_engine.py               # Single unified async orchestration engine
│   ├── tw_runner.py               # Standalone cross-agent CLI runner
│   ├── tw_cli.py                  # Deterministic operator CLI
│   ├── install_skills.py          # Cross-platform multi-agent skill linker
│   ├── plan_workflow.py           # Antigravity run_workflow shim (Phase 1.5)
│   ├── milestone_workflow.py      # Antigravity run_workflow shim (Milestone)
│   └── final_audit_workflow.py    # Antigravity run_workflow shim (Final Audit)
└── tests/
    └── test_tw_core.py            # Deterministic unit & integration test suite
```

## Running Tests

```bash
python tests/test_tw_core.py -v
```

## License

[MIT](./LICENSE)
