"""Cross-platform installer linking `teamwork-engine` into all detected local agent skill roots.

Uses directory junctions on Windows (no Administrator privileges needed) and symlinks on POSIX.
Targets (only created where the parent skills directory exists, unless --all is passed):
  - ~/.gemini/config/skills/teamwork-engine  (Antigravity)
  - ~/.claude/skills/teamwork-engine         (Claude Code)
  - ~/.codex/skills/teamwork-engine          (OpenAI Codex)
  - ~/.agents/skills/teamwork-engine         (Shared / Orca / cross-agent)
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

SKILL_ROOT = Path(__file__).resolve().parent.parent
SKILL_NAME = "teamwork-engine"

DEFAULT_TARGETS = (
    ("antigravity", Path.home() / ".gemini" / "config" / "skills"),
    ("claude", Path.home() / ".claude" / "skills"),
    ("codex", Path.home() / ".codex" / "skills"),
    ("agents", Path.home() / ".agents" / "skills"),
)


def _create_link(link_path: Path, target: Path) -> str:
    if os.name == "nt":
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(target)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            raise RuntimeError(f"mklink /J failed: {proc.stdout}\n{proc.stderr}")
        return "junction"
    os.symlink(str(target), str(link_path), target_is_directory=True)
    return "symlink"


def install_links(*, create_missing_parents: bool = False, dry_run: bool = False) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    src = SKILL_ROOT.resolve()

    for label, parent in DEFAULT_TARGETS:
        dest = parent / SKILL_NAME
        if dest.exists() or dest.is_symlink():
            try:
                resolved_dest = dest.resolve()
            except OSError:
                resolved_dest = None
            if resolved_dest == src:
                results.append({"agent": label, "path": str(dest), "action": "already_linked"})
            else:
                results.append(
                    {
                        "agent": label,
                        "path": str(dest),
                        "action": "skipped_existing_different",
                        "existing_target": str(resolved_dest),
                    }
                )
            continue

        if not parent.exists():
            if not create_missing_parents:
                results.append({"agent": label, "path": str(dest), "action": "skipped_agent_not_installed"})
                continue
            if not dry_run:
                parent.mkdir(parents=True, exist_ok=True)

        if dry_run:
            results.append({"agent": label, "path": str(dest), "action": "would_link", "target": str(src)})
        else:
            kind = _create_link(dest, src)
            results.append({"agent": label, "path": str(dest), "action": f"linked_{kind}", "target": str(src)})

    return results


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Link teamwork-engine skill into local agent skill directories")
    parser.add_argument("--all", action="store_true", help="Create missing parent skill directories too")
    parser.add_argument("--dry-run", action="store_true", help="Show planned actions without creating links")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    res = install_links(create_missing_parents=args.all, dry_run=args.dry_run)
    print(json.dumps({"source": str(SKILL_ROOT), "results": res}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
