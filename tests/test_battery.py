"""Batterij koppelen: sensoren kiezen, standen opbouwen en versturen."""

from datetime import datetime, timedelta

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from custom_components.stroomvoorspeller import battery, const
from custom_components.stroomvoorspeller.battery import build_rows
from custom_components.stroomvoorspeller.const import CONF_SUPPLIER, DOMAIN, FEED_URL

URL = "https://ontvangst.test"
KEY = "sv1_" + "a" * 43
SENSORS = {
    "grid_import": ["sensor.dal", "sensor.normaal"],
    "grid_export": ["sensor.terug"],
    "charged": ["sensor.geladen"],
    "discharged": ["sensor.ontladen"],
}
COUNTER = {"state_class": "total_increasing", "device_class": "energy", "unit_of_measurement": "kWh"}


@pytest.fixture
def env(aioclient_mock, feed_raw, monkeypatch):
    monkeypatch.setattr(const, "BATTERY_URL", URL)
    aioclient_mock.get(FEED_URL, json=feed_raw)
    return aioclient_mock


@pytest.fixture(autouse=True)
def no_prices(request, monkeypatch):
    """Deze tests gaan over het versturen; de besparing staat in test_savings.py."""
    if request.module.__name__.endswith("test_battery"):
        async def nothing(self) -> None:
            return None

        monkeypatch.setattr(battery.BatteryLink, "_async_update_savings", nothing)


async def _setup(hass: HomeAssistant, battery_options: dict | None = None) -> MockConfigEntry:
    for ids in SENSORS.values():
        for entity_id in ids:
            hass.states.async_set(entity_id, "1", COUNTER)
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=DOMAIN, data={CONF_SUPPLIER: "average"},
        options={"battery": battery_options} if battery_options else {},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _posts(mock) -> list[dict]:
    return [c[2] for c in mock.mock_calls if c[0].upper() == "POST"]


def test_build_rows() -> None:
    t = 1798761600
    config = {**SENSORS, "soc": "sensor.soc"}
    stats = {
        entity_id: [{"start": t - 300 + i * 300, "sum": base + i} for i in range(7)]
        for base, entity_id in enumerate(["sensor.dal", "sensor.normaal", "sensor.terug", "sensor.geladen", "sensor.ontladen"])
    }
    stats["sensor.soc"] = [{"start": t - 300, "mean": 54.4}]
    assert build_rows(stats, config, 0) == [
        [t, 1, 2, 3, 4, 54], [t + 900, 7, 5, 6, 7, None], [t + 1800, 13, 8, 9, 10, None],
    ]
    assert [r[0] for r in build_rows(stats, config, t)] == [t + 900, t + 1800]
    # Ontbreekt één teller op een moment, dan vervalt alleen dat kwartier.
    del stats["sensor.geladen"][3]
    assert [r[0] for r in build_rows(stats, config, 0)] == [t, t + 1800]


async def test_menu_hidden_without_url(hass, env, monkeypatch) -> None:
    monkeypatch.setattr(const, "BATTERY_URL", "")
    entry = await _setup(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "supplier")
    assert hass.states.get("button.stroomvoorspeller_send_battery_data_now") is None


async def test_options_flow(hass: HomeAssistant, env) -> None:
    entry = await _setup(hass)
    options = hass.config_entries.options
    result = await options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["supplier", "battery"]
    result = await options.async_configure(result["flow_id"], {"next_step_id": "battery"})
    assert result["step_id"] == "battery"

    async def submit(**changes):
        return await options.async_configure(result["flow_id"], {"key": KEY, **SENSORS, **changes})

    assert (await submit(key="onzin"))["errors"] == {"key": "key_invalid"}
    assert (await submit(charged=["sensor.terug"]))["errors"] == {"charged": "used_twice"}
    assert (await submit(charged=["sensor.weg"]))["errors"] == {"charged": "not_found"}
    hass.states.async_set("sensor.watt", "5", {"state_class": "measurement"})
    assert (await submit(charged=["sensor.watt"]))["errors"] == {"charged": "no_counter"}
    env.get(URL + "/v1/sleutel", status=401)
    assert (await submit())["errors"] == {"key": "key_unknown"}
    env.clear_requests()
    env.get(URL + "/v1/sleutel", status=503)
    assert (await submit())["errors"] == {"base": "cannot_connect"}


