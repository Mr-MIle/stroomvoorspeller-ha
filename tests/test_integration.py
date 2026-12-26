"""Tests met een echte Home Assistant-testomgeving."""

from datetime import datetime

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError

from custom_components.stroomvoorspeller.const import (
    CONF_MARKUP,
    CONF_SUPPLIER,
    DOMAIN,
    FEED_URL,
    VERSION,
)
from custom_components.stroomvoorspeller.prices import TZ

NOW = datetime(2026, 12, 17, 9, 30, tzinfo=TZ)


def _all_in(market: float, markup: float) -> float:
    return round((market + markup + 0.0916) * 1.21, 5)


@pytest.fixture
def mock_feed(aioclient_mock, feed_raw):
    aioclient_mock.get(FEED_URL, json=feed_raw)
    return aioclient_mock


async def _setup(hass: HomeAssistant, data: dict) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data=data, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_sensors(hass: HomeAssistant, mock_feed, freezer) -> None:
    freezer.move_to(NOW)
    await _setup(hass, {CONF_SUPPLIER: "average"})

    price = hass.states.get("sensor.stroomvoorspeller_price_now")
    assert float(price.state) == pytest.approx(_all_in(0.1885, 0.017))
    assert price.attributes["market"] == pytest.approx(0.1885)
    assert len(price.attributes["raw_today"]) == 24
    assert price.attributes["raw_tomorrow"] == []
    assert price.attributes["current_price"] == pytest.approx(_all_in(0.1885, 0.017))
    assert price.attributes["supplier"] == "Algemeen gemiddelde"

    assert float(hass.states.get("sensor.stroomvoorspeller_market_price_now").state) == pytest.approx(0.1885)
    assert hass.states.get("sensor.stroomvoorspeller_price_level").state in {
        "negative", "very_cheap", "cheap", "normal", "pricey", "very_pricey"
    }

    cheapest = hass.states.get("sensor.stroomvoorspeller_cheapest_hour_today")
    assert datetime.fromisoformat(cheapest.state) == datetime(2026, 12, 17, 2, 0, tzinfo=TZ)
    expensive = hass.states.get("sensor.stroomvoorspeller_most_expensive_hour_today")
    assert datetime.fromisoformat(expensive.state) == datetime(2026, 12, 17, 17, 0, tzinfo=TZ)

    # 18 december staat nog niet in de feed.
    assert hass.states.get("sensor.stroomvoorspeller_cheapest_hour_tomorrow").state == "unknown"
    assert hass.states.get("sensor.stroomvoorspeller_average_price_tomorrow").state == "unknown"
    assert hass.states.get("sensor.stroomvoorspeller_negative_hours_today").state == "0"

    # v0.2: voorspelling, wachten loont, negatieve periode.
    expected = hass.states.get("sensor.stroomvoorspeller_expected_price_tomorrow")
    assert expected.attributes["source"] == "forecast"
    assert expected.attributes["low"] < float(expected.state) < expected.attributes["high"]
    forecast = hass.states.get("sensor.stroomvoorspeller_price_forecast")
    assert forecast.attributes["date"] == "2026-12-18"
    assert len(forecast.attributes["days"]) == 6
    assert len(forecast.attributes["hours"]) == 144
    assert hass.states.get("binary_sensor.stroomvoorspeller_waiting_pays_off").state in ("on", "off")
    assert hass.states.get("sensor.stroomvoorspeller_next_negative_period").state == "unknown"

    # User-agent: HA vooraan, integratie herkenbaar.
    headers = mock_feed.mock_calls[0][3]
    assert headers["User-Agent"].startswith("HomeAssistant/")
    assert f"stroomvoorspeller-ha/{VERSION}" in headers["User-Agent"]


async def test_price_follows_clock(hass: HomeAssistant, mock_feed, freezer) -> None:
    freezer.move_to(NOW)
    await _setup(hass, {CONF_SUPPLIER: "average"})
    calls = len(mock_feed.mock_calls)

    freezer.move_to(datetime(2026, 12, 17, 10, 0, 2, tzinfo=TZ))

    async_fire_time_changed(hass, datetime(2026, 12, 17, 10, 0, 1, tzinfo=TZ))
    await hass.async_block_till_done()
    price = hass.states.get("sensor.stroomvoorspeller_price_now")
    assert float(price.state) == pytest.approx(_all_in(0.187, 0.017))
    assert len(mock_feed.mock_calls) == calls


async def test_options_change_supplier(hass: HomeAssistant, mock_feed, freezer) -> None:
    freezer.move_to(NOW)
    entry = await _setup(hass, {CONF_SUPPLIER: "average"})

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "supplier"}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SUPPLIER: "custom"}
    )
    assert result["step_id"] == "custom"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_MARKUP: 0.05}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    price = hass.states.get("sensor.stroomvoorspeller_price_now")
    assert float(price.state) == pytest.approx(_all_in(0.1885, 0.05))
    assert price.attributes["supplier"] == "Eigen opslag"


async def test_config_flow(hass: HomeAssistant, mock_feed) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_SUPPLIER: "tibber"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_SUPPLIER: "tibber"}

    # Tweede keer instellen kan niet.
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT


async def test_config_flow_offline(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(FEED_URL, status=503)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_actions(hass: HomeAssistant, mock_feed, freezer) -> None:
    freezer.move_to(datetime(2026, 12, 16, 22, 30, tzinfo=TZ))
    await _setup(hass, {CONF_SUPPLIER: "average"})

    block = await hass.services.async_call(
        DOMAIN, "cheapest_block", {"duration": 2, "ready_by": "07:00"},
        blocking=True, return_response=True,
    )
    assert block["start"] == "2026-12-17T02:00:00+01:00"
    assert block["status"] == "wait"

    plan = await hass.services.async_call(
        DOMAIN, "charging_plan", {"energy": 20, "power": 11, "ready_by": "2026-12-17 07:00"},
        blocking=True, return_response=True,
    )
    assert [h["start"] for h in plan["hours"]] == [
        "2026-12-17T02:00:00+01:00", "2026-12-17T03:00:00+01:00"
    ]

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "cheapest_block", {"duration": 2, "ready_by": "morgen"},
            blocking=True, return_response=True,
        )
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "charging_plan", {"energy": 5, "power": 11, "ready_by": "2026-12-01 07:00"},
            blocking=True, return_response=True,
        )

    cheap = hass.states.get("binary_sensor.stroomvoorspeller_cheap_now")
    assert cheap.state in ("on", "off")
    assert cheap.attributes["level"] in ("negative", "very_cheap", "cheap", "normal", "pricey", "very_pricey")
