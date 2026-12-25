"""Isolated safe experimentation engine for Pandas/NumPy data analysis."""

import ast
import asyncio
import logging
import sys
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from backend.config import get_settings

logger = logging.getLogger(__name__)

_ALLOWED_MODULES = {
    "math",
    "statistics",
    "json",
    "csv",
    "datetime",
    "collections",
    "re",
    "itertools",
    "functools",
    "pandas",
    "numpy",
}

_FORBIDDEN_CALLS = {
    "eval",
    "exec",
    "compile",
    "__import__",
    "input",
    "breakpoint",
    "open",
    "getattr",
    "setattr",
    "delattr",
    "globals",
    "locals",
    "vars",
    "dir",
    "memoryview",
}

_FORBIDDEN_ATTR_CALLS = {
    "system",
    "popen",
    "spawn",
    "rmtree",
    "unlink",
    "remove",
    "rmdir",
    "mkdir",
    "makedirs",
    "rename",
    "replace",
    "chmod",
    "chown",
    "read_csv",
    "read_json",
    "read_excel",
    "read_parquet",
    "read_pickle",
    "read_html",
    "read_sql",
    "read_fwf",
    "read_table",
    "to_csv",
    "to_json",
    "to_excel",
    "to_parquet",
    "to_pickle",
    "to_sql",
    "loadtxt",
    "genfromtxt",
    "fromfile",
    "savetxt",
    "save",
    "savez",
}


class ExperimentResult(BaseModel):
    """Structured output from a bounded Python experimentation run."""

    ok: bool
    stdout: str = ""
    stderr: str = ""
    exit_code: int | None = None
    duration_ms: int = 0
    error: str | None = None
    artifacts: list[str] = Field(default_factory=list)


def validate_experiment_code(code: str) -> list[str]:
    """
    Statically validate Python experiment code using AST.

    Blocks arbitrary network/process/filesystem modules, dunder attribute escapes,
    and dynamic code execution.
    """
    violations: list[str] = []
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"SyntaxError at line {exc.lineno}: {exc.msg}"]

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_pkg = alias.name.split(".")[0]
                if root_pkg not in _ALLOWED_MODULES:
                    violations.append(f"Disallowed import: '{alias.name}'")
        elif isinstance(node, ast.ImportFrom):
            root_pkg = (node.module or "").split(".")[0]
            if root_pkg not in _ALLOWED_MODULES:
                violations.append(f"Disallowed import-from: '{node.module}'")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__"):
                violations.append(f"Disallowed dunder attribute access: '.{node.attr}'")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _FORBIDDEN_CALLS:
                violations.append(f"Disallowed call: '{node.func.id}()'")
            elif isinstance(node.func, ast.Attribute) and node.func.attr in _FORBIDDEN_ATTR_CALLS:
                violations.append(f"Disallowed attribute call: '.{node.func.attr}()'")
        elif isinstance(node, ast.Attribute) and node.attr in _FORBIDDEN_ATTRS:
            violations.append(f"Disallowed attribute access: '.{node.attr}'")

    return violations


class SafeExperimentEngine:
    """Executes bounded Pandas/NumPy analysis scripts in an isolated subprocess."""

    def __init__(self, work_root: Path | None = None) -> None:
        settings = get_settings()
        self.work_root = work_root or (settings.resolved_browser_profile_dir.parent / "experiments")
        self.timeout_seconds = settings.experiment_timeout_seconds
        self.max_output_bytes = settings.experiment_max_output_bytes

    async def run(
        self,
        code: str,
        session_tag: str = "default",
        timeout_seconds: int | None = None,
    ) -> ExperimentResult:
        """Validate and run an isolated Python analysis script."""
        import os
        import tempfile

        violations = validate_experiment_code(code)
        if violations:
            return ExperimentResult(
                ok=False,
                error="Code validation failed: " + "; ".join(violations),
            )

        safe_tag = "".join(c for c in session_tag if c.isalnum() or c in ("-", "_")) or "default"
        tag_root = self.work_root / safe_tag
        tag_root.mkdir(parents=True, exist_ok=True)

        timeout = timeout_seconds or self.timeout_seconds
        start = time.perf_counter()
        env: dict[str, str] = {
            "PATH": "",
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONIOENCODING": "utf-8",
        }
        if sys.platform == "win32":
            for win_var in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP"):
                if win_var in os.environ:
                    env[win_var] = os.environ[win_var]

        with tempfile.TemporaryDirectory(dir=str(tag_root), prefix="run_") as tmp_dir:
            run_dir = Path(tmp_dir)
            script_path = run_dir / "experiment.py"
            script_path.write_text(code, encoding="utf-8")

            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                str(script_path),
                cwd=str(run_dir),
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            try:
                raw_out, raw_err = await asyncio.wait_for(proc.communicate(), timeout=float(timeout))
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                return ExperimentResult(
                    ok=False,
                    duration_ms=int((time.perf_counter() - start) * 1000),
                    error=f"Experiment timed out after {timeout}s.",
                )

            stdout = raw_out[: self.max_output_bytes].decode("utf-8", errors="replace")
            stderr = raw_err[: self.max_output_bytes].decode("utf-8", errors="replace")
            artifacts = [p.name for p in run_dir.iterdir() if p.is_file() and p.name != "experiment.py"]

            return ExperimentResult(
                ok=proc.returncode == 0,
                stdout=stdout,
                stderr=stderr,
                exit_code=proc.returncode,
                duration_ms=int((time.perf_counter() - start) * 1000),
                error=stderr.strip()[:400] if proc.returncode != 0 else None,
                artifacts=artifacts,
            )
