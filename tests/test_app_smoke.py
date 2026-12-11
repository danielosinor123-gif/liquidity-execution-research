"""App smoke test — the Streamlit script itself must run without an exception.

A live HTTP check proves nothing here: Streamlit serves its shell (200 OK)
even when the script crashes, so a broken app can pass a health check. This
test executes the script through Streamlit's own AppTest harness, which
surfaces script exceptions directly. Run:  python -m pytest tests/test_app_smoke.py

The first run builds the synthetic dataset (~30-60s); the timeout is generous.
"""

from __future__ import annotations

from pathlib import Path

import pytest

streamlit_testing = pytest.importorskip("streamlit.testing.v1")
AppTest = streamlit_testing.AppTest

APP_FILE = Path(__file__).resolve().parents[1] / "app" / "app.py"


@pytest.fixture(scope="module")
def app():
    at = AppTest.from_file(str(APP_FILE), default_timeout=600)
    at.run()
    return at


def test_app_script_runs_without_exception(app):
    assert not app.exception, f"app script raised: {app.exception}"


def test_app_renders_its_five_screens(app):
    subheaders = [s.value for s in app.subheader]
    joined = " ".join(subheaders)
    for screen in (
        "Research setup",
        "Market activity explorer",
        "Execution replay",
        "Policy comparison",
        "Evidence and reproducibility",
    ):
        assert screen in joined, f"screen {screen!r} missing from {subheaders}"


def test_app_shows_the_readiness_panel(app):
    metrics = {m.label: m.value for m in app.metric}
    assert any("dataset" in label.lower() for label in metrics), f"metrics: {list(metrics)}"


def test_app_offers_the_report_download(app):
    assert len(app.get("download_button")) >= 1


def test_app_lints_its_own_rendered_text(app):
    """The app calls pipeline.lint_text on rendered strings; a vocabulary
    violation would have stopped the run with a visible error (an exception)."""
    assert not app.exception