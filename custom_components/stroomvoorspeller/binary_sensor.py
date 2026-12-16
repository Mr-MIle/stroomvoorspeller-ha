"""Binary sensors voor de Stroomvoorspeller-integratie."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import StroomvoorspellerConfigEntry
from .entity import Context, StroomDescription, StroomEntity
from .prices import wait_signal

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class StroomBinaryDescription(StroomDescription, BinarySensorEntityDescription):
    """Beschrijving van een binary sensor."""


CHEAP_LEVELS = ("negative", "very_cheap", "cheap")


def _cheap(ctx: Context) -> bool | None:
    hour = ctx.feed.hour_at(ctx.now)
    if hour is None or hour.level is None:
        return None
    return hour.level in CHEAP_LEVELS


def _cheap_attrs(ctx: Context) -> dict[str, Any]:
    hour = ctx.feed.hour_at(ctx.now)
    if hour is None:
        return {}
    return {
        "level": hour.level,
        "price": ctx.all_in(hour),
        "week_average_all_in": ctx.feed.week_average_all_in,
    }


def _wait(ctx: Context) -> bool | None:
    signal = wait_signal(ctx.feed, ctx.now, ctx.markup)
    return signal["wait"] if signal else None


def _wait_attrs(ctx: Context) -> dict[str, Any]:
    signal = wait_signal(ctx.feed, ctx.now, ctx.markup)
    if signal is None:
        return {}
    return {k: v for k, v in signal.items() if k != "wait"}


BINARY_SENSORS: tuple[StroomBinaryDescription, ...] = (
    StroomBinaryDescription(
        key="cheap_now",
        translation_key="cheap_now",
        value_fn=_cheap,
        attrs_fn=_cheap_attrs,
    ),
    StroomBinaryDescription(
        key="wait_pays_off",
        translation_key="wait_pays_off",
        value_fn=_wait,
        attrs_fn=_wait_attrs,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: StroomvoorspellerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(StroomBinarySensor(coordinator, d) for d in BINARY_SENSORS)


class StroomBinarySensor(StroomEntity, BinarySensorEntity):
    """Binary sensor die zijn waarde uit de feed haalt."""

    entity_description: StroomBinaryDescription

    @property
    def is_on(self) -> bool | None:
        ctx = self._build_context()
        return self.entity_description.value_fn(ctx) if ctx else None