async def test_key_stays_secret(hass: HomeAssistant, env) -> None:
    """De sleutel is afgeschermd, komt niet terug in het formulier en blijft als je hem leeg laat."""
    env.post(URL + "/v1/standen", json={"ok": True})
    env.get(URL + "/v1/sleutel", json={"ok": True})
    entry = await _setup(hass, {"key": KEY, **SENSORS})
    options = hass.config_entries.options
    result = await options.async_init(entry.entry_id)
    result = await options.async_configure(result["flow_id"], {"next_step_id": "battery"})
    fields = {str(marker): (marker, selector) for marker, selector in result["data_schema"].schema.items()}
    marker, selector = fields["key"]
    assert selector.config["type"] == "password"
    assert not (marker.description or {}).get("suggested_value")
    assert KEY not in repr([(m.description, m.default) for m, _ in fields.values()])
    assert fields["charged"][0].description["suggested_value"] == ["sensor.geladen"]

    changed = {**SENSORS, "grid_import": ["sensor.dal"]}
    result = await options.async_configure(result["flow_id"], changed)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["battery"] == {"key": KEY, **changed}


async def test_link_survives_supplier_change(hass: HomeAssistant, env, feed_raw) -> None:
    env.post(URL + "/v1/standen", json={"ok": True})
    entry = await _setup(hass, {"key": KEY, **SENSORS})
    options = hass.config_entries.options
    result = await options.async_init(entry.entry_id)
    assert result["menu_options"] == ["supplier", "battery", "battery_off"]
    result = await options.async_configure(result["flow_id"], {"next_step_id": "supplier"})
    await options.async_configure(result["flow_id"], {CONF_SUPPLIER: "tibber"})
    await hass.async_block_till_done()
    assert entry.options["battery"]["key"] == KEY
    assert entry.options[CONF_SUPPLIER] == "tibber"

    result = await options.async_init(entry.entry_id)
    result = await options.async_configure(result["flow_id"], {"next_step_id": "battery_off"})
    await options.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    assert "battery" not in entry.options
    assert entry.runtime_data.battery is None


async def _statistics(hass: HomeAssistant, hours: int) -> datetime:
    """5-minutencijfers maken zoals de recorder dat doet."""
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.db_schema import StatisticsShortTerm
    from homeassistant.components.recorder.util import session_scope

    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    ids = [e for group in SENSORS.values() for e in group]
    for entity_id in ids:
        async_import_statistics(
            hass,
            {"mean_type": StatisticMeanType.NONE, "has_mean": False, "has_sum": True, "name": None,
             "source": "recorder", "statistic_id": entity_id, "unit_of_measurement": "Wh", "unit_class": "energy"},
            [{"start": now - timedelta(days=20), "state": 0, "sum": 0}],
        )
    await async_wait_recording_done(hass)

    def fill() -> None:
        from homeassistant.components.recorder.statistics import get_metadata

        meta = get_metadata(hass, statistic_ids=set(ids))
        with session_scope(hass=hass) as session:
            for k, entity_id in enumerate(ids):
                for i in range(hours * 12):
                    start = (now - timedelta(hours=hours) + timedelta(minutes=5 * i)).timestamp()
                    session.add(StatisticsShortTerm(
                        metadata_id=meta[entity_id][0], start_ts=start, created_ts=start,
                        state=0, sum=1000 * k + 100 * i))

    await get_instance(hass).async_add_executor_job(fill)
    return now


