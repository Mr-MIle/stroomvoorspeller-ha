"""Meterstanden van net en batterij naar het ontvangstpunt sturen, voor /batterij-besparing.

De standen komen uit de statistieken die Home Assistant zelf per 5 minuten bijhoudt. Daardoor
kunnen we één keer per dag sturen, en gemiste dagen later alsnog.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later, async_track_time_change
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import const
from .const import (
    BATTERY_PAGE,
    CONF_BATTERY,
    CONF_CHARGED,
    CONF_DISCHARGED,
    CONF_EXPORT,
    CONF_IMPORT,
    CONF_KEY,
    CONF_SOC,
    DOMAIN,
    METERS,
    VERSION,
)

_LOGGER = logging.getLogger(__name__)

KEY_PATTERN = re.compile(r"sv1_[A-Za-z0-9_-]{43}")
QUARTER = 900
# Home Assistant bewaart standaard 10 dagen aan cijfers per 5 minuten.
HISTORY = timedelta(days=9)
MAX_ROWS = 900
ENERGY_UNITS = {"energy": "kWh"}
ISSUE_KEY = "battery_key_unknown"


class BatteryError(Exception):
    """Sturen of controleren lukte niet; code is een vertaalsleutel."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


async def _request(hass: HomeAssistant, method: str, path: str, key: str, json: Any = None) -> dict:
    session = async_get_clientsession(hass)
    try:
        async with asyncio.timeout(30):
            resp = await session.request(
                method,
                const.BATTERY_URL + path,
                json=json,
                headers={
                    "Authorization": f"Bearer {key}",
                    "User-Agent": f"HomeAssistant/{HA_VERSION} stroomvoorspeller-ha/{VERSION}",
                },
            )
            if resp.status == 401:
                raise BatteryError("key_unknown")
            if resp.status != 200:
                _LOGGER.warning("Ontvangstpunt gaf status %s", resp.status)
                raise BatteryError("rejected" if 400 <= resp.status < 429 else "cannot_connect")
            return await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise BatteryError("cannot_connect") from err


async def async_check_key(hass: HomeAssistant, key: str) -> None:
    """Kent het ontvangstpunt deze sleutel?"""
    await _request(hass, "GET", "/v1/sleutel", key)


def check_meters(hass: HomeAssistant, meters: dict[str, list[str]]) -> dict[str, str]:
    """Fouten per veld: elke sensor moet een oplopende teller zijn en maar één keer voorkomen."""
    errors: dict[str, str] = {}
    seen: set[str] = set()
    for field in METERS:
        for entity_id in meters.get(field) or []:
            state = hass.states.get(entity_id)
            if state is None:
                errors.setdefault(field, "not_found")
            elif state.attributes.get("state_class") not in ("total", "total_increasing"):
                errors.setdefault(field, "no_counter")
            elif entity_id in seen:
                errors.setdefault(field, "used_twice")
            seen.add(entity_id)
    return errors


async def async_energy_defaults(hass: HomeAssistant) -> dict[str, list[str]]:
    """Sensoren uit het Energie-dashboard, als dat is ingesteld."""
    found: dict[str, list[str]] = {field: [] for field in METERS}
    soc: list[str] = []
    try:
        from homeassistant.components.energy.data import async_get_manager

        manager = await async_get_manager(hass)
        sources = (manager.data or {}).get("energy_sources", [])
    except Exception:  # noqa: BLE001 - alleen gemak: zonder voorinvullen werkt het ook
        _LOGGER.debug("Energie-dashboard niet gelezen", exc_info=True)
        return {}

    def add(field: str, value: Any) -> None:
        if isinstance(value, str) and hass.states.get(value) and value not in found[field]:
            found[field].append(value)

    for source in sources:
        if source.get("type") == "grid":
            add(CONF_IMPORT, source.get("stat_energy_from"))
            add(CONF_EXPORT, source.get("stat_energy_to"))
            # Oudere vorm van het Energie-dashboard.
            for flow in source.get("flow_from") or []:
                add(CONF_IMPORT, flow.get("stat_energy_from"))
            for flow in source.get("flow_to") or []:
                add(CONF_EXPORT, flow.get("stat_energy_to"))
        elif source.get("type") == "battery":
            for name in ("stat_energy_to", "stat_energy_from_grid", "stat_energy_from_solar"):
                add(CONF_CHARGED, source.get(name))
            for name in ("stat_energy_from", "stat_energy_to_home", "stat_energy_to_grid"):
                add(CONF_DISCHARGED, source.get(name))
            if source.get("stat_soc") and hass.states.get(source["stat_soc"]):
                soc.append(source["stat_soc"])
    if len(soc) == 1:
        found[CONF_SOC] = soc
    return {field: ids for field, ids in found.items() if ids}


def build_rows(
    stats: dict[str, list[dict[str, Any]]], config: dict[str, Any], after: float
) -> list[list[Any]]:
    """Van statistieken per 5 minuten naar één regel per kwartier.

    Een rij van 14:10 bevat de stand aan het eind van die 5 minuten, dus om 14:15. "sum" loopt
    door als een meter wordt vervangen of op nul begint; daarom gebruiken we niet de stand zelf.
    """
    at: dict[str, dict[int, float]] = {}
    for stat_id, rows in stats.items():
        kind = "mean" if stat_id == config.get(CONF_SOC) else "sum"
        at[stat_id] = {
            int(row["start"]) + 300: row[kind] for row in rows if row.get(kind) is not None
        }
    first = config[CONF_IMPORT][0]
    result: list[list[Any]] = []
    for moment in sorted(at.get(first, {})):
        if moment % QUARTER or moment <= after:
            continue
        row: list[Any] = [moment]
        for field in METERS:
            values = [at.get(entity_id, {}).get(moment) for entity_id in config[field]]
            if None in values:
                break
            row.append(max(0.0, round(sum(values), 3)))
        else:
            soc = at.get(config.get(CONF_SOC) or "", {}).get(moment)
            row.append(None if soc is None else min(100, max(0, round(soc))))
            result.append(row)
    return result


