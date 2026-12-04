"""Deterministic unit & integration test suite for teamwork-engine."""

from __future__ import annotations

import ast
import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import tw_backends  # noqa: E402
import tw_core  # noqa: E402
import tw_engine  # noqa: E402

SAMPLE_REQUEST = """# Request — 中文示例任务

## 1. Goals & Non-Goals

### Goals
- 实现安全除法函数与命令行入口

### Non-Goals
- 不做图形界面

## 2. Requirements

- **REQ-1**: 支持整数与浮点除法，除零时抛出 `ValueError("除数不能为零")`。

## 3. Verification Commands

- `python -m unittest discover -s tests -q`

## 4. Integrity Mode

- **Mode**: `development`

## 5. Forbidden Paths & Constraints

### Forbidden Paths
- `prod/**`
"""


def _make_temp_git_repo(base: Path) -> Path:
    repo = base / "demo-repo"
    repo.mkdir(parents=True, exist_ok=True)
    tw_core.git(repo, "init", "-b", "main")
    tw_core.git(repo, "config", "user.name", "Test User")
    tw_core.git(repo, "config", "user.email", "test@example.com")
    (repo / "src").mkdir()
    (repo / "tests").mkdir()
    (repo / "prod").mkdir()
    tw_core.write_text_utf8(repo / "src" / "math_ops.py", "def add(a, b):\n    return a + b\n")
    tw_core.write_text_utf8(
        repo / "tests" / "test_math_ops.py",
        "import unittest\nfrom src.math_ops import add\n\n"
        "class TestMath(unittest.TestCase):\n"
        "    def test_add(self):\n"
        "        self.assertEqual(add(1, 2), 3)\n",
    )
    tw_core.write_text_utf8(repo / "prod" / "secrets.yaml", "key: prod-only\n")
    tw_core.write_text_utf8(repo / ".env.local", "APP_ENV=dev\n")
    tw_core.git(repo, "add", "src", "tests", "prod")
    tw_core.git(repo, "commit", "-m", "initial commit")
    return repo


class TeamworkCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="tw_engine_test_")
        self.tmp_path = Path(self._tmp.name)
        self.runs_dir = self.tmp_path / "runs"
        self.repo = _make_temp_git_repo(self.tmp_path)

    def tearDown(self) -> None:
        # Clean up any created git worktrees before removing temp directory
        try:
            proc = tw_core.git(self.repo, "worktree", "list", "--porcelain", check=False)
            for line in proc.stdout.splitlines():
                if line.startswith("worktree "):
                    wt = Path(line[9:].strip())
                    if wt.resolve() != self.repo.resolve() and wt.exists():
                        tw_core.git(self.repo, "worktree", "remove", "--force", str(wt), check=False)
        except Exception:
            pass
        self._tmp.cleanup()

    def test_init_freeze_hash_lock_and_amend(self) -> None:
        init_res = tw_core.init_run(self.repo, "安全除法任务", runs_dir=str(self.runs_dir))
        run_dir = Path(init_res["state"]["run_dir"])
        self.assertEqual(init_res["bootstrap_detection"]["env_files"], [".env.local"])

        # Invalid freeze (missing section) fails deterministically
        with self.assertRaises(tw_core.EngineError):
            tw_core.freeze_request(
                run_dir,
                "# Incomplete",
                verification_commands=["python -m unittest"],
            )

        # Valid freeze creates isolated worktree + copies .env.local + locks SHA-256
        freeze_res = tw_core.freeze_request(
            run_dir,
            SAMPLE_REQUEST,
            integrity_mode="development",
            verification_commands=["python -m unittest discover -s tests -q"],
            forbidden_paths=["prod/**"],
            bootstrap_cmd="python -c \"print('bootstrapped 中文 ok')\"",
            copy_env_files=[".env.local"],
        )
        wt = Path(freeze_res["worktree_path"])
        self.assertTrue(wt.is_dir())
        self.assertTrue((wt / ".env.local").is_file())
        self.assertEqual(tw_core.verify_request_hash(run_dir)["version"], 1)

        # Tampering REQUEST.md triggers IntegrityViolationError
        req_file = run_dir / "REQUEST.md"
        req_file.write_text(req_file.read_text(encoding="utf-8") + "\n<!-- tampered -->\n", encoding="utf-8")
        with self.assertRaises(tw_core.IntegrityViolationError):
            tw_core.verify_request_hash(run_dir)

        # Restore and execute official amend workflow
        tw_core.write_text_utf8(req_file, SAMPLE_REQUEST)
        amend_rec = tw_core.amend_request(
            run_dir,
            SAMPLE_REQUEST + "\n- **REQ-2**: 保留两位小数选项\n",
            reason="用户补充精度选项",
            affected_milestones=["M1"],
        )
        self.assertEqual(amend_rec["to_version"], 2)
        self.assertTrue((run_dir / "REQUEST.v1.md").is_file())
        self.assertEqual(tw_core.verify_request_hash(run_dir)["version"], 2)
        self.assertIn("REQUEST AMENDED", (run_dir / "PROGRESS.md").read_text(encoding="utf-8"))

    def test_track_ownership_validation_and_scope_revert(self) -> None:
        init_res = tw_core.init_run(self.repo, "scope-test", runs_dir=str(self.runs_dir))
        run_dir = Path(init_res["state"]["run_dir"])
        freeze_res = tw_core.freeze_request(
            run_dir,
            SAMPLE_REQUEST,
            verification_commands=["python -m unittest discover -s tests -q"],
            forbidden_paths=["prod/**"],
        )
        wt = Path(freeze_res["worktree_path"])

        # Ownership validator catches overlaps & forbidden paths
        bad_tracks = [
            {"id": "T1", "owned_files": ["src/math_ops.py", "prod/secrets.yaml"]},
            {"id": "T2", "owned_files": ["src/math_ops.py"]},
        ]
        val = tw_core.validate_track_ownership(bad_tracks, ["prod/**"])
        self.assertFalse(val["ok"])
        self.assertEqual(len(val["errors"]), 2)

        # Simulate Worker editing owned + out-of-scope tracked + out-of-scope untracked
        tw_core.write_text_utf8(wt / "src" / "math_ops.py", "def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n")
        tw_core.write_text_utf8(wt / "tests" / "test_math_ops.py", "# out of scope edit\n")
        tw_core.write_text_utf8(wt / "stray_debug.py", "print('oops')\n")

        scope = tw_core.check_track_scope(wt, ["src/math_ops.py"], ["prod/**"])
        self.assertFalse(scope["ok"])
        self.assertEqual(scope["allowed_files"], ["src/math_ops.py"])
        self.assertEqual(scope["out_of_scope_files"], ["stray_debug.py", "tests/test_math_ops.py"])
        self.assertEqual(scope["forbidden_hits"], [])

        # Revert ONLY out-of-scope files; allowed edit stays intact
        tw_core.revert_specific_files(wt, scope["out_of_scope_files"])
        after = tw_core.check_track_scope(wt, ["src/math_ops.py"], ["prod/**"])
        self.assertTrue(after["ok"])
        self.assertEqual(after["allowed_files"], ["src/math_ops.py"])
        self.assertFalse((wt / "stray_debug.py").exists())

        # Touching forbidden path is detected
        tw_core.write_text_utf8(wt / "prod" / "secrets.yaml", "hacked: true\n")
        forb_scope = tw_core.check_track_scope(wt, ["src/math_ops.py"], ["prod/**"])
        self.assertEqual(forb_scope["forbidden_hits"], ["prod/secrets.yaml"])

    def test_readonly_assertion_and_auto_revert(self) -> None:
        init_res = tw_core.init_run(self.repo, "ro-test", runs_dir=str(self.runs_dir))
        run_dir = Path(init_res["state"]["run_dir"])
        freeze_res = tw_core.freeze_request(
            run_dir,
            SAMPLE_REQUEST,
            verification_commands=["python -m unittest discover -s tests -q"],
        )
        wt = Path(freeze_res["worktree_path"])
        before = tw_core.snapshot_worktree(wt)

        # Simulate misbehaving Challenger leaving a probe inside worktree
        tw_core.write_text_utf8(wt / "probe_leaked.py", "assert True\n")
        tw_core.write_text_utf8(wt / "src" / "math_ops.py", "# mutated\n")

        res = tw_core.assert_readonly_unchanged(wt, before, role_name="challenger", auto_revert=True)
        self.assertFalse(res["clean"])
        self.assertTrue(res["reverted"])
        self.assertFalse((wt / "probe_leaked.py").exists())
        self.assertEqual(tw_core.list_dirty_files(wt)["all"], [])

    def test_deterministic_evidence_and_diff_integrity_scanner(self) -> None:
        init_res = tw_core.init_run(self.repo, "evidence-test", runs_dir=str(self.runs_dir))
        run_dir = Path(init_res["state"]["run_dir"])
        freeze_res = tw_core.freeze_request(
            run_dir,
            SAMPLE_REQUEST,
            verification_commands=["python -m unittest discover -s tests -q"],
            forbidden_paths=["prod/**"],
        )
        wt = Path(freeze_res["worktree_path"])
        base = tw_core.git_head(wt)

        # Commit a sneaky skipped test in test_math_ops.py
        tw_core.write_text_utf8(
            wt / "tests" / "test_math_ops.py",
            "import unittest\nfrom src.math_ops import add\n\n"
            "class TestMath(unittest.TestCase):\n"
            "    @unittest.skip('cheating')\n"
            "    def test_add(self):\n"
            "        pass\n",
        )
        tw_core.commit_track(wt, "tw(M1/T1): sneaky skip")

        ev = tw_core.collect_deterministic_evidence(
            run_dir=run_dir,
            worktree=wt,
            base_commit=base,
            commands=["python -m unittest discover -s tests -q"],
            evidence_dir=run_dir / "artifacts" / "M1" / "round-1" / "evidence",
        )
        # Command exited 0, YET hard_gate_passed MUST BE FALSE due to skip red line!
        self.assertTrue(ev["all_commands_passed"])
        self.assertTrue(ev["diff_scan"]["integrity_red_line"])
        self.assertTrue(ev["diff_scan"]["skip_hits"])
        self.assertTrue(ev["diff_scan"]["removed_assertion_warnings"])
        self.assertFalse(ev["hard_gate_passed"])

    def test_gate_decision_and_circuit_breakers(self) -> None:
        clean_ev = {"worktree_clean": True, "diff_scan": {"integrity_red_line": False}, "commands": [{"command": "pytest", "exit_code": 0, "passed": True}]}
        pass_rep = {"verdict": "PASS", "findings": [], "requirement_ambiguity": False}
        minor_critic = {
            "verdict": "PASS",
            "findings": [{"severity": "minor", "title": "Rename variable", "files": ["a.py"], "detail": "style"}],
            "requirement_ambiguity": False,
        }
        aud_pass = {"verdict": "PASS", "integrity_violation": False, "findings": [], "requirement_ambiguity": False}

        # 1. Minor/nit only -> PASS + logged non-blocking
        d1 = tw_core.evaluate_gate_decision(
            round_num=1, max_fix_rounds=3, prev_failure_signature=None,
            critic=minor_critic, challenger=pass_rep, auditor=aud_pass, evidence=clean_ev,
        )
        self.assertEqual(d1["action"], "PASS")
        self.assertEqual(len(d1["non_blocking_issues"]), 1)

        # 2. Major bug round 1 -> RETRY
        major_chal = {
            "verdict": "FAIL",
            "findings": [{"severity": "major", "title": "ZeroDivisionError not wrapped", "files": ["src/math_ops.py"], "detail": "raises ZeroDivisionError"}],
            "requirement_ambiguity": False,
        }
        d2 = tw_core.evaluate_gate_decision(
            round_num=1, max_fix_rounds=3, prev_failure_signature=None,
            critic=pass_rep, challenger=major_chal, auditor=aud_pass, evidence=clean_ev,
        )
        self.assertEqual(d2["action"], "RETRY")
        self.assertIsNotNone(d2["failure_signature"])

        # 3. Identical failure signature in round 2 -> immediate ESCALATE (circuit breaker!)
        d3 = tw_core.evaluate_gate_decision(
            round_num=2, max_fix_rounds=3, prev_failure_signature=d2["failure_signature"],
            critic=pass_rep, challenger=major_chal, auditor=aud_pass, evidence=clean_ev,
        )
        self.assertEqual(d3["action"], "ESCALATE")
        self.assertEqual(d3["reason"], "repeated_failure_signature")

        # 4. Integrity violation -> immediate ESCALATE even on round 1
        aud_cheat = {
            "verdict": "FAIL", "integrity_violation": True,
            "findings": [{"severity": "blocker", "title": "Facade stub", "files": ["src/math_ops.py"], "detail": "hardcoded"}],
            "requirement_ambiguity": False,
        }
        d4 = tw_core.evaluate_gate_decision(
            round_num=1, max_fix_rounds=3, prev_failure_signature=None,
            critic=pass_rep, challenger=pass_rep, auditor=aud_cheat, evidence=clean_ev,
        )
        self.assertEqual(d4["action"], "ESCALATE")
        self.assertEqual(d4["reason"], "integrity_violation")

        # 5. Max fix rounds exceeded -> ESCALATE
        d5 = tw_core.evaluate_gate_decision(
            round_num=4, max_fix_rounds=3, prev_failure_signature="different-sig",
            critic=pass_rep, challenger=major_chal, auditor=aud_pass, evidence=clean_ev,
        )
        self.assertEqual(d5["action"], "ESCALATE")
        self.assertEqual(d5["reason"], "max_fix_rounds_exceeded")

    def test_cli_end_to_end_and_workflow_script_syntax(self) -> None:
        cli = str(SCRIPTS_DIR / "tw_cli.py")
        req_draft = self.tmp_path / "draft.md"
        tw_core.write_text_utf8(req_draft, SAMPLE_REQUEST)

        r_init = subprocess.run(
            [sys.executable, cli, "init", "--repo", str(self.repo), "--task-name", "cli-smoke", "--runs-dir", str(self.runs_dir)],
            capture_output=True, text=True, encoding="utf-8", check=True,
        )
        run_dir = json.loads(r_init.stdout)["state"]["run_dir"]

        subprocess.run(
            [
                sys.executable, cli, "freeze",
                "--run-dir", run_dir,
                "--request-file", str(req_draft),
                "--verify-cmd", "python -m unittest discover -s tests -q",
                "--forbidden", "prod/**",
            ],
            capture_output=True, text=True, encoding="utf-8", check=True,
        )
        r_status = subprocess.run(
            [sys.executable, cli, "status", "--run-dir", run_dir],
            capture_output=True, text=True, encoding="utf-8", check=True,
        )
        status_json = json.loads(r_status.stdout)
        self.assertTrue(status_json["request_hash_ok"])
        self.assertEqual(status_json["status"], "frozen")

        r_mg = subprocess.run(
            [sys.executable, cli, "merge-guide", "--run-dir", run_dir],
            capture_output=True, text=True, encoding="utf-8", check=True,
        )
        self.assertIn("merge --no-ff", r_mg.stdout)

        r_cl = subprocess.run(
            [sys.executable, cli, "cleanup", "--run-dir", run_dir, "--delete-branch", "--force"],
            capture_output=True, text=True, encoding="utf-8", check=True,
        )
        cl_json = json.loads(r_cl.stdout)
        self.assertTrue(cl_json["worktree_removed"])
        self.assertTrue(cl_json["branch_deleted"])

        # Verify all 3 run_workflow scripts compile cleanly with top-level await enabled
        for wf_name in ("plan_workflow.py", "milestone_workflow.py", "final_audit_workflow.py"):
            wf_path = SCRIPTS_DIR / wf_name
            src = wf_path.read_text(encoding="utf-8")
            compile(src, str(wf_path), "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)

    def test_strict_schema_normalizer_and_json_extractor(self) -> None:
        for schema in (
            tw_engine.PLAN_EXPLORE_SCHEMA,
            tw_engine.PLAN_SCHEMA,
            tw_engine.MS_EXPLORE_SCHEMA,
            tw_engine.TRACKS_SCHEMA,
            tw_engine.WORKER_SCHEMA,
            tw_engine.REVIEW_SCHEMA,
            tw_engine.AUDITOR_SCHEMA,
            tw_engine.FINAL_AUDIT_SCHEMA,
        ):
            norm = tw_backends.normalize_strict_schema(schema)
            self.assertIs(norm["additionalProperties"], False)
            self.assertEqual(set(norm["required"]), set(norm["properties"].keys()))

        parsed = tw_backends.extract_json_object('Here is the result:\n```json\n{"ok": true, "msg": "中文"}\n```')
        self.assertEqual(parsed, {"ok": True, "msg": "中文"})

    def test_unified_engine_full_lifecycle_with_fix_loop(self) -> None:
        """Exercise tw_engine.run_plan -> run_milestone (with R1 FAIL -> Fix -> R2 PASS) -> run_final_audit."""
        init_res = tw_core.init_run(self.repo, "unified-engine-test", runs_dir=str(self.runs_dir))
        run_dir = Path(init_res["state"]["run_dir"])
        freeze_res = tw_core.freeze_request(
            run_dir,
            SAMPLE_REQUEST,
            verification_commands=["python -m unittest discover -s tests -q"],
            forbidden_paths=["prod/**"],
        )
        wt = Path(freeze_res["worktree_path"])

        class MockAdapter(tw_backends.RuntimeAdapter):
            backend_name = "mock"

            def __init__(self) -> None:
                self.calls: list[str] = []
                self.challenger_round = 0

            def phase(self, name: str) -> None:
                pass

            def log(self, message: str) -> None:
                pass

            async def run_agent(self, *, prompt, schema, role, role_key, model, cwd, mode="readonly", extra_dirs=()):
                self.calls.append(f"{role_key}:{role}")
                if role == "Phase 1.5 Explorer":
                    return {
                        "repo_overview": "tiny python repo",
                        "relevant_files": [{"path": "src/math_ops.py", "purpose": "math ops"}],
                        "existing_test_conventions": "unittest",
                        "risks_and_constraints": [],
                        "requirement_ambiguity": False,
                        "ambiguity_detail": "",
                    }
                if role == "Phase 1.5 Planner":
                    return {
                        "title": "Safe division",
                        "summary": "Add safe_div",
                        "milestones": [
                            {
                                "id": "M1",
                                "title": "Implement safe_div",
                                "goal": "Add safe_div and tests",
                                "depends_on": [],
                                "target_areas": ["src/math_ops.py", "tests/test_math_ops.py"],
                                "acceptance_criteria": ["safe_div works and raises ValueError on zero"],
                                "verification_commands": ["python -m unittest discover -s tests -q"],
                            }
                        ],
                        "risks": [],
                        "requirement_ambiguity": False,
                        "ambiguity_detail": "",
                    }
                if role_key == "explorer":
                    return {
                        "summary": "inspected",
                        "files_inspected": [{"path": "src/math_ops.py", "notes": "has add"}],
                        "interfaces_and_contracts": ["add(a, b)"],
                        "test_notes": "unittest",
                        "requirement_ambiguity": False,
                        "ambiguity_detail": "",
                    }
                if role_key == "orchestrator":
                    return {
                        "strategy": "1 track",
                        "tracks": [
                            {
                                "id": "T1",
                                "title": "Add safe_div and tests",
                                "goal": "Implement safe_div",
                                "owned_files": ["src/math_ops.py", "tests/test_math_ops.py"],
                                "instructions": "implement safe_div",
                                "test_expectations": "add unittest",
                            }
                        ],
                        "requirement_ambiguity": False,
                        "ambiguity_detail": "",
                    }
                if role_key == "worker" and "Fix Worker" not in role:
                    # First attempt writes a buggy safe_div (doesn't check b == 0)
                    tw_core.write_text_utf8(
                        wt / "src" / "math_ops.py",
                        "def add(a, b):\n    return a + b\n\ndef safe_div(a, b):\n    return a / b\n",
                    )
                    return {
                        "status": "completed",
                        "summary": "implemented initial safe_div",
                        "files_changed": ["src/math_ops.py"],
                        "local_checks_run": ["python -m unittest discover -s tests -q"],
                        "scope_expansion_request": [],
                        "requirement_ambiguity": False,
                        "ambiguity_detail": "",
                    }
                if role_key == "worker" and "Fix Worker" in role:
                    # Fix round fixes zero check + adds regression test
                    tw_core.write_text_utf8(
                        wt / "src" / "math_ops.py",
                        "def add(a, b):\n    return a + b\n\ndef safe_div(a, b):\n    if b == 0:\n        raise ValueError('除数不能为零')\n    return a / b\n",
                    )
                    tw_core.write_text_utf8(
                        wt / "tests" / "test_math_ops.py",
                        "import unittest\nfrom src.math_ops import add, safe_div\n\n"
                        "class TestMath(unittest.TestCase):\n"
                        "    def test_add(self):\n"
                        "        self.assertEqual(add(1, 2), 3)\n"
                        "    def test_safe_div_zero(self):\n"
                        "        with self.assertRaises(ValueError):\n"
                        "            safe_div(1, 0)\n",
                    )
                    return {
                        "status": "completed",
                        "summary": "fixed zero division and added regression test",
                        "files_changed": ["src/math_ops.py", "tests/test_math_ops.py"],
                        "local_checks_run": ["python -m unittest discover -s tests -q"],
                        "scope_expansion_request": [],
                        "requirement_ambiguity": False,
                        "ambiguity_detail": "",
                    }
                if role_key == "challenger":
                    self.challenger_round += 1
                    if self.challenger_round == 1:
                        return {
                            "verdict": "FAIL",
                            "summary": "ZeroDivisionError leaked",
                            "findings": [
                                {
                                    "severity": "major",
                                    "title": "ZeroDivisionError not converted to ValueError",
                                    "files": ["src/math_ops.py"],
                                    "detail": "safe_div(1, 0) raised ZeroDivisionError instead of ValueError",
                                    "repro_command": "python -c 'from src.math_ops import safe_div; safe_div(1, 0)'",
                                    "probe_file": "probe.py",
                                    "regression_test_needed": True,
                                    "integrity_violation": False,
                                }
                            ],
                            "probes_executed": ["probe.py"],
                            "requirement_ambiguity": False,
                            "ambiguity_detail": "",
                        }
                    return {
                        "verdict": "PASS",
                        "summary": "All probes passed",
                        "findings": [],
                        "probes_executed": ["probe2.py"],
                        "requirement_ambiguity": False,
                        "ambiguity_detail": "",
                    }
                if role_key == "critic":
                    return {
                        "verdict": "PASS",
                        "summary": "clean",
                        "findings": [],
                        "probes_executed": [],
                        "requirement_ambiguity": False,
                        "ambiguity_detail": "",
                    }
                if role_key == "auditor":
                    return {
                        "verdict": "PASS",
                        "integrity_violation": False,
                        "summary": "honest",
                        "findings": [],
                        "requirement_ambiguity": False,
                        "ambiguity_detail": "",
                    }
                if role_key == "success_auditor":
                    return {
                        "verdict": "PASS",
                        "integrity_violation": False,
                        "executive_summary": "All requirements satisfied.",
                        "requirement_matrix": [
                            {"requirement": "REQ-1", "status": "SATISFIED", "evidence": "src/math_ops.py + test_safe_div_zero"}
                        ],
                        "blocking_gaps": [],
                    }
                raise AssertionError(f"Unexpected role call: {role_key} / {role}")

        adapter = MockAdapter()
        plan_out = asyncio.run(tw_engine.run_plan(runtime=adapter, run_dir=run_dir, skill_dir=SKILL_DIR))
        self.assertEqual(plan_out["status"], "PLAN_READY_FOR_APPROVAL")
        tw_core.approve_plan(run_dir)

        ms_out = asyncio.run(tw_engine.run_milestone(runtime=adapter, run_dir=run_dir, milestone_id="M1", skill_dir=SKILL_DIR))
        self.assertEqual(ms_out["status"], "MILESTONE_PASSED")
        self.assertEqual(ms_out["rounds_used"], 2)  # Proves R1 FAIL -> Fix Worker -> R2 PASS loop!

        fa_out = asyncio.run(tw_engine.run_final_audit(runtime=adapter, run_dir=run_dir, skill_dir=SKILL_DIR))
        self.assertEqual(fa_out["verdict"], "PASS")
        self.assertTrue(Path(fa_out["delivery_report"]).is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
