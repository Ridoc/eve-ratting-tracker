"""BATCH_1 (plan-spec-dashboard-isk-chart-redesign.yaml) oracle: `node --test` must cover
static/chart_math.js from pytest too, so TEST_CMD and CI both run it. Per BATCH_1 edits: "it fails,
not skips, without node" - so a missing node binary is a hard failure here, never a skip.
"""
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_node_test_suite_passes_for_chart_math():
    node = shutil.which("node")
    if node is None:
        pytest.fail("node binary not found - chart_math.js maths tests cannot be skipped, they must fail")

    result = subprocess.run(
        [node, "--test", "tests/chart_math.test.mjs"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        f"node --test tests/chart_math.test.mjs failed (exit {result.returncode})\n"
        f"--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}"
    )
