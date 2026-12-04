"""Core deterministic state machine, Git worktree manager, SHA-256 request lock,
diff/scope guard, hard command evidence runner, and circuit-breaker engine
for the `teamwork-engine` skill.

Uses Python standard library only (Python 3.10+).
"""

from __future__ import annotations

import datetime as _dt
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SCHEMA_VERSION = "1.0"
VALID_INTEGRITY_MODES = ("development", "demo", "benchmark")
VALID_SEVERITIES = ("blocker", "major", "minor", "nit")
BLOCKING_SEVERITIES = frozenset(("blocker", "major"))
ANTIGRAVITY_MODELS = ("inherit", "pro", "flash", "flash_lite")
VALID_BACKENDS = ("auto", "antigravity", "claude", "codex", "agy")
DEFAULT_ROLE_MODELS: Dict[str, str] = {
    "explorer": "inherit",
    "planner": "inherit",
    "orchestrator": "inherit",
    "worker": "inherit",
    "critic": "inherit",
    "challenger": "inherit",
    "auditor": "inherit",
    "success_auditor": "inherit",
}

MANDATORY_REQUEST_SECTIONS = (
    "## 1. Goals & Non-Goals",
    "## 2. Requirements",
    "## 3. Verification Commands",
    "## 4. Integrity Mode",
    "## 5. Forbidden Paths & Constraints",
)

# High-risk added-line patterns in diffs suggesting skipped/disabled tests
SKIP_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("js_skip_call", re.compile(r"\b(?:it|test|describe|context|suite)\.skip\s*\(")),
    ("js_x_test", re.compile(r"\b(?:xit|xtest|xdescribe|fit|fdescribe)\s*\(")),
    ("js_test_todo", re.compile(r"\b(?:it|test)\.todo\s*\(")),
    ("py_pytest_skip_dec", re.compile(r"@\s*pytest\.mark\.skip(?:if)?\b")),
    ("py_unittest_skip_dec", re.compile(r"@\s*unittest\.skip(?:If|Unless)?\b")),
    ("py_pytest_skip_call", re.compile(r"\bpytest\.skip\s*\(")),
    ("py_unittest_skip_call", re.compile(r"\.skipTest\s*\(")),
    ("go_t_skip", re.compile(r"\b(?:t|b)\.Skip(?:f|Now)?\s*\(")),
    ("rust_ignore_attr", re.compile(r"#\s*\[\s*ignore\b")),
)

ASSERTION_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"\bassert\b"),
    re.compile(r"\bexpect\s*\("),
    re.compile(r"\bassert[A-Z]\w*\s*\("),
    re.compile(r"\bassert_\w+\s*\("),
    re.compile(r"\bt\.(?:Error|Fatal)(?:f)?\s*\("),
)

TEST_FILE_HINT = re.compile(
    r"(?:^|/)(?:tests?|__tests__|spec|specs)/|(?:_test\.|\.test\.|\.spec\.|test_[^/]+\.)",
    re.IGNORECASE,
)


class EngineError(RuntimeError):
    """Base error raised for deterministic engine violations."""


class IntegrityViolationError(EngineError):
    """Raised when an immutable request or integrity red line is violated."""


# ---------------------------------------------------------------------------
# Basic helpers
# ---------------------------------------------------------------------------


def utc_now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize_rel_path(path: str) -> str:
    cleaned = path.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.rstrip("/")


def slugify(text: str, max_len: int = 36) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    if not slug:
        slug = "task"
    return slug[:max_len].rstrip("-") or "task"


