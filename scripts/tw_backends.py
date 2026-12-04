"""Pluggable agent backend adapters for `teamwork-engine`.

Allows the exact same orchestration engine (`tw_engine.py`) to run on:
  - Antigravity native `run_workflow` (via `AntigravityWorkflowAdapter`)
  - Claude Code CLI (`claude -p --output-format json --json-schema ...`)
  - OpenAI Codex CLI (`codex exec --ephemeral --output-schema ... -o ... -`)
  - Antigravity headless CLI (`agy -p ...`, when installed on PATH)
  - Mixed per-role backends (`role_backends` in state.json) for cross-vendor adversarial verification

Uses Python standard library only (Python 3.10+).
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import tw_core  # noqa: E402


# ---------------------------------------------------------------------------
# Strict JSON Schema Normalizer & Response Parser
# ---------------------------------------------------------------------------


def normalize_strict_schema(schema: Dict[str, Any]) -> Dict[str, Any]:
    """Return a deep copy of `schema` satisfying OpenAI/Codex strict JSON Schema rules:
      - Every object has `"additionalProperties": False`
      - Every object's `"required"` includes all keys in `"properties"`
    """
    node = copy.deepcopy(schema)

    def _walk(obj: Any) -> Any:
        if not isinstance(obj, dict):
            return obj
        t = obj.get("type")
        if t == "object" or "properties" in obj:
            props = obj.get("properties")
            if isinstance(props, dict):
                for k, v in list(props.items()):
                    props[k] = _walk(v)
                obj["required"] = list(props.keys())
            obj["additionalProperties"] = False
        if t == "array" and isinstance(obj.get("items"), dict):
            obj["items"] = _walk(obj["items"])
        for comb in ("anyOf", "oneOf", "allOf"):
            if isinstance(obj.get(comb), list):
                obj[comb] = [_walk(x) for x in obj[comb]]
        return obj

    return _walk(node)


def extract_json_object(raw_text: str) -> Dict[str, Any]:
    """Parse a JSON object from raw model text, handling ```json fences if present."""
    text = raw_text.strip()
    if not text:
        raise tw_core.EngineError("Backend returned empty output; expected JSON object.")
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # Look for fenced JSON block
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fence_match:
        parsed = json.loads(fence_match.group(1))
        if isinstance(parsed, dict):
            return parsed

    # Fallback: outermost { ... }
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        parsed = json.loads(text[start : end + 1])
        if isinstance(parsed, dict):
            return parsed

    raise tw_core.EngineError(f"Failed to parse JSON object from backend output:\n{text[:1000]}")


def validate_required_fields(data: Dict[str, Any], schema: Dict[str, Any], role: str) -> Dict[str, Any]:
    if not isinstance(data, dict):
        raise tw_core.EngineError(f"Role '{role}' output must be a JSON object, got {type(data).__name__}.")
    missing = [k for k in (schema.get("required") or []) if k not in data]
    if missing:
        raise tw_core.EngineError(f"Role '{role}' output missing required field(s): {missing}")
    return data


def _clean_child_env(strip_keys: Sequence[str] = ()) -> Dict[str, str]:
    env = tw_core.utf8_env()
    for key in strip_keys:
        env.pop(key, None)
    return env


# ---------------------------------------------------------------------------
# Backend Detection
# ---------------------------------------------------------------------------


def detect_available_backends() -> Dict[str, Optional[str]]:
    return {
        "claude": shutil.which("claude"),
        "codex": shutil.which("codex"),
        "agy": shutil.which("agy"),
    }


def resolve_default_backend(requested: str = "auto") -> str:
    req = (requested or "auto").strip().lower()
    if req != "auto":
        return req
    avail = detect_available_backends()
    # Prefer matching the active host session if running inside one
    if os.environ.get("CLAUDECODE") and avail.get("claude"):
        return "claude"
    if (os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SANDBOX")) and avail.get("codex"):
        return "codex"
    for name in ("claude", "codex", "agy"):
        if avail.get(name):
            return name
    raise tw_core.EngineError(
        "No supported CLI agent backend found on PATH (checked: claude, codex, agy). "
        "Install Claude Code CLI (`claude`) or OpenAI Codex CLI (`codex`), or run inside Antigravity via `run_workflow`."
    )


# ---------------------------------------------------------------------------
# Base RuntimeAdapter Interface
# ---------------------------------------------------------------------------


class RuntimeAdapter:
    """Uniform async runtime contract shared by Antigravity `run_workflow` and standalone CLI backends."""

    backend_name: str = "base"

    def phase(self, name: str) -> None:
        print(f"\n=== [PHASE] {name} ===", file=sys.stderr, flush=True)

    def log(self, message: str) -> None:
        print(f"[teamwork] {message}", file=sys.stderr, flush=True)

    async def run_agent(
        self,
        *,
        prompt: str,
        schema: Dict[str, Any],
        role: str,
        role_key: str,
        model: str,
        cwd: Path,
        mode: str = "readonly",
        extra_dirs: Sequence[Path] = (),
    ) -> Dict[str, Any]:
        raise NotImplementedError

    async def run_parallel(
        self,
        items: Sequence[Any],
        fn: Callable[[Any], Awaitable[Any]],
    ) -> List[Any]:
        return list(await asyncio.gather(*(fn(item) for item in items)))


# ---------------------------------------------------------------------------
# 1. Antigravity Native `run_workflow` Adapter
# ---------------------------------------------------------------------------


class AntigravityWorkflowAdapter(RuntimeAdapter):
    """Wraps Antigravity's injected `run_workflow` globals (`agent`, `parallel`, `phase`, `log`)."""

    backend_name = "antigravity"

    def __init__(
        self,
        *,
        agent_fn: Any,
        parallel_fn: Any,
        phase_fn: Any,
        log_fn: Any,
    ) -> None:
        self._agent = agent_fn
        self._parallel = parallel_fn
        self._phase = phase_fn
        self._log = log_fn

    def phase(self, name: str) -> None:
        self._phase(name)

    def log(self, message: str) -> None:
        self._log(message)

    def make_agent_awaitable(
        self,
        *,
        prompt: str,
        schema: Dict[str, Any],
        role: str,
        model: str,
    ) -> Any:
        eff_model = model if model in tw_core.ANTIGRAVITY_MODELS else "inherit"
        return self._agent(
            prompt,
            schema=schema,
            role=role,
            type_name="self",
            workspace="inherit",
            model=eff_model,
        )

    async def run_agent(
        self,
        *,
        prompt: str,
        schema: Dict[str, Any],
        role: str,
        role_key: str,
        model: str,
        cwd: Path,
        mode: str = "readonly",
        extra_dirs: Sequence[Path] = (),
    ) -> Dict[str, Any]:
        return await self.make_agent_awaitable(prompt=prompt, schema=schema, role=role, model=model)

    async def run_parallel(
        self,
        items: Sequence[Any],
        fn: Callable[[Any], Awaitable[Any]],
    ) -> List[Any]:
        return list(await self._parallel(items, fn))


# ---------------------------------------------------------------------------
# 2. Claude Code CLI Adapter (`claude -p`)
# ---------------------------------------------------------------------------


class ClaudeCodeAdapter(RuntimeAdapter):
    backend_name = "claude"

    def __init__(self, *, binary: Optional[str] = None, timeout: int = 900) -> None:
        self.binary = binary or shutil.which("claude")
        if not self.binary:
            raise tw_core.EngineError("`claude` CLI not found on PATH.")
        self.timeout = timeout

    def _run_sync(
        self,
        *,
        prompt: str,
        schema: Dict[str, Any],
        role: str,
        model: str,
        cwd: Path,
        mode: str,
        extra_dirs: Sequence[Path],
    ) -> Dict[str, Any]:
        strict_schema = normalize_strict_schema(schema)
        cmd: List[str] = [
            self.binary,
            "-p",
            "--output-format",
            "json",
            "--json-schema",
            json.dumps(strict_schema, ensure_ascii=False, separators=(",", ":")),
            "--no-session-persistence",
            "--permission-mode",
            "bypassPermissions",
        ]
        if mode == "readonly":
            cmd.extend(["--disallowedTools", "Edit,Write,NotebookEdit"])
        if model and model not in ("inherit", "pro", "flash", "flash_lite"):
            cmd.extend(["--model", model])
        for d in extra_dirs:
            if d and Path(d).exists():
                cmd.extend(["--add-dir", str(Path(d).resolve())])

        # Strip CLAUDECODE so invoking claude -p from inside Claude Code never fails nested checks
        env = _clean_child_env(strip_keys=("CLAUDECODE",))
        proc = subprocess.run(
            cmd,
            input=prompt,
            cwd=str(cwd),
            text=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=self.timeout,
            env=env,
        )
        if proc.returncode != 0:
            raise tw_core.EngineError(
                f"claude backend failed for '{role}' (exit {proc.returncode}):\n"
                f"STDOUT: {proc.stdout[-1500:]}\nSTDERR: {proc.stderr[-1500:]}"
            )
        envelope = extract_json_object(proc.stdout)
        if envelope.get("is_error"):
            raise tw_core.EngineError(
                f"claude returned error for '{role}': {envelope.get('result') or envelope.get('subtype')}"
            )
        structured = envelope.get("structured_output")
        if isinstance(structured, dict):
            return validate_required_fields(structured, schema, role)
        result_text = envelope.get("result")
        if isinstance(result_text, str) and result_text.strip():
            return validate_required_fields(extract_json_object(result_text), schema, role)
        raise tw_core.EngineError(
            f"claude output for '{role}' lacked structured_output/result: {list(envelope.keys())}"
        )

    async def run_agent(
        self,
        *,
        prompt: str,
        schema: Dict[str, Any],
        role: str,
        role_key: str,
        model: str,
        cwd: Path,
        mode: str = "readonly",
        extra_dirs: Sequence[Path] = (),
    ) -> Dict[str, Any]:
        self.log(f"[claude] starting {role} (mode={mode})")
        res = await asyncio.to_thread(
            self._run_sync,
            prompt=prompt,
            schema=schema,
            role=role,
            model=model,
            cwd=cwd,
            mode=mode,
            extra_dirs=extra_dirs,
        )
        self.log(f"[claude] finished {role}")
        return res


# ---------------------------------------------------------------------------
# 3. OpenAI Codex CLI Adapter (`codex exec`)
# ---------------------------------------------------------------------------


class CodexAdapter(RuntimeAdapter):
    backend_name = "codex"

    def __init__(self, *, binary: Optional[str] = None, timeout: int = 900) -> None:
        self.binary = binary or shutil.which("codex")
        if not self.binary:
            raise tw_core.EngineError("`codex` CLI not found on PATH.")
        self.timeout = timeout

    def _run_sync(
        self,
        *,
        prompt: str,
        schema: Dict[str, Any],
        role: str,
        model: str,
        cwd: Path,
        mode: str,
        extra_dirs: Sequence[Path],
    ) -> Dict[str, Any]:
        strict_schema = normalize_strict_schema(schema)
        with tempfile.TemporaryDirectory(prefix="tw_codex_") as td:
            td_path = Path(td)
            schema_file = td_path / "schema.json"
            out_file = td_path / "last_message.json"
            tw_core.write_json(schema_file, strict_schema)

            sandbox = "read-only" if mode == "readonly" else "workspace-write"
            cmd: List[str] = [
                self.binary,
                "exec",
                "--ephemeral",
                "--skip-git-repo-check",
                "-s",
                sandbox,
                "-C",
                str(cwd.resolve()),
                "--output-schema",
                str(schema_file),
                "-o",
                str(out_file),
            ]
            if model and model not in ("inherit", "pro", "flash", "flash_lite"):
                cmd.extend(["-m", model])
            for d in extra_dirs:
                if d and Path(d).exists():
                    cmd.extend(["--add-dir", str(Path(d).resolve())])
            cmd.append("-")

            env = _clean_child_env()
            proc = subprocess.run(
                cmd,
                input=prompt,
                cwd=str(cwd),
                text=True,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout,
                env=env,
            )
            if proc.returncode != 0:
                raise tw_core.EngineError(
                    f"codex backend failed for '{role}' (exit {proc.returncode}):\n"
                    f"STDOUT: {proc.stdout[-1500:]}\nSTDERR: {proc.stderr[-1500:]}"
                )
            if out_file.exists():
                raw = out_file.read_text(encoding="utf-8")
            else:
                raw = proc.stdout
            parsed = extract_json_object(raw)
            return validate_required_fields(parsed, schema, role)

    async def run_agent(
        self,
        *,
        prompt: str,
        schema: Dict[str, Any],
        role: str,
        role_key: str,
        model: str,
        cwd: Path,
        mode: str = "readonly",
        extra_dirs: Sequence[Path] = (),
    ) -> Dict[str, Any]:
        self.log(f"[codex] starting {role} (mode={mode})")
        res = await asyncio.to_thread(
            self._run_sync,
            prompt=prompt,
            schema=schema,
            role=role,
            model=model,
            cwd=cwd,
            mode=mode,
            extra_dirs=extra_dirs,
        )
        self.log(f"[codex] finished {role}")
        return res


# ---------------------------------------------------------------------------
# 4. Antigravity Headless CLI Adapter (`agy -p`, optional)
# ---------------------------------------------------------------------------


class AgyCliAdapter(RuntimeAdapter):
    backend_name = "agy"

    def __init__(self, *, binary: Optional[str] = None, timeout: int = 900) -> None:
        self.binary = binary or shutil.which("agy")
        if not self.binary:
            raise tw_core.EngineError("`agy` CLI not found on PATH.")
        self.timeout = timeout

    def _run_sync(
        self,
        *,
        prompt: str,
        schema: Dict[str, Any],
        role: str,
        model: str,
        cwd: Path,
        mode: str,
        extra_dirs: Sequence[Path],
    ) -> Dict[str, Any]:
        full_prompt = (
            f"{prompt}\n\n"
            f"---\n"
            f"Return ONLY a single valid JSON object matching this exact JSON Schema (no extra prose):\n"
            f"```json\n{json.dumps(normalize_strict_schema(schema), ensure_ascii=False, indent=2)}\n```\n"
        )
        cmd: List[str] = [self.binary, "-p", "-"]
        env = _clean_child_env()
        proc = subprocess.run(
            cmd,
            input=full_prompt,
            cwd=str(cwd),
            text=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=self.timeout,
            env=env,
        )
        if proc.returncode != 0:
            raise tw_core.EngineError(
                f"agy backend failed for '{role}' (exit {proc.returncode}):\n"
                f"STDOUT: {proc.stdout[-1500:]}\nSTDERR: {proc.stderr[-1500:]}"
            )
        return validate_required_fields(extract_json_object(proc.stdout), schema, role)

    async def run_agent(
        self,
        *,
        prompt: str,
        schema: Dict[str, Any],
        role: str,
        role_key: str,
        model: str,
        cwd: Path,
        mode: str = "readonly",
        extra_dirs: Sequence[Path] = (),
    ) -> Dict[str, Any]:
        self.log(f"[agy] starting {role} (mode={mode})")
        res = await asyncio.to_thread(
            self._run_sync,
            prompt=prompt,
            schema=schema,
            role=role,
            model=model,
            cwd=cwd,
            mode=mode,
            extra_dirs=extra_dirs,
        )
        self.log(f"[agy] finished {role}")
        return res


# ---------------------------------------------------------------------------
# 5. Composite Multi-Backend Router (supports per-role `role_backends`)
# ---------------------------------------------------------------------------


def build_cli_adapter(backend_name: str, *, timeout: int = 900) -> RuntimeAdapter:
    resolved = resolve_default_backend(backend_name)
    if resolved == "claude":
        return ClaudeCodeAdapter(timeout=timeout)
    if resolved == "codex":
        return CodexAdapter(timeout=timeout)
    if resolved == "agy":
        return AgyCliAdapter(timeout=timeout)
    raise tw_core.EngineError(f"Unsupported CLI backend: '{resolved}'")


class CompositeBackendAdapter(RuntimeAdapter):
    """Routes each role to `role_backends.get(role_key, default_backend)` lazily."""

    def __init__(
        self,
        *,
        default_backend: str = "auto",
        role_backends: Optional[Dict[str, str]] = None,
        timeout: int = 900,
    ) -> None:
        self.default_backend = resolve_default_backend(default_backend)
        self.role_backends = dict(role_backends or {})
        self.timeout = timeout
        self.backend_name = self.default_backend
        self._cache: Dict[str, RuntimeAdapter] = {}

    def _adapter_for(self, role_key: str) -> RuntimeAdapter:
        target = self.role_backends.get(role_key) or self.default_backend
        if target == "auto":
            target = self.default_backend
        if target not in self._cache:
            self._cache[target] = build_cli_adapter(target, timeout=self.timeout)
        return self._cache[target]

    async def run_agent(
        self,
        *,
        prompt: str,
        schema: Dict[str, Any],
        role: str,
        role_key: str,
        model: str,
        cwd: Path,
        mode: str = "readonly",
        extra_dirs: Sequence[Path] = (),
    ) -> Dict[str, Any]:
        adapter = self._adapter_for(role_key)
        return await adapter.run_agent(
            prompt=prompt,
            schema=schema,
            role=role,
            role_key=role_key,
            model=model,
            cwd=cwd,
            mode=mode,
            extra_dirs=extra_dirs,
        )
