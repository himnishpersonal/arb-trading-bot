"""Tests for deployment artifact invariants."""

from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_dockerfile_uses_python_311_and_main_entrypoint() -> None:
    """Docker image uses the approved Python version and entrypoint."""
    text = (ROOT / "Dockerfile").read_text()

    assert "FROM python:3.11-slim" in text
    assert 'CMD ["python", "-m", "arb_bot.main"]' in text


def test_fly_toml_exposes_health_on_8080() -> None:
    """Fly config exposes the FastAPI process and health check."""
    text = (ROOT / "fly.toml").read_text()

    assert "internal_port = 8080" in text
    assert 'path = "/health"' in text
    assert 'destination = "/data"' in text
    assert 'LIVE_TRADING = "false"' in text


def test_deploy_workflow_requires_tests_before_deploy() -> None:
    """Deploy job is blocked on the test job."""
    text = (ROOT / ".github" / "workflows" / "deploy.yml").read_text()

    assert "needs: [test]" in text
    assert "python -m pytest" in text
    assert "flyctl deploy" in text
