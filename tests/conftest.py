"""Gedeelde fixtures."""

import json
from pathlib import Path

import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "ha-v2.json"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(request):
    """Custom integrations laden in alle tests. De recorder moet er vóór hass zijn."""
    if "recorder_mock" in request.fixturenames:
        request.getfixturevalue("recorder_mock")
    request.getfixturevalue("enable_custom_integrations")
    yield


@pytest.fixture
def feed_raw() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))
