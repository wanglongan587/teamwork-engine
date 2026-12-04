"""Antigravity `run_workflow` shim for Single-Milestone Fresh Successor execution.

Delegates all orchestration logic to the unified `tw_engine.run_milestone` module.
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

result = await tw_engine.run_milestone(
    runtime=runtime,
    run_dir=run_dir,
    milestone_id=milestone_id,
    skill_dir=skill_dir,
    resume=resume,
    user_guidance=user_guidance,
)
print(json.dumps(result, ensure_ascii=False, indent=2))