async def test_send(recorder_mock, hass: HomeAssistant, env) -> None:
    env.post(URL + "/v1/standen", json={"ok": True})
    now = await _statistics(hass, 48)
    entry = await _setup(hass, {"key": KEY, **SENSORS})
    await async_wait_recording_done(hass)
    link = entry.runtime_data.battery
    assert link.last_error is None
    posts = _posts(env)
    assert len(posts) == 1
    rows = posts[0]["standen"]
    assert posts[0]["v"] == 1 and len(rows) == 192
    assert rows[-1][0] == now.timestamp() == link.last_reading.timestamp()
    # Wh omgerekend naar kWh, dal en normaal opgeteld.
    assert rows[1][1] == pytest.approx(rows[0][1] + 2 * 0.3)
    assert rows[1][4] == pytest.approx(rows[0][4] + 0.3)
    assert rows[0][2] == pytest.approx(2 + 0.2)
    call = next(c for c in env.mock_calls if c[0].upper() == "POST")
    assert call[3]["Authorization"] == "Bearer " + KEY
    state = hass.states.get("sensor.stroomvoorspeller_battery_data_sent_up_to")
    assert state.state == now.isoformat()

    # Nog een keer: niets dubbel, en na herladen weet hij het nog.
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.battery.last_reading == now
    assert len(_posts(env)) == 1


async def test_key_gone(recorder_mock, hass: HomeAssistant, env) -> None:
    env.post(URL + "/v1/standen", status=401)
    await _statistics(hass, 3)
    entry = await _setup(hass, {"key": KEY, **SENSORS})
    await async_wait_recording_done(hass)
    assert entry.runtime_data.battery.last_error == "key_unknown"
    assert ir.async_get(hass).async_get_issue(DOMAIN, battery.ISSUE_KEY)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "button", "press", {"entity_id": "button.stroomvoorspeller_send_battery_data_now"}, blocking=True
        )


async def test_large_history_in_parts(recorder_mock, hass: HomeAssistant, env, monkeypatch) -> None:
    monkeypatch.setattr(battery, "MAX_ROWS", 50)
    env.post(URL + "/v1/standen", json={"ok": True})
    await _statistics(hass, 24)
    await _setup(hass, {"key": KEY, **SENSORS})
    await async_wait_recording_done(hass)
    assert [len(p["standen"]) for p in _posts(env)] == [50, 46]


async def test_energy_defaults(hass: HomeAssistant, env, monkeypatch) -> None:
    await _setup(hass)

    class Manager:
        data = {"energy_sources": [
            {"type": "grid", "stat_energy_from": "sensor.dal", "stat_energy_to": "sensor.terug"},
            {"type": "grid", "flow_from": [{"stat_energy_from": "sensor.normaal"}], "flow_to": []},
            {"type": "battery", "stat_energy_from": "sensor.ontladen", "stat_energy_to": "sensor.geladen"},
        ]}

    async def manager(_hass):
        return Manager

    monkeypatch.setattr("homeassistant.components.energy.data.async_get_manager", manager)
    assert await battery.async_energy_defaults(hass) == SENSORS


@pytest.mark.parametrize(("code", "again"), [("no_statistics", 2), ("cannot_connect", 2), ("key_unknown", 1)])
async def test_first_send_retries(hass: HomeAssistant, env, monkeypatch, code: str, again: int) -> None:
    """Zolang er nog nooit iets verstuurd is, wachten we een kwartier en niet tot de nacht."""
    calls = []

    async def fail_once(self) -> int:
        calls.append(1)
        if len(calls) == 1:
            raise battery.BatteryError(code)
        return 5

    monkeypatch.setattr(battery.BatteryLink, "_async_send", fail_once)
    # 12:00 lokale tijd: ruim buiten het nachtelijke moment. De testomgeving draait niet op UTC.
    now = dt_util.now().replace(hour=12, minute=0, second=0, microsecond=0) + timedelta(days=1)
    freeze = pytest.importorskip("freezegun").freeze_time(now)
    with freeze:
        await _setup(hass, {"key": KEY, **SENSORS})
        assert len(calls) == 1
        async_fire_time_changed(hass, now + timedelta(seconds=903))
        await hass.async_block_till_done()
    assert len(calls) == again
