"""Haalt ha-v2.json op en houdt het bij."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_MARKUP,
    CONF_SUPPLIER,
    DOMAIN,
    FEED_URL,
    SUPPLIER_AVERAGE,
    SUPPLIER_CUSTOM,
    VERSION,
)
from .battery import BatteryLink
from .prices import Feed, next_interval, parse_feed

_LOGGER = logging.getLogger(__name__)

# Begint met "HomeAssistant/", zodat de site het als HA herkent, en bevat
# "stroomvoorspeller-ha/<versie>", zodat de integratie apart geteld wordt.
USER_AGENT = f"HomeAssistant/{HA_VERSION} stroomvoorspeller-ha/{VERSION}"

type StroomvoorspellerConfigEntry = ConfigEntry[StroomvoorspellerCoordinator]


async def async_fetch_feed(hass: HomeAssistant) -> Feed:
    """Eén keer ha-v2.json ophalen en inlezen."""
    session = async_get_clientsession(hass)
    async with asyncio.timeout(30):
        resp = await session.get(
            FEED_URL,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )
        resp.raise_for_status()
        raw = await resp.json(content_type=None)
    return parse_feed(raw)


class StroomvoorspellerCoordinator(DataUpdateCoordinator[Feed]):
    """Coordinator voor de prijzen."""

    config_entry: StroomvoorspellerConfigEntry

    def __init__(self, hass: HomeAssistant, entry: StroomvoorspellerConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(hours=1),
        )
        self.battery: BatteryLink | None = None

    async def _async_update_data(self) -> Feed:
        try:
            feed = await async_fetch_feed(self.hass)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise UpdateFailed(f"ophalen van {FEED_URL} mislukt: {err}") from err
        except ValueError as err:
            raise UpdateFailed(f"ha-v2.json onbruikbaar: {err}") from err
        self.update_interval = next_interval(dt_util.utcnow(), feed)
        return feed

    @property
    def settings(self) -> dict:
        """Instellingen, waarbij opties voorgaan op de oorspronkelijke keuze."""
        return {**self.config_entry.data, **self.config_entry.options}

    @property
    def supplier_id(self) -> str:
        return self.settings.get(CONF_SUPPLIER, SUPPLIER_AVERAGE)

    @property
    def supplier_name(self) -> str:
        if self.supplier_id == SUPPLIER_CUSTOM:
            return "Eigen opslag"
        supplier = self.data.suppliers.get(self.supplier_id) if self.data else None
        return supplier.name if supplier else "Algemeen gemiddelde"

    @property
    def markup(self) -> float:
        """Opslag per kWh excl. btw voor de gekozen leverancier."""
        settings = self.settings
        if self.supplier_id == SUPPLIER_CUSTOM:
            return float(settings.get(CONF_MARKUP, 0.0))
        if self.data:
            supplier = self.data.suppliers.get(self.supplier_id)
            if supplier is None:
                supplier = self.data.suppliers.get(SUPPLIER_AVERAGE)
            if supplier is not None:
                return supplier.markup_per_kwh
        return 0.0
