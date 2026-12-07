import pytest

import observe


@pytest.fixture(autouse=True)
def no_observation_sink(monkeypatch):
    """Keep tests out of the real observation workspace that obs.local.json points to."""
    monkeypatch.setattr(observe, "_local_settings", lambda: {})
    for name in ("OBS_APPLICATIONINSIGHTS_CONNECTION_STRING", "OBS_RUN_TAG"):
        monkeypatch.delenv(name, raising=False)
