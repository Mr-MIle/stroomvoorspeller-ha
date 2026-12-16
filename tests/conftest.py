"""Gedeelde fixtures."""

import json
from pathlib import Path

import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "ha-v2.json"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Custom integrations laden in alle tests."""
    yield


@pytest.fixture
def feed_raw() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))
