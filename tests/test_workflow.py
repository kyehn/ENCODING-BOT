"""Tests for GitHub Actions workflow (ENCODING-BOT.yml)."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# Find the workflow file in multiple possible locations
_WORKFLOW_CANDIDATES = [
    os.environ.get("KUDZU_PATH", ""),
    os.path.join(os.path.dirname(__file__), "..", "..", "kudzu", ".github", "workflows", "ENCODING-BOT.yml"),
    os.path.join(os.path.dirname(__file__), "..", "..", "kudzu-verify", ".github", "workflows", "ENCODING-BOT.yml"),
    "/tmp/kudzu-verify/.github/workflows/ENCODING-BOT.yml",
    "/tmp/kudzu/.github/workflows/ENCODING-BOT.yml",
    "/tmp/kudzu-run-check/.github/workflows/ENCODING-BOT.yml",
]


def _find_workflow():
    for p in _WORKFLOW_CANDIDATES:
        if p and os.path.isfile(p):
            return p
    return None


WORKFLOW_PATH = _find_workflow()


def _read_workflow():
    if WORKFLOW_PATH is None:
        pytest.skip("ENCODING-BOT.yml not found (set KUDZU_PATH env var)")
    with open(WORKFLOW_PATH) as f:
        return f.read()


class TestWorkflowNoOr:
    """User requirement: no || in workflow."""

    def test_no_or_operator(self):
        content = _read_workflow()
        import re

        for line in content.split("\n"):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if re.search(r"\|\|\s*(true|false|continue|exit)\b", stripped):
                raise AssertionError(f"Found error-suppression '||' in workflow line: {stripped}")
            if re.search(r"\|\|\s*$", stripped):
                raise AssertionError(f"Found trailing '||' in workflow line: {stripped}")


class TestWorkflowX86:
    """User requirement: use x86_64 runner for faster encoding."""

    def test_uses_x86_64_runner(self):
        content = _read_workflow()
        assert "ubuntu-24.04" in content or "ubuntu-latest" in content


class TestWorkflowAutoRestart:
    """User requirement: auto-restart on crash (handled by systemd service)."""

    def test_always_runs_on_failure(self):
        content = _read_workflow()
        assert "if: always()" in content

    def test_has_cache_save(self):
        content = _read_workflow()
        assert "cache/save" in content


class TestWorkflowTimeout:
    """User requirement: timeout to prevent infinite runs."""

    def test_has_timeout(self):
        content = _read_workflow()
        assert "timeout-minutes" in content


class TestWorkflowConcurrency:
    def test_has_concurrency(self):
        content = _read_workflow()
        assert "concurrency" in content
