"""De besparing van de batterij: zelfde uitkomst als de site, en de sensoren in Home Assistant."""

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

from homeassistant.core import HomeAssistant

from custom_components.stroomvoorspeller.const import ARCHIVE_URL
from custom_components.stroomvoorspeller.prices import TZ, parse_feed
from custom_components.stroomvoorspeller.savings import (
    Tariff,
    day_savings,
    parse_quarters,
    without_battery,
)

from .test_battery import KEY, SENSORS, URL, _setup, _statistics, env  # noqa: F401

CASE = json.loads((Path(__file__).parent / "fixtures" / "besparing.json").read_text(encoding="utf-8"))
YESTERDAY = "sensor.stroomvoorspeller_battery_savings_yesterday"
MONTH = "sensor.stroomvoorspeller_battery_savings_this_month"


def _case(rows=None) -> dict:
    return day_savings(rows or CASE["rows"], parse_quarters(CASE), Tariff(**CASE["tariff"]))


def test_same_result_as_site() -> None:
    result = _case()
    assert list(result) == list(CASE["expected"]) and len(result) == 3
    for date, expected in CASE["expected"].items():
        assert result[date] == pytest.approx(expected, abs=1e-4)


def test_without_battery() -> None:
    """Dezelfde handmatig nagerekende gevallen als in de tests van de site."""
    assert without_battery(0.5, 0.25, 0) == (0.5, 0.25)
    assert without_battery(0, 0, 1) == (1, 0)
    assert without_battery(0, 2, 1) == (0, 1)
    assert without_battery(0, 0.25, 1) == (0.75, 0)
    assert without_battery(2, 0, -1) == (1, 0)
    assert without_battery(0.25, 0, -1) == (0, 0.75)


def test_incomplete_days_and_jumps() -> None:
    # Ruim een uur weg op de eerste dag: die dag telt niet, de rest wel.
    assert list(_case(CASE["rows"][:10] + CASE["rows"][16:])) == list(CASE["expected"])[1:]
    # Een nieuwe meter begint lager: alleen dat ene kwartier vervalt.
    reset = [r if i < 150 else [r[0], r[1] - 5000, *r[2:]] for i, r in enumerate(CASE["rows"])]
    assert len(_case(reset)) == 3


def test_feed_in(feed_raw) -> None:
    supplier = parse_feed(feed_raw).suppliers["tibber"]
    assert supplier.feed_in_for(2026) == pytest.approx(-0.0149)
    assert supplier.feed_in_for(2027) == supplier.feed_in_for(2030) == 0


async def _quarters(aioclient, now: datetime) -> None:
    """Kale prijs van 10 cent, per maand zoals de site hem geeft."""
    months: dict[str, list] = {}
    start = (now - timedelta(days=11)).astimezone(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    for i in range(13 * 96):
        t = datetime.fromtimestamp(start.timestamp() + i * 900, TZ)
        months.setdefault(t.strftime("%Y-%m"), []).append({"time": t.isoformat(), "price": 100})
    for month, prices in months.items():
        aioclient.get(ARCHIVE_URL.format(month=month), json={"prices": prices})


async def test_sensors(recorder_mock, hass: HomeAssistant, env) -> None:  # noqa: F811
    env.post(URL + "/v1/standen", json={"ok": True})
    # Twee hele dagen, met daarvoor een stukje van 2 uur dat nooit een hele dag wordt.
    now = await _statistics(hass, 48 + 2 + datetime.now(TZ).hour)
    await _quarters(env, now)
    entry = await _setup(hass, {"key": KEY, **SENSORS})
    await async_wait_recording_done(hass)
    link = entry.runtime_data.battery
    assert len(link.days) == 2

    # Per uur: 2x 1,2 kWh van het net, 1,2 terug, 1,2 geladen, 1,2 ontladen. Netto doet de batterij niets.
    state = hass.states.get(YESTERDAY)
    assert float(state.state) == pytest.approx(0, abs=0.01)
    assert state.attributes["charged_kwh"] == pytest.approx(28.8, abs=0.31)
    assert state.attributes["unit_of_measurement"] == "€"
    assert hass.states.get(MONTH).attributes["days"] in (1, 2)

    # Na herladen weet hij het nog, zonder opnieuw prijzen op te halen.
    def fetched() -> int:
        return sum("archief15" in str(c[1]) for c in env.mock_calls)

    before, days = fetched(), link.days
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.battery.days == days
    assert fetched() == before


async def test_site_down_does_not_block_sending(recorder_mock, hass: HomeAssistant, env) -> None:  # noqa: F811
    env.post(URL + "/v1/standen", json={"ok": True})
    now = await _statistics(hass, 72)
    for month in {(now - timedelta(days=d)).astimezone(TZ).strftime("%Y-%m") for d in range(12)}:
        env.get(ARCHIVE_URL.format(month=month), status=503)
    entry = await _setup(hass, {"key": KEY, **SENSORS})
    await async_wait_recording_done(hass)
    assert entry.runtime_data.battery.last_reading == now
    assert hass.states.get(YESTERDAY).state == "unknown"
