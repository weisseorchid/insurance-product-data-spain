"""Pytest configuration for tests."""

import os
import sys
from pathlib import Path

import pytest

# Tests never send traces to Opik, even if a developer's .env has OPIK_API_KEY (tests that exercise tracing
# re-enable it explicitly and record locally).
os.environ["OPIK_TRACK_DISABLE"] = "true"

# Add the project root to sys.path so that the package can be imported
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))


@pytest.fixture(autouse=True)
def _isolate_runs_log(tmp_path, monkeypatch):
    """Never let a test append to the real data/runs.jsonl."""
    import scripts.utils.run_log

    isolated = tmp_path / "isolated-data"
    monkeypatch.setattr(scripts.utils.run_log, "BASE_STORAGE_PATH", isolated)


@pytest.fixture
def local_tracing(monkeypatch):
    """Enable tracing and record every trace in memory only: the online sender is stubbed, nothing is sent."""
    opik = pytest.importorskip("opik")  # tests needing the optional `eval` extra are skipped without it
    from opik.message_processing.processors.online_message_processor import OpikMessageProcessor

    monkeypatch.delenv("OPIK_TRACK_DISABLE", raising=False)
    monkeypatch.setenv("OPIK_URL_OVERRIDE", "http://127.0.0.1:9/api")
    # record_traces_locally() still forwards to the online processor; drop messages so nothing is ever sent
    monkeypatch.setattr(OpikMessageProcessor, "process", lambda self, message: None)
    with opik.record_traces_locally() as storage:
        yield storage
        opik.flush_tracker()
