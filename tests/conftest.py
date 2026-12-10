import pytest


@pytest.fixture(autouse=True)
def disable_planner_network_calls(monkeypatch):
    """Keep planning tests offline and deterministic, regardless of a local API key."""
    monkeypatch.setattr(
        "nexus.core.planner.engine.load_groq_api_key",
        lambda root=None: None,
    )
