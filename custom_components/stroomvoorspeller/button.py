"""Knop om de meterstanden meteen te sturen, alleen als er een batterij gekoppeld is."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .battery import BatteryError
from .const import DOMAIN
from .coordinator import StroomvoorspellerConfigEntry
from .entity import device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: StroomvoorspellerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    if entry.runtime_data.battery:
        async_add_entities([SendButton(entry)])


class SendButton(ButtonEntity):
    """Meterstanden nu versturen."""

    _attr_has_entity_name = True
    _attr_translation_key = "send_battery"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: StroomvoorspellerConfigEntry) -> None:
        self._link = entry.runtime_data.battery
        self._attr_unique_id = f"{entry.entry_id}_send_battery"
        self._attr_device_info = device_info(entry.entry_id)

    async def async_press(self) -> None:
        try:
            await self._link.async_send()
        except BatteryError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key=f"battery_{err.code}"
            ) from err
