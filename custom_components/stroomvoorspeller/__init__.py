"""Stroomvoorspeller: Nederlandse day-ahead stroomprijzen in Home Assistant."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .coordinator import StroomvoorspellerConfigEntry, StroomvoorspellerCoordinator
from .services import async_setup_services

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Acties registreren."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: StroomvoorspellerConfigEntry) -> bool:
    """Integratie instellen."""
    coordinator = StroomvoorspellerCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: StroomvoorspellerConfigEntry) -> bool:
    """Integratie verwijderen."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_options_updated(hass: HomeAssistant, entry: StroomvoorspellerConfigEntry) -> None:
    """Andere leverancier gekozen: sensoren meteen herberekenen, zonder opnieuw op te halen."""
    entry.runtime_data.async_update_listeners()
