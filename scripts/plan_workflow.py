"""Antigravity `run_workflow` shim for Phase 1.5 (Explorer + Planner -> PLAN.md).

Delegates all orchestration logic to the unified `tw_engine.run_plan` module.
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

scripts_dir = skill_dir / "scripts"
for _mod in ("tw_core", "tw_backends", "tw_engine"):
    _spec = importlib.util.spec_from_file_location(_mod, str(scripts_dir / f"{_mod}.py"))
    _m = importlib.util.module_from_spec(_spec)
    sys.modules[_mod] = _m
    _spec.loader.exec_module(_m)

tw_backends = sys.modules["tw_backends"]
tw_engine = sys.modules["tw_engine"]

runtime = tw_backends.AntigravityWorkflowAdapter(
    agent_fn=agent,
    parallel_fn=parallel,
    phase_fn=phase,
    log_fn=log,
)

result = await tw_engine.run_plan(
    runtime=runtime,
    run_dir=run_dir,
    skill_dir=skill_dir,
    user_notes=user_notes,
)
print(json.dumps(result, ensure_ascii=False, indent=2))
