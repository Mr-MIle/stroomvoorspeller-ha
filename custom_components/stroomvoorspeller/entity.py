"""Gedeelde basis voor alle entiteiten."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import ATTRIBUTION, DOCS_URL, DOMAIN, VERSION
from .coordinator import StroomvoorspellerCoordinator
from .prices import TZ, Feed, Hour

# Grote lijsten niet in de database opslaan (recorder-limiet 16 kB).
BIG_ATTRIBUTES = frozenset(
    {"today", "tomorrow", "raw_today", "raw_tomorrow", "days", "hours"}
)


@dataclass(frozen=True)
class Context:
    """Wat een entiteit nodig heeft om zijn waarde te bepalen."""

    feed: Feed
    markup: float
    now: datetime
    supplier: str = ""

    @property
    def today(self) -> date:
        return self.now.astimezone(TZ).date()

    @property
    def tomorrow(self) -> date:
        return self.today + timedelta(days=1)

    def all_in(self, hour: Hour) -> float:
        return self.feed.all_in(hour, self.markup)

    def day(self, day: date) -> list[Hour] | None:
        """Uren van een dag, of None als die dag nog niet compleet is."""
        if not self.feed.day_complete(day):
            return None
        return self.feed.hours_on(day)


@dataclass(frozen=True, kw_only=True)
class StroomDescription(EntityDescription):
    """Beschrijving met de functies die waarde en attributen berekenen."""

    value_fn: Callable[[Context], Any]
    attrs_fn: Callable[[Context], dict[str, Any]] | None = None


def device_info(entry_id: str) -> DeviceInfo:
    """Alle entiteiten horen bij één apparaat."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry_id)},
        name="Stroomvoorspeller",
        manufacturer="stroomvoorspeller.nl",
        model="Day-ahead stroomprijzen NL",
        sw_version=VERSION,
        entry_type=DeviceEntryType.SERVICE,
        configuration_url=DOCS_URL,
    )


class StroomEntity(CoordinatorEntity[StroomvoorspellerCoordinator]):
    """Basis: apparaat, attributie en elk kwartier opnieuw rekenen."""

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION
    _unrecorded_attributes = BIG_ATTRIBUTES
    entity_description: StroomDescription

    def __init__(
        self, coordinator: StroomvoorspellerCoordinator, description: StroomDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{description.key}"
        self._attr_device_info = device_info(entry_id)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # Elk kwartier opnieuw berekenen (het hele uur zit erbij), zonder op te halen.
        self.async_on_remove(
            async_track_time_change(self.hass, self._tick, minute=[0, 15, 30, 45], second=1)
        )

    @callback
    def _tick(self, _now: datetime) -> None:
        self.async_write_ha_state()

    def _build_context(self) -> Context | None:
        if self.coordinator.data is None:
            return None
        return Context(
            feed=self.coordinator.data,
            markup=self.coordinator.markup,
            now=dt_util.utcnow(),
            supplier=self.coordinator.supplier_name,
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        ctx = self._build_context()
        if ctx is None or self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(ctx) or None