def sha256_text(text: str) -> str:
    normalized = text.replace("\r\n", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_text(path.read_text(encoding="utf-8"))


def write_text_utf8(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content.replace("\r\n", "\n"), encoding="utf-8", newline="\n")


def read_json(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def runs_root(override: Optional[str] = None) -> Path:
    if override:
        return Path(override).expanduser().resolve()
    env_override = os.environ.get("TEAMWORK_RUNS_DIR")
    if env_override:
        return Path(env_override).expanduser().resolve()
    return (Path.home() / ".teamwork-runs").resolve()


def utf8_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if extra:
        env.update(extra)
    return env


# ---------------------------------------------------------------------------
# Subprocess & Git helpers
# ---------------------------------------------------------------------------


def run_cmd(
    args: Sequence[str] | str,
    cwd: Path,
    *,
    shell: bool = False,
    timeout: int = 600,
    env: Optional[Dict[str, str]] = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=str(cwd),
        shell=shell,
        text=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=utf8_env(env),
    )


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    cmd = ["git", "-c", "core.quotepath=false", "-C", str(cwd), *args]
    proc = run_cmd(cmd, cwd=cwd)
    if check and proc.returncode != 0:
        raise EngineError(
            f"git {' '.join(args)} failed (exit {proc.returncode}):\n"
            f"STDOUT: {proc.stdout.strip()}\nSTDERR: {proc.stderr.strip()}"
        )
    return proc


def detect_git_repo(path: Path) -> Dict[str, str]:
    proc = git(path, "rev-parse", "--show-toplevel")
    root = Path(proc.stdout.strip()).resolve()
    branch_proc = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    head_proc = git(root, "rev-parse", "HEAD")
    return {
        "repo_root": str(root),
        "repo_slug": slugify(root.name),
        "base_branch": branch_proc.stdout.strip(),
        "base_commit": head_proc.stdout.strip(),
    }


def detect_bootstrap_candidates(repo_root: Path) -> Dict[str, Any]:
    """Inspect repo lockfiles and .env files to propose safe bootstrap_cmd candidates."""
    candidates: List[str] = []
    if (repo_root / "pnpm-lock.yaml").exists():
        candidates.append("pnpm install --frozen-lockfile")
    elif (repo_root / "yarn.lock").exists():
        candidates.append("yarn install --frozen-lockfile")
    elif (repo_root / "package-lock.json").exists():
        candidates.append("npm ci")
    elif (repo_root / "package.json").exists():
        candidates.append("npm install")

    if (repo_root / "uv.lock").exists():
        candidates.append("uv sync --frozen")
    elif (repo_root / "poetry.lock").exists():
        candidates.append("poetry install")
    elif (repo_root / "requirements.txt").exists():
        candidates.append("python -m venv .venv && .venv\\Scripts\\python -m pip install -r requirements.txt" if os.name == "nt" else "python3 -m venv .venv && .venv/bin/pip install -r requirements.txt")

    if (repo_root / "Cargo.toml").exists():
        candidates.append("cargo fetch")
    if (repo_root / "go.mod").exists():
        candidates.append("go mod download")

    env_files = sorted(
        p.name
        for p in repo_root.iterdir()
        if p.is_file() and (p.name == ".env" or p.name.startswith(".env.")) and not p.name.endswith(".example")
    )
    return {
        "suggested_bootstrap_cmd": " && ".join(candidates),
        "candidates": candidates,
        "env_files": env_files,
    }


# ---------------------------------------------------------------------------
# Path matching (owned_files & forbidden_paths)
# ---------------------------------------------------------------------------


def path_matches_pattern(rel_path: str, pattern: str) -> bool:
    """Match a POSIX relative path against an exact path, directory prefix, or glob."""
    p = normalize_rel_path(rel_path)
    pat = normalize_rel_path(pattern)
    if not pat:
        return False
    if p == pat:
        return True
    # Directory prefix without wildcard (e.g. "src/auth" or "src/auth/")
    if not any(ch in pat for ch in "*?[]"):
        if p.startswith(pat + "/"):
            return True
    # Handle ** recursive globs properly
    if "**" in pat:
        regex_parts: List[str] = []
        i = 0
        while i < len(pat):
            if pat[i : i + 3] == "**/":
                regex_parts.append("(?:.+/)?")
                i += 3
            elif pat[i : i + 2] == "**":
                regex_parts.append(".*")
                i += 2
            elif pat[i] == "*":
                regex_parts.append("[^/]*")
                i += 1
            elif pat[i] == "?":
                regex_parts.append("[^/]")
                i += 1
            else:
                regex_parts.append(re.escape(pat[i]))
                i += 1
        return re.fullmatch("".join(regex_parts), p) is not None
    return fnmatch.fnmatchcase(p, pat)


def matches_any(rel_path: str, patterns: Sequence[str]) -> bool:
    return any(path_matches_pattern(rel_path, pat) for pat in patterns)


# ---------------------------------------------------------------------------
# Git status / diff / snapshot / revert
# ---------------------------------------------------------------------------


def git_head(worktree: Path) -> str:
    return git(worktree, "rev-parse", "HEAD").stdout.strip()


def git_status_porcelain(worktree: Path) -> str:
    return git(worktree, "status", "--porcelain", "-uall").stdout


def list_dirty_files(worktree: Path) -> Dict[str, List[str]]:
    """Return tracked modified/staged files and untracked non-ignored files."""
    unstaged = [
        normalize_rel_path(line)
        for line in git(worktree, "diff", "--name-only").stdout.splitlines()
        if line.strip()
    ]
    staged = [
        normalize_rel_path(line)
        for line in git(worktree, "diff", "--cached", "--name-only").stdout.splitlines()
        if line.strip()
    ]
    untracked = [
        normalize_rel_path(line)
        for line in git(worktree, "ls-files", "--others", "--exclude-standard").stdout.splitlines()
        if line.strip()
    ]
    tracked = sorted(set(unstaged) | set(staged))
    untracked_sorted = sorted(set(untracked))
    all_files = sorted(set(tracked) | set(untracked_sorted))
    return {
        "tracked": tracked,
        "untracked": untracked_sorted,
        "all": all_files,
    }


def snapshot_worktree(worktree: Path) -> Dict[str, Any]:
    return {
        "head": git_head(worktree),
        "status": git_status_porcelain(worktree),
        "dirty": list_dirty_files(worktree),
    }


def assert_readonly_unchanged(
    worktree: Path,
    before: Dict[str, Any],
    *,
    role_name: str,
    auto_revert: bool = True,
) -> Dict[str, Any]:
    """Verify a read-only role did not mutate HEAD or working tree files."""
    after = snapshot_worktree(worktree)
    head_changed = after["head"] != before["head"]
    status_changed = after["status"] != before["status"]
    if not head_changed and not status_changed:
        return {"clean": True, "role": role_name, "head_changed": False, "mutated_files": []}

    before_all = set(before["dirty"]["all"])
    after_all = set(after["dirty"]["all"])
    mutated = sorted(after_all - before_all)
    if not mutated and status_changed:
        mutated = after["dirty"]["all"]

    reverted = False
    if auto_revert:
        if head_changed:
            git(worktree, "reset", "--hard", before["head"])
        else:
            before_untracked = set(before["dirty"]["untracked"])
            for rel in after["dirty"]["untracked"]:
                if rel not in before_untracked:
                    target = worktree / rel
                    if target.is_file() or target.is_symlink():
                        target.unlink(missing_ok=True)
                    elif target.is_dir():
                        shutil.rmtree(target, ignore_errors=True)
            before_tracked = set(before["dirty"]["tracked"])
            to_restore = [r for r in after["dirty"]["tracked"] if r not in before_tracked]
            if to_restore:
                git(worktree, "reset", "--", *to_restore, check=False)
                git(worktree, "checkout", "--", *to_restore, check=False)
            elif status_changed and not before["status"]:
                git(worktree, "reset", "--hard", before["head"])
        reverted = True

    return {
        "clean": False,
        "role": role_name,
        "head_changed": head_changed,
        "before_head": before["head"],
        "after_head": after["head"],
        "mutated_files": mutated,
        "reverted": reverted,
    }


def revert_specific_files(worktree: Path, rel_paths: Sequence[str]) -> None:
    """Revert specific tracked or untracked files back to HEAD."""
    dirty = list_dirty_files(worktree)
    tracked_set = set(dirty["tracked"])
    untracked_set = set(dirty["untracked"])

    to_checkout = [normalize_rel_path(p) for p in rel_paths if normalize_rel_path(p) in tracked_set]
    to_delete = [normalize_rel_path(p) for p in rel_paths if normalize_rel_path(p) in untracked_set]

    if to_checkout:
        git(worktree, "reset", "--", *to_checkout, check=False)
        git(worktree, "checkout", "--", *to_checkout, check=False)
    for rel in to_delete:
        target = worktree / rel
        if target.is_file() or target.is_symlink():
            target.unlink(missing_ok=True)
        elif target.is_dir():
            shutil.rmtree(target, ignore_errors=True)


def revert_all_dirty(worktree: Path, head_commit: str) -> None:
    """Hard reset worktree back to head_commit and remove newly created untracked files."""
    dirty = list_dirty_files(worktree)
    git(worktree, "reset", "--hard", head_commit)
    for rel in dirty["untracked"]:
        target = worktree / rel
        if target.is_file() or target.is_symlink():
            target.unlink(missing_ok=True)
        elif target.is_dir():
            shutil.rmtree(target, ignore_errors=True)


def check_track_scope(
    worktree: Path,
    owned_files: Sequence[str],
    forbidden_paths: Sequence[str],
) -> Dict[str, Any]:
    """Validate all modified/created files in worktree against owned_files and forbidden_paths."""
    dirty = list_dirty_files(worktree)
    changed = dirty["all"]
    forbidden_hits = [p for p in changed if matches_any(p, forbidden_paths)]
    out_of_scope = [
        p for p in changed if p not in forbidden_hits and not matches_any(p, owned_files)
    ]
    allowed = [p for p in changed if p not in forbidden_hits and p not in out_of_scope]
    return {
        "ok": not forbidden_hits and not out_of_scope,
        "changed_files": changed,
        "allowed_files": allowed,
        "out_of_scope_files": out_of_scope,
        "forbidden_hits": forbidden_hits,
    }


def validate_track_ownership(
    tracks: Sequence[Dict[str, Any]],
    forbidden_paths: Sequence[str],
) -> Dict[str, Any]:
    """Verify Orchestrator's track decomposition has valid owned_files and zero forbidden hits."""
    errors: List[str] = []
    seen_exact: Dict[str, str] = {}
    for idx, tr in enumerate(tracks):
        tid = str(tr.get("id") or f"T{idx + 1}")
        owned = [normalize_rel_path(p) for p in (tr.get("owned_files") or []) if str(p).strip()]
        if not owned:
            errors.append(f"Track {tid} has empty owned_files.")
            continue
        for pat in owned:
            if matches_any(pat, forbidden_paths):
                errors.append(f"Track {tid} owned_files entry '{pat}' violates forbidden_paths.")
            if not any(ch in pat for ch in "*?[]"):
                if pat in seen_exact:
                    errors.append(
                        f"File '{pat}' is owned by both {seen_exact[pat]} and {tid}; "
                        "explicitly separate ownership or merge into one track."
                    )
                else:
                    seen_exact[pat] = tid
    return {"ok": not errors, "errors": errors}


def commit_track(worktree: Path, message: str) -> Optional[str]:
    """Stage all changes in worktree and create a commit. Returns new commit SHA or None if clean."""
    dirty = list_dirty_files(worktree)
    if not dirty["all"]:
        return None
    git(worktree, "add", "-A")
    # Ensure git user config exists locally so commits never fail on clean Windows setups
    name_proc = git(worktree, "config", "user.name", check=False)
    email_proc = git(worktree, "config", "user.email", check=False)
    extra_args: List[str] = []
    if name_proc.returncode != 0 or not name_proc.stdout.strip():
        extra_args.extend(["-c", "user.name=teamwork-engine"])
    if email_proc.returncode != 0 or not email_proc.stdout.strip():
        extra_args.extend(["-c", "user.email=teamwork-engine@local"])
    cmd = ["git", "-c", "core.quotepath=false", *extra_args, "-C", str(worktree), "commit", "-m", message]
    proc = run_cmd(cmd, cwd=worktree)
    if proc.returncode != 0:
        raise EngineError(f"git commit failed: {proc.stdout}\n{proc.stderr}")
    return git_head(worktree)


# ---------------------------------------------------------------------------
# Run lifecycle: init, freeze, amend, plan, progress, merge-guide, cleanup
# ---------------------------------------------------------------------------


def validate_request_content(
    content: str,
    *,
    integrity_mode: str,
    verification_commands: Sequence[str],
) -> List[str]:
    errors: List[str] = []
    if integrity_mode not in VALID_INTEGRITY_MODES:
        errors.append(
            f"Invalid integrity_mode '{integrity_mode}'. Must be one of: {', '.join(VALID_INTEGRITY_MODES)}."
        )
    if not verification_commands or not any(str(c).strip() for c in verification_commands):
        errors.append("At least one deterministic verification command is required before freezing REQUEST.md.")
    for header in MANDATORY_REQUEST_SECTIONS:
        if header not in content:
            errors.append(f"REQUEST.md is missing mandatory section header: '{header}'")
    return errors


def init_run(
    repo_path: Path,
    task_name: str,
    *,
    runs_dir: Optional[str] = None,
    task_id: Optional[str] = None,
) -> Dict[str, Any]:
    repo_info = detect_git_repo(repo_path)
    bootstrap_info = detect_bootstrap_candidates(Path(repo_info["repo_root"]))
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    tid = task_id or f"{stamp}-{slugify(task_name, max_len=28)}"
    run_dir = runs_root(runs_dir) / repo_info["repo_slug"] / tid
    if run_dir.exists():
        raise EngineError(f"Run directory already exists: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=False)
    (run_dir / "artifacts").mkdir(parents=True, exist_ok=True)

    state: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "task_id": tid,
        "task_name": task_name,
        "status": "scoping",
        "created_at": utc_now_iso(),
        "updated_at": utc_now_iso(),
        "repo_root": repo_info["repo_root"],
        "repo_slug": repo_info["repo_slug"],
        "base_branch": repo_info["base_branch"],
        "base_commit": repo_info["base_commit"],
        "run_dir": str(run_dir),
        "worktree_path": str(run_dir / "worktree"),
        "task_branch": f"tw/{tid}",
        "request_version": 0,
        "request_sha256": None,
        "integrity_mode": "development",
        "verification_commands": [],
        "forbidden_paths": [],
        "bootstrap_cmd": bootstrap_info["suggested_bootstrap_cmd"],
        "copy_env_files": [],
        "max_fix_rounds": 3,
        "default_backend": "auto",
        "role_backends": {},
        "role_models": dict(DEFAULT_ROLE_MODELS),
        "plan_approved": False,
        "milestones": {},
        "amendments": [],
        "final_audit": None,
    }
    write_json(run_dir / "state.json", state)
    return {
        "state": state,
        "bootstrap_detection": bootstrap_info,
    }


def load_state(run_dir: Path) -> Dict[str, Any]:
    state_file = run_dir / "state.json"
    if not state_file.exists():
        raise EngineError(f"state.json not found in {run_dir}")
    return read_json(state_file)


def save_state(run_dir: Path, state: Dict[str, Any]) -> None:
    state["updated_at"] = utc_now_iso()
    write_json(run_dir / "state.json", state)


def verify_request_hash(run_dir: Path) -> Dict[str, Any]:
    state = load_state(run_dir)
    req_path = run_dir / "REQUEST.md"
    if not req_path.exists():
        raise IntegrityViolationError(f"REQUEST.md missing in {run_dir}")
    expected = state.get("request_sha256")
    if not expected:
        raise IntegrityViolationError("REQUEST.md has not been frozen (request_sha256 is empty).")
    actual = sha256_file(req_path)
    if actual != expected:
        raise IntegrityViolationError(
            f"REQUEST.md SHA-256 mismatch! Expected {expected}, got {actual}. "
            "Agents must never edit REQUEST.md; use explicit `amend` workflow."
        )
    return {"ok": True, "sha256": actual, "version": state.get("request_version", 1)}


def freeze_request(
    run_dir: Path,
    request_markdown: str,
    *,
    integrity_mode: str = "development",
    verification_commands: Sequence[str],
    forbidden_paths: Sequence[str] = (),
    bootstrap_cmd: Optional[str] = None,
    copy_env_files: Sequence[str] = (),
    max_fix_rounds: int = 3,
    role_models: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    state = load_state(run_dir)
    if state.get("request_version", 0) > 0:
        raise EngineError("REQUEST.md is already frozen. Use `amend` to modify a frozen request.")

    errors = validate_request_content(
        request_markdown,
        integrity_mode=integrity_mode,
        verification_commands=verification_commands,
    )
    if errors:
        raise EngineError("REQUEST.md validation failed:\n- " + "\n- ".join(errors))

    req_path = run_dir / "REQUEST.md"
    write_text_utf8(req_path, request_markdown)
    digest = sha256_file(req_path)

    # Create isolated task git worktree
    repo_root = Path(state["repo_root"])
    worktree_path = Path(state["worktree_path"])
    task_branch = state["task_branch"]
    base_commit = state["base_commit"]
    if not worktree_path.exists():
        git(repo_root, "worktree", "add", "-b", task_branch, str(worktree_path), base_commit)

    # Copy explicitly approved .env files (never symlink)
    copied_envs: List[str] = []
    for rel_env in copy_env_files:
        src = repo_root / rel_env
        dst = worktree_path / rel_env
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied_envs.append(rel_env)

    # Run optional bootstrap command
    bootstrap_log: Optional[Dict[str, Any]] = None
    effective_bootstrap = (bootstrap_cmd if bootstrap_cmd is not None else state.get("bootstrap_cmd", "")).strip()
    if effective_bootstrap:
        proc = run_cmd(effective_bootstrap, cwd=worktree_path, shell=True, timeout=900)
        bootstrap_log = {
            "command": effective_bootstrap,
            "exit_code": proc.returncode,
            "stdout_tail": proc.stdout[-4000:],
            "stderr_tail": proc.stderr[-4000:],
        }
        write_json(run_dir / "artifacts" / "bootstrap.json", bootstrap_log)
        if proc.returncode != 0:
            raise EngineError(
                f"bootstrap_cmd failed (exit {proc.returncode}): {effective_bootstrap}\n"
                f"STDERR: {proc.stderr[-1500:]}"
            )

    merged_models = dict(DEFAULT_ROLE_MODELS)
    if role_models:
        for role, m in role_models.items():
            if not isinstance(m, str) or not m.strip():
                raise EngineError(f"Invalid model '{m}' for role '{role}'.")
            merged_models[role] = m.strip()

    state.update(
        {
            "status": "frozen",
            "request_version": 1,
            "request_sha256": digest,
            "integrity_mode": integrity_mode,
            "verification_commands": [str(c).strip() for c in verification_commands if str(c).strip()],
            "forbidden_paths": [normalize_rel_path(p) for p in forbidden_paths if str(p).strip()],
            "bootstrap_cmd": effective_bootstrap,
            "copy_env_files": copied_envs,
            "max_fix_rounds": max(1, int(max_fix_rounds)),
            "role_models": merged_models,
        }
    )
    save_state(run_dir, state)

    progress_md = (
        f"# Progress — {state['task_name']}\n\n"
        f"- **Task ID**: `{state['task_id']}`\n"
        f"- **Repo**: `{state['repo_root']}` (base `{state['base_branch']}` @ `{state['base_commit'][:10]}`)\n"
        f"- **Worktree**: `{state['worktree_path']}` (branch `{state['task_branch']}`)\n"
        f"- **Integrity Mode**: `{integrity_mode}`\n"
        f"- **Request Version**: `v1` (`{digest[:12]}...`)\n\n"
        f"## Timeline\n\n"
        f"- [{utc_now_iso()}] REQUEST.md v1 frozen and isolated worktree initialized.\n\n"
        f"## Non-Blocking Observations (Minor / Nit)\n\n"
        f"_None yet._\n"
    )
    write_text_utf8(run_dir / "PROGRESS.md", progress_md)

    return {
        "status": "frozen",
        "request_sha256": digest,
        "worktree_path": str(worktree_path),
        "task_branch": task_branch,
        "copied_envs": copied_envs,
        "bootstrap": bootstrap_log,
    }


def amend_request(
    run_dir: Path,
    new_markdown: str,
    reason: str,
    *,
    integrity_mode: Optional[str] = None,
    verification_commands: Optional[Sequence[str]] = None,
    forbidden_paths: Optional[Sequence[str]] = None,
    affected_milestones: Sequence[str] = (),
) -> Dict[str, Any]:
    state = load_state(run_dir)
    old_ver = int(state.get("request_version", 0))
    if old_ver < 1:
        raise EngineError("Cannot amend before REQUEST.md has been frozen.")

    eff_mode = integrity_mode or state["integrity_mode"]
    eff_cmds = list(verification_commands) if verification_commands is not None else list(state["verification_commands"])
    eff_forbidden = (
        [normalize_rel_path(p) for p in forbidden_paths if str(p).strip()]
        if forbidden_paths is not None
        else list(state.get("forbidden_paths", []))
    )

    errors = validate_request_content(
        new_markdown,
        integrity_mode=eff_mode,
        verification_commands=eff_cmds,
    )
    if errors:
        raise EngineError("Amended REQUEST.md validation failed:\n- " + "\n- ".join(errors))

    req_path = run_dir / "REQUEST.md"
    backup_path = run_dir / f"REQUEST.v{old_ver}.md"
    shutil.copy2(req_path, backup_path)

    write_text_utf8(req_path, new_markdown)
    new_digest = sha256_file(req_path)
    new_ver = old_ver + 1

    record = {
        "from_version": old_ver,
        "to_version": new_ver,
        "backup_file": backup_path.name,
        "reason": reason,
        "affected_milestones": list(affected_milestones),
        "old_sha256": state.get("request_sha256"),
        "new_sha256": new_digest,
        "timestamp": utc_now_iso(),
    }
    state["request_version"] = new_ver
    state["request_sha256"] = new_digest
    state["integrity_mode"] = eff_mode
    state["verification_commands"] = eff_cmds
    state["forbidden_paths"] = eff_forbidden
    state.setdefault("amendments", []).append(record)
    save_state(run_dir, state)

    append_progress(
        run_dir,
        f"- [{record['timestamp']}] **REQUEST AMENDED** `v{old_ver} -> v{new_ver}` "
        f"(backup: `{backup_path.name}`, sha256: `{new_digest[:12]}...`). "
        f"Reason: {reason}. Affected milestones: {', '.join(affected_milestones) or 'unspecified'}.",
    )
    return record


def append_progress(run_dir: Path, entry: str, *, section: str = "## Timeline") -> None:
    prog_path = run_dir / "PROGRESS.md"
    if not prog_path.exists():
        write_text_utf8(prog_path, f"# Progress\n\n{section}\n\n{entry}\n")
        return
    text = prog_path.read_text(encoding="utf-8")
    if section == "## Non-Blocking Observations (Minor / Nit)" and "_None yet._" in text:
        text = text.replace("_None yet._", entry, 1)
        write_text_utf8(prog_path, text)
        return
    idx = text.find(section)
    if idx == -1:
        text = text.rstrip() + f"\n\n{section}\n\n{entry}\n"
    else:
        next_header = text.find("\n## ", idx + len(section))
        if next_header == -1:
            text = text.rstrip() + "\n" + entry + "\n"
        else:
            before = text[:next_header].rstrip()
            after = text[next_header:]
            text = before + "\n" + entry + "\n" + after
    write_text_utf8(prog_path, text)


def render_plan_markdown(plan: Dict[str, Any]) -> str:
    lines: List[str] = [
        f"# Project Plan — {plan.get('title', 'Untitled')}",
        "",
        f"## Architecture Summary",
        "",
        plan.get("summary", "").strip(),
        "",
        "## Milestones",
        "",
    ]
    for m in plan.get("milestones", []):
        lines.append(f"### {m['id']}: {m['title']}")
        lines.append(f"- **Goal**: {m['goal']}")
        deps = ", ".join(m.get("depends_on") or []) or "None"
        lines.append(f"- **Depends On**: {deps}")
        areas = ", ".join(f"`{a}`" for a in (m.get("target_areas") or [])) or "TBD"
        lines.append(f"- **Target Areas**: {areas}")
        lines.append("- **Acceptance Criteria**:")
        for ac in m.get("acceptance_criteria") or []:
            lines.append(f"  - {ac}")
        lines.append("- **Verification Commands**:")
        for cmd in m.get("verification_commands") or []:
            lines.append(f"  - `{cmd}`")
        lines.append("")
    if plan.get("risks"):
        lines.append("## Key Risks")
        lines.append("")
        for r in plan["risks"]:
            lines.append(f"- {r}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def save_plan(run_dir: Path, plan: Dict[str, Any], *, approved: bool = False) -> Dict[str, Any]:
    milestones = plan.get("milestones") or []
    if not milestones:
        raise EngineError("Plan must include at least 1 milestone.")
    seen_ids: set[str] = set()
    for m in milestones:
        mid = str(m.get("id", "")).strip()
        if not mid or mid in seen_ids:
            raise EngineError(f"Invalid or duplicate milestone id: '{mid}'")
        seen_ids.add(mid)
        if not (m.get("verification_commands") or []):
            raise EngineError(f"Milestone {mid} must specify at least one verification command.")

    write_json(run_dir / "plan.json", plan)
    write_text_utf8(run_dir / "PLAN.md", render_plan_markdown(plan))

    state = load_state(run_dir)
    state["plan_approved"] = bool(approved)
    state["status"] = "planned" if approved else "plan_pending_approval"
    existing_ms = state.setdefault("milestones", {})
    for m in milestones:
        mid = m["id"]
        if mid not in existing_ms:
            existing_ms[mid] = {
                "id": mid,
                "title": m["title"],
                "status": "pending",
                "base_commit": None,
                "end_commit": None,
                "committed_tracks": [],
                "rounds_completed": 0,
                "last_failure_signature": None,
                "escalation": None,
            }
        else:
            existing_ms[mid]["title"] = m["title"]
    save_state(run_dir, state)
    return {"milestone_count": len(milestones), "approved": approved}


def approve_plan(run_dir: Path) -> Dict[str, Any]:
    state = load_state(run_dir)
    if not (run_dir / "plan.json").exists():
        raise EngineError("plan.json does not exist yet. Run Phase 1.5 plan workflow first.")
    state["plan_approved"] = True
    if state["status"] in ("frozen", "plan_pending_approval"):
        state["status"] = "planned"
    save_state(run_dir, state)
    append_progress(run_dir, f"- [{utc_now_iso()}] PLAN.md approved by user.")
    return {"status": state["status"], "plan_approved": True}


# ---------------------------------------------------------------------------
# Deterministic Hard Audit Evidence Engine (Q14=A)
# ---------------------------------------------------------------------------


def scan_diff_integrity(
    diff_text: str,
    changed_files: Sequence[str],
    forbidden_paths: Sequence[str],
) -> Dict[str, Any]:
    """Deterministically scan a unified git diff for forbidden path edits,
    skipped/disabled tests, and removed test assertions.
    """
    forbidden_hits = [f for f in changed_files if matches_any(f, forbidden_paths)]
    skip_hits: List[Dict[str, Any]] = []
    removed_assertion_hits: List[Dict[str, Any]] = []

    current_file = ""
    for line in diff_text.splitlines():
        if line.startswith("+++ b/"):
            current_file = normalize_rel_path(line[6:])
            continue
        if line.startswith("---") or line.startswith("+++") or line.startswith("@@"):
            continue
        if line.startswith("+"):
            body = line[1:]
            for rule_name, pat in SKIP_PATTERNS:
                if pat.search(body):
                    skip_hits.append({"file": current_file, "rule": rule_name, "line": body.strip()[:200]})
        elif line.startswith("-"):
            body = line[1:]
            if current_file and TEST_FILE_HINT.search(current_file):
                if any(pat.search(body) for pat in ASSERTION_PATTERNS):
                    removed_assertion_hits.append({"file": current_file, "line": body.strip()[:200]})

    integrity_red_line = bool(forbidden_hits) or bool(skip_hits)
    return {
        "integrity_red_line": integrity_red_line,
        "forbidden_hits": forbidden_hits,
        "skip_hits": skip_hits,
        "removed_assertion_warnings": removed_assertion_hits,
    }


def collect_deterministic_evidence(
    run_dir: Path,
    worktree: Path,
    base_commit: str,
    commands: Sequence[str],
    evidence_dir: Path,
    *,
    command_timeout: int = 600,
) -> Dict[str, Any]:
    """Run all hard verification commands directly from Python and save complete evidence."""
    evidence_dir.mkdir(parents=True, exist_ok=True)
    hash_info = verify_request_hash(run_dir)
    state = load_state(run_dir)
    forbidden_paths = state.get("forbidden_paths", [])

    dirty = list_dirty_files(worktree)
    head_commit = git_head(worktree)
    changed_proc = git(worktree, "diff", "--name-only", f"{base_commit}..{head_commit}")
    changed_files = sorted(
        {normalize_rel_path(line) for line in changed_proc.stdout.splitlines() if line.strip()}
        | set(dirty["all"])
    )
    diff_proc = git(worktree, "diff", f"{base_commit}..{head_commit}")
    diff_text = diff_proc.stdout
    write_text_utf8(evidence_dir / "milestone.diff", diff_text)

    diff_scan = scan_diff_integrity(diff_text, changed_files, forbidden_paths)

    cmd_results: List[Dict[str, Any]] = []
    all_commands_passed = True
    for idx, raw_cmd in enumerate(commands, start=1):
        cmd_str = str(raw_cmd).strip()
        if not cmd_str:
            continue
        t0 = _dt.datetime.now(_dt.timezone.utc)
        try:
            proc = run_cmd(cmd_str, cwd=worktree, shell=True, timeout=command_timeout)
            exit_code = proc.returncode
            stdout = proc.stdout
            stderr = proc.stderr
            timed_out = False
        except subprocess.TimeoutExpired as exc:
            exit_code = 124
            stdout = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
            stderr = ((exc.stderr or "") if isinstance(exc.stderr, str) else "") + f"\n[TIMEOUT after {command_timeout}s]"
            timed_out = True
        elapsed = (_dt.datetime.now(_dt.timezone.utc) - t0).total_seconds()

        stdout_file = evidence_dir / f"cmd_{idx}.stdout.txt"
        stderr_file = evidence_dir / f"cmd_{idx}.stderr.txt"
        write_text_utf8(stdout_file, stdout)
        write_text_utf8(stderr_file, stderr)

        passed = exit_code == 0 and not timed_out
        if not passed:
            all_commands_passed = False
        cmd_results.append(
            {
                "index": idx,
                "command": cmd_str,
                "exit_code": exit_code,
                "passed": passed,
                "timed_out": timed_out,
                "duration_sec": round(elapsed, 2),
                "stdout_file": str(stdout_file),
                "stderr_file": str(stderr_file),
                "stdout_tail": stdout[-3000:],
                "stderr_tail": stderr[-3000:],
            }
        )

    evidence = {
        "timestamp": utc_now_iso(),
        "request_hash": hash_info,
        "base_commit": base_commit,
        "head_commit": head_commit,
        "worktree_clean": not dirty["all"],
        "dirty_files": dirty["all"],
        "changed_files": changed_files,
        "diff_file": str(evidence_dir / "milestone.diff"),
        "diff_char_count": len(diff_text),
        "diff_scan": diff_scan,
        "commands": cmd_results,
        "all_commands_passed": all_commands_passed,
        "hard_gate_passed": all_commands_passed and not diff_scan["integrity_red_line"] and not dirty["all"],
    }
    write_json(evidence_dir / "evidence.json", evidence)
    return evidence


# ---------------------------------------------------------------------------
# Gate Aggregation & Circuit-Breaker Engine (Q15=A, Q19=A)
# ---------------------------------------------------------------------------


def extract_issues(
    critic: Dict[str, Any],
    challenger: Dict[str, Any],
    auditor: Dict[str, Any],
    evidence: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Split all findings into (blocking_issues, non_blocking_issues)."""
    blocking: List[Dict[str, Any]] = []
    non_blocking: List[Dict[str, Any]] = []

    # 1. Hard Python evidence failures are ALWAYS blocker
    if not evidence.get("worktree_clean", True):
        blocking.append(
            {
                "source": "python_evidence",
                "severity": "blocker",
                "title": "Worktree has uncommitted dirty files at audit time",
                "files": evidence.get("dirty_files", []),
                "detail": "All changes must be cleanly committed per track before verification.",
            }
        )
    diff_scan = evidence.get("diff_scan", {})
    if diff_scan.get("forbidden_hits"):
        blocking.append(
            {
                "source": "python_evidence",
                "severity": "blocker",
                "title": "Forbidden path modified",
                "files": diff_scan["forbidden_hits"],
                "detail": f"Forbidden paths touched: {diff_scan['forbidden_hits']}",
                "integrity_violation": True,
            }
        )
    if diff_scan.get("skip_hits"):
        blocking.append(
            {
                "source": "python_evidence",
                "severity": "blocker",
                "title": "Skipped/disabled test pattern added in diff",
                "files": sorted({h["file"] for h in diff_scan["skip_hits"] if h.get("file")}),
                "detail": json.dumps(diff_scan["skip_hits"], ensure_ascii=False),
                "integrity_violation": True,
            }
        )
    for cmd in evidence.get("commands", []):
        if not cmd.get("passed"):
            blocking.append(
                {
                    "source": "python_evidence",
                    "severity": "blocker",
                    "title": f"Verification command failed (exit {cmd['exit_code']}): {cmd['command']}",
                    "files": [],
                    "detail": (cmd.get("stderr_tail") or cmd.get("stdout_tail") or "")[-1500:],
                    "command": cmd["command"],
                    "exit_code": cmd["exit_code"],
                }
            )

    # 2. Critic, Challenger, Auditor LLM findings
    for source_name, report in (("critic", critic), ("challenger", challenger), ("auditor", auditor)):
        for item in report.get("findings") or []:
            sev = str(item.get("severity", "major")).lower()
            entry = {
                "source": source_name,
                "severity": sev,
                "title": item.get("title", "Untitled finding"),
                "files": item.get("files") or [],
                "detail": item.get("detail", ""),
                "repro_command": item.get("repro_command", ""),
                "probe_file": item.get("probe_file", ""),
                "regression_test_needed": bool(item.get("regression_test_needed", source_name == "challenger")),
            }
            if source_name == "auditor" and (report.get("integrity_violation") or item.get("integrity_violation")):
                entry["severity"] = "blocker"
                entry["integrity_violation"] = True
                blocking.append(entry)
            elif sev in BLOCKING_SEVERITIES:
                blocking.append(entry)
            else:
                non_blocking.append(entry)

        # Safety net: if a role voted FAIL without emitting a blocking finding
        if str(report.get("verdict", "")).upper() != "PASS":
            has_block_from_source = any(b["source"] == source_name for b in blocking)
            if not has_block_from_source:
                blocking.append(
                    {
                        "source": source_name,
                        "severity": "major",
                        "title": f"{source_name} returned FAIL: {report.get('summary', 'no summary')}",
                        "files": [],
                        "detail": report.get("summary", ""),
                        "integrity_violation": bool(report.get("integrity_violation", False)),
                    }
                )

    return blocking, non_blocking


def compute_failure_signature(blocking_issues: Sequence[Dict[str, Any]]) -> str:
    """Compute a stable signature to detect stuck loops across consecutive rounds."""
    tokens: List[str] = []
    for item in blocking_issues:
        src = str(item.get("source", "")).lower()
        sev = str(item.get("severity", "")).lower()
        cmd = str(item.get("command", "")).strip()
        files = ",".join(sorted(normalize_rel_path(str(f)) for f in (item.get("files") or [])))
        title_norm = re.sub(r"\d+", "#", str(item.get("title", "")).strip().lower())[:120]
        tokens.append(f"{src}|{sev}|{cmd}|{files}|{title_norm}")
    canonical = "\n".join(sorted(set(tokens)))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def evaluate_gate_decision(
    *,
    round_num: int,
    max_fix_rounds: int,
    prev_failure_signature: Optional[str],
    critic: Dict[str, Any],
    challenger: Dict[str, Any],
    auditor: Dict[str, Any],
    evidence: Dict[str, Any],
) -> Dict[str, Any]:
    """Determine PASS / RETRY / ESCALATE deterministically."""
    blocking, non_blocking = extract_issues(critic, challenger, auditor, evidence)

    integrity_violation = (
        bool(evidence.get("diff_scan", {}).get("integrity_red_line"))
        or bool(auditor.get("integrity_violation"))
        or any(b.get("integrity_violation") for b in blocking)
    )
    ambiguity_sources = [
        name
        for name, rep in (("critic", critic), ("challenger", challenger), ("auditor", auditor))
        if rep.get("requirement_ambiguity")
    ]

    if not blocking and not integrity_violation and not ambiguity_sources:
        return {
            "action": "PASS",
            "reason": "all_gates_passed",
            "failure_signature": None,
            "blocking_issues": [],
            "non_blocking_issues": non_blocking,
        }

    sig = compute_failure_signature(blocking)

    if integrity_violation:
        return {
            "action": "ESCALATE",
            "reason": "integrity_violation",
            "failure_signature": sig,
            "blocking_issues": blocking,
            "non_blocking_issues": non_blocking,
        }
    if ambiguity_sources:
        return {
            "action": "ESCALATE",
            "reason": f"requirement_ambiguity:{','.join(ambiguity_sources)}",
            "failure_signature": sig,
            "blocking_issues": blocking,
            "non_blocking_issues": non_blocking,
        }
    if prev_failure_signature and sig == prev_failure_signature:
        return {
            "action": "ESCALATE",
            "reason": "repeated_failure_signature",
            "failure_signature": sig,
            "blocking_issues": blocking,
            "non_blocking_issues": non_blocking,
        }
    if round_num > max_fix_rounds:
        return {
            "action": "ESCALATE",
            "reason": "max_fix_rounds_exceeded",
            "failure_signature": sig,
            "blocking_issues": blocking,
            "non_blocking_issues": non_blocking,
        }
    return {
        "action": "RETRY",
        "reason": "fixable_blocking_issues",
        "failure_signature": sig,
        "blocking_issues": blocking,
        "non_blocking_issues": non_blocking,
    }


# ---------------------------------------------------------------------------
# Delivery, merge-guide & explicit cleanup (Q17=A)
# ---------------------------------------------------------------------------


def build_merge_guide(run_dir: Path) -> str:
    state = load_state(run_dir)
    repo = state["repo_root"]
    base = state["base_branch"]
    branch = state["task_branch"]
    wt = state["worktree_path"]
    return (
        f"## Review & Merge Guide (Manual — Engine Never Auto-Merges)\n\n"
        f"- **Task Branch**: `{branch}`\n"
        f"- **Base Branch**: `{base}`\n"
        f"- **Worktree**: `{wt}`\n\n"
        f"```powershell\n"
        f"# 1. Inspect full diff against {base}\n"
        f"git -C \"{repo}\" log --oneline {base}..{branch}\n"
        f"git -C \"{repo}\" diff --stat {base}..{branch}\n\n"
        f"# 2. When satisfied, merge into {base} (choose regular or squash)\n"
        f"git -C \"{repo}\" checkout {base}\n"
        f"git -C \"{repo}\" merge --no-ff {branch}\n"
        f"# (or: git -C \"{repo}\" merge --squash {branch})\n\n"
        f"# 3. Clean up worktree explicitly (optional: add --delete-branch)\n"
        f"python \"{Path(__file__).resolve().parent / 'tw_cli.py'}\" cleanup --run-dir \"{run_dir}\"\n"
        f"```\n"
    )


def cleanup_worktree(
    run_dir: Path,
    *,
    delete_branch: bool = False,
    force: bool = False,
) -> Dict[str, Any]:
    state = load_state(run_dir)
    repo_root = Path(state["repo_root"])
    wt = Path(state["worktree_path"])
    branch = state["task_branch"]
    removed_wt = False
    if wt.exists():
        args = ["worktree", "remove"]
        if force:
            args.append("--force")
        args.append(str(wt))
        git(repo_root, *args)
        removed_wt = True
    deleted_branch = False
    if delete_branch:
        flag = "-D" if force else "-d"
        git(repo_root, "branch", flag, branch)
        deleted_branch = True
    state["worktree_removed"] = True
    save_state(run_dir, state)
    return {
        "worktree_removed": removed_wt,
        "branch_deleted": deleted_branch,
        "run_dir_preserved": str(run_dir),
    }


def load_prompt_template(skill_dir: Path, name: str) -> str:
    p = skill_dir / "prompts" / f"{name}.md"
    if not p.exists():
        raise EngineError(f"Prompt template not found: {p}")
    return p.read_text(encoding="utf-8")


def integrity_mode_rules(mode: str) -> str:
    if mode == "benchmark":
        return (
            "INTEGRITY MODE: `benchmark` (STRICTEST)\n"
            "- Forbidden: fabricated outputs, facade/stub implementations, skipped/deleted/weakened tests, "
            "mocking core logic under test, copying external open-source core algorithms, delegating core "
            "logic to external tools/CLIs, reading hidden test cases to hardcode answers, OR using third-party "
            "libraries beyond the language standard library (unless explicitly exempted in REQUEST.md)."
        )
    if mode == "demo":
        return (
            "INTEGRITY MODE: `demo` (MODERATE-STRICT)\n"
            "- Forbidden: fabricated outputs, facade/stub implementations, skipped/deleted/weakened tests, "
            "mocking core logic under test, copying core logic from external open-source implementations, "
            "delegating core work to external tools/CLIs, or reverse-engineering test source to hardcode answers."
        )
    return (
        "INTEGRITY MODE: `development` (DEFAULT)\n"
        "- Forbidden: fabricated outputs, facade/stub implementations, skipped/deleted/weakened tests, "
        "mocking core logic under test, or touching forbidden paths.\n"
        "- Allowed: normal project dependencies, frameworks, and idiomatic code reuse."
    )
