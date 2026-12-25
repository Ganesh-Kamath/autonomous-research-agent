"""Tests for SafeExperimentEngine (AST validation, isolated execution, timeouts)."""

import pytest

from backend.experiments.runner import SafeExperimentEngine, validate_experiment_code


def test_validate_experiment_code_blocks_dangerous_imports() -> None:
    violations = validate_experiment_code("import subprocess\nsubprocess.run(['dir'])")
    assert any("subprocess" in v for v in violations)

    eval_violations = validate_experiment_code("eval('1+1')")
    assert any("eval" in v for v in eval_violations)


@pytest.mark.asyncio
async def test_safe_experiment_runs_pandas_and_numpy(tmp_path) -> None:
    engine = SafeExperimentEngine(work_root=tmp_path / "exp")
    code = (
        "import numpy as np\n"
        "import pandas as pd\n"
        "df = pd.DataFrame({'a': [1, 2, 3], 'b': [4, 5, 6]})\n"
        "print('mean_a=', float(np.mean(df['a'])))\n"
    )
    res = await engine.run(code, session_tag="test1")
    assert res.ok is True
    assert "mean_a= 2.0" in res.stdout


@pytest.mark.asyncio
async def test_safe_experiment_enforces_timeout(tmp_path) -> None:
    engine = SafeExperimentEngine(work_root=tmp_path / "exp")
    code = "x = 0\nwhile True:\n    x += 1\n"
    res = await engine.run(code, session_tag="timeout_test", timeout_seconds=1)
    assert res.ok is False
    assert "timed out" in (res.error or "")