class BatteryLink:
    """Stuurt elke nacht de standen van de vorige dag."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.config: dict[str, Any] = dict(entry.options[CONF_BATTERY])
        self.last_reading: datetime | None = None
        self.last_error: str | None = None
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.battery.{entry.entry_id}")
        self._lock = asyncio.Lock()
        self._unsub: list[CALLBACK_TYPE] = []
        self._listeners: list[Callable[[], None]] = []

    async def async_start(self) -> None:
        """Laatste stand terughalen en het nachtelijke bericht plannen."""
        saved = await self._store.async_load() or {}
        # Andere sleutel of andere sensoren: opnieuw beginnen.
        if saved.get("config") == self._fingerprint():
            self.last_reading = dt_util.utc_from_timestamp(saved["last"])
        # Willekeurig moment, zodat niet alle installaties tegelijk sturen.
        minute = random.randint(15, 179)
        self._unsub.append(
            async_track_time_change(
                self.hass, self._async_scheduled, hour=minute // 60, minute=minute % 60,
                second=random.randint(0, 59),
            )
        )
        self._unsub.append(async_at_started(self.hass, self._async_catch_up))

    @callback
    def async_stop(self) -> None:
        for unsub in self._unsub:
            unsub()
        self._unsub.clear()

    @callback
    def async_add_listener(self, update: Callable[[], None]) -> CALLBACK_TYPE:
        self._listeners.append(update)
        return lambda: self._listeners.remove(update)

    def _fingerprint(self) -> str:
        # Alleen het eind van de sleutel: de hele sleutel hoeft niet op een tweede plek te staan.
        return "|".join([self.config[CONF_KEY][-6:], *(",".join(self.config[f]) for f in METERS)])

    async def _async_catch_up(self, _hass: HomeAssistant) -> None:
        """Na een herstart: sturen als de vorige nacht gemist is, meteen als er nog nooit iets ging."""
        if self.last_reading is None:
            await self._async_scheduled()
        elif self.last_reading < dt_util.start_of_local_day() - timedelta(minutes=15):
            self._unsub.append(
                async_call_later(self.hass, random.randint(60, 600), self._async_scheduled)
            )

    async def _async_scheduled(self, _now: datetime | None = None) -> None:
        try:
            await self.async_send()
        except BatteryError as err:
            # Nog nooit iets verstuurd: de gebruiker zit te wachten, dus niet tot vannacht uitstellen.
            if self.last_reading is None and err.code in ("no_statistics", "cannot_connect"):
                _LOGGER.info("Eerste meterstanden nog niet verstuurd (%s); over 15 minuten opnieuw", err.code)
                self._unsub.append(async_call_later(self.hass, QUARTER, self._async_scheduled))
                return
            _LOGGER.warning("Meterstanden sturen mislukt (%s); volgende nacht opnieuw", err.code)

    async def async_send(self) -> int:
        """Alles sturen wat nog niet gestuurd is. Geeft het aantal kwartieren terug."""
        async with self._lock:
            try:
                sent = await self._async_send()
            except BatteryError as err:
                self.last_error = err.code
                if err.code == "key_unknown":
                    ir.async_create_issue(
                        self.hass, DOMAIN, ISSUE_KEY, is_fixable=False,
                        severity=ir.IssueSeverity.WARNING, translation_key=ISSUE_KEY,
                        translation_placeholders={"url": BATTERY_PAGE}, learn_more_url=BATTERY_PAGE,
                    )
                raise
            else:
                self.last_error = None
                ir.async_delete_issue(self.hass, DOMAIN, ISSUE_KEY)
                return sent
            finally:
                for update in list(self._listeners):
                    update()

    async def _async_send(self) -> int:
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import statistics_during_period

        now = dt_util.utcnow()
        start = max(now - HISTORY, self.last_reading or now - HISTORY)
        ids = {entity_id for field in METERS for entity_id in self.config[field]}
        if self.config.get(CONF_SOC):
            ids.add(self.config[CONF_SOC])
        try:
            stats = await get_instance(self.hass).async_add_executor_job(
                statistics_during_period, self.hass, start - timedelta(minutes=10), None, ids,
                "5minute", ENERGY_UNITS, {"sum", "mean"},
            )
        except KeyError as err:  # recorder staat uit
            raise BatteryError("no_recorder") from err
        rows = build_rows(stats, self.config, self.last_reading.timestamp() if self.last_reading else 0)
        if not rows:
            # De knop 2 keer binnen een kwartier is geen fout; een dag lang niets wel.
            if self.last_reading and now - self.last_reading < timedelta(hours=1):
                return 0
            raise BatteryError("no_statistics")
        for i in range(0, len(rows), MAX_ROWS):
            part = rows[i : i + MAX_ROWS]
            await _request(
                self.hass, "POST", "/v1/standen", self.config[CONF_KEY],
                {"v": 1, "bron": f"ha/{VERSION}", "standen": part},
            )
            self.last_reading = dt_util.utc_from_timestamp(part[-1][0])
            await self._store.async_save(
                {"config": self._fingerprint(), "last": part[-1][0]}
            )
        return len(rows)
