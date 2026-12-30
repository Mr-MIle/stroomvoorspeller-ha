"""Stroomvoorspeller: Nederlandse day-ahead stroomprijzen in Home Assistant."""

from __future__ import annotations

from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .battery import BatteryLink
from .const import CARD_URL, CONF_BATTERY, DOMAIN, VERSION
from .coordinator import StroomvoorspellerConfigEntry, StroomvoorspellerCoordinator
from .services import async_setup_services

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Acties en de dashboardkaart registreren."""
    async_setup_services(hass)
    card = Path(__file__).parent / "www" / "stroomvoorspeller-card.js"
    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(card), True)])
    # De versie in het adres zorgt dat browsers na een update de nieuwe kaart ophalen.
    add_extra_js_url(hass, f"{CARD_URL}?v={VERSION}")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: StroomvoorspellerConfigEntry) -> bool:
    """Integratie instellen."""
    coordinator = StroomvoorspellerCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    if entry.options.get(CONF_BATTERY):
        coordinator.battery = BatteryLink(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    if coordinator.battery:
        entry.async_on_unload(coordinator.battery.async_stop)
        await coordinator.battery.async_start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: StroomvoorspellerConfigEntry) -> bool:
    """Integratie verwijderen."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_options_updated(hass: HomeAssistant, entry: StroomvoorspellerConfigEntry) -> None:
    """Andere leverancier: meteen herberekenen, zonder opnieuw op te halen. Andere koppeling: herladen."""
    link = entry.runtime_data.battery
    if (link.config if link else None) != entry.options.get(CONF_BATTERY):
        await hass.config_entries.async_reload(entry.entry_id)
        return
    entry.runtime_data.async_update_listeners()
