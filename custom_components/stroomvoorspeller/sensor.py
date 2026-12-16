"""Sensoren voor de Stroomvoorspeller-integratie."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import CURRENCY_EURO, EntityCategory, UnitOfEnergy, UnitOfTime
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import ATTRIBUTION, DOCS_URL, DOMAIN, PRICE_LEVELS, VERSION
from .coordinator import StroomvoorspellerConfigEntry, StroomvoorspellerCoordinator
from .prices import TZ, Feed, Hour

PRICE_UNIT = f"{CURRENCY_EURO}/{UnitOfEnergy.KILO_WATT_HOUR}"

PARALLEL_UPDATES = 0


@dataclass(frozen=True)
class Context:
    """Wat een sensor nodig heeft om zijn waarde te bepalen."""

    feed: Feed
    markup: float
    now: datetime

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
class StroomSensorDescription(SensorEntityDescription):
    """Beschrijving van een sensor met de functie die de waarde berekent."""

    value_fn: Callable[[Context], Any]
    attrs_fn: Callable[[Context], dict[str, Any]] | None = None


def _hour_dict(ctx: Context, hour: Hour) -> dict[str, Any]:
    return {
        "start": hour.start.isoformat(),
        "end": hour.end.isoformat(),
        "market": hour.market,
        "all_in": ctx.all_in(hour),
        "level": hour.level,
    }


def _raw(ctx: Context, day: date) -> list[dict[str, Any]]:
    """Formaat dat laadplanners (EV Smart Charging e.d.) verwachten."""
    return [
        {"start": h.start.isoformat(), "end": h.end.isoformat(), "value": ctx.all_in(h)}
        for h in ctx.feed.hours_on(day)
    ]


def _now_price(ctx: Context) -> float | None:
    hour = ctx.feed.hour_at(ctx.now)
    return ctx.all_in(hour) if hour else None


def _now_attrs(ctx: Context) -> dict[str, Any]:
    hour = ctx.feed.hour_at(ctx.now)
    return {
        "market": hour.market if hour else None,
        "level": hour.level if hour else None,
        "markup": ctx.markup,
        "energy_tax": ctx.feed.energy_tax(ctx.now),
        "vat_factor": ctx.feed.vat_factor,
        "current_price": ctx.all_in(hour) if hour else None,
        "raw_today": _raw(ctx, ctx.today),
        "raw_tomorrow": _raw(ctx, ctx.tomorrow),
        "today": [_hour_dict(ctx, h) for h in ctx.feed.hours_on(ctx.today)],
        "tomorrow": [_hour_dict(ctx, h) for h in ctx.feed.hours_on(ctx.tomorrow)],
        "tomorrow_available": ctx.feed.day_complete(ctx.tomorrow),
    }


def _market_now(ctx: Context) -> float | None:
    hour = ctx.feed.hour_at(ctx.now)
    return hour.market if hour else None


def _level_now(ctx: Context) -> str | None:
    hour = ctx.feed.hour_at(ctx.now)
    if hour is None or hour.level not in PRICE_LEVELS:
        return None
    return hour.level


def _level_attrs(ctx: Context) -> dict[str, Any]:
    return {"week_average_all_in": ctx.feed.week_average_all_in}


def _average(which: str) -> Callable[[Context], float | None]:
    def fn(ctx: Context) -> float | None:
        hours = ctx.day(ctx.today if which == "today" else ctx.tomorrow)
        if not hours:
            return None
        return round(sum(ctx.all_in(h) for h in hours) / len(hours), 5)

    return fn


def _extreme(which: str, cheapest: bool) -> Callable[[Context], datetime | None]:
    def pick(ctx: Context) -> Hour | None:
        hours = ctx.day(ctx.today if which == "today" else ctx.tomorrow)
        if not hours:
            return None
        # Bij gelijke prijs het vroegste uur. Opslag en belasting zijn binnen
        # een dag gelijk, dus sorteren op marktprijs geeft dezelfde volgorde.
        if cheapest:
            return min(hours, key=lambda h: (h.market, h.start))
        return max(hours, key=lambda h: (h.market, -h.start.timestamp()))

    def value(ctx: Context) -> datetime | None:
        hour = pick(ctx)
        return hour.start if hour else None

    def attrs(ctx: Context) -> dict[str, Any]:
        hour = pick(ctx)
        if hour is None:
            return {}
        return {"end": hour.end.isoformat(), "market": hour.market, "all_in": ctx.all_in(hour)}

    value.attrs = attrs  # type: ignore[attr-defined]
    return value


def _negative(which: str) -> Callable[[Context], int | None]:
    def fn(ctx: Context) -> int | None:
        hours = ctx.day(ctx.today if which == "today" else ctx.tomorrow)
        if hours is None:
            return None
        return sum(1 for h in hours if h.market < 0)

    return fn


def _negative_attrs(which: str) -> Callable[[Context], dict[str, Any]]:
    def fn(ctx: Context) -> dict[str, Any]:
        hours = ctx.day(ctx.today if which == "today" else ctx.tomorrow)
        if hours is None:
            return {}
        neg = [h for h in hours if h.market < 0]
        return {
            "all_in_negative_hours": sum(1 for h in hours if ctx.all_in(h) < 0),
            "first_start": neg[0].start.isoformat() if neg else None,
            "last_end": neg[-1].end.isoformat() if neg else None,
        }

    return fn


def _price(key: str, fn: Callable[[Context], Any], attrs=None, precision: int = 3, **kw) -> StroomSensorDescription:
    return StroomSensorDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=PRICE_UNIT,
        suggested_display_precision=precision,
        value_fn=fn,
        attrs_fn=attrs,
        **kw,
    )


def _timestamp(key: str, fn) -> StroomSensorDescription:
    return StroomSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=fn,
        attrs_fn=fn.attrs,
    )


SENSORS: tuple[StroomSensorDescription, ...] = (
    _price("price", _now_price, _now_attrs, state_class=SensorStateClass.MEASUREMENT),
    _price("market_price", _market_now, precision=4, state_class=SensorStateClass.MEASUREMENT),
    StroomSensorDescription(
        key="price_level",
        translation_key="price_level",
        device_class=SensorDeviceClass.ENUM,
        options=PRICE_LEVELS,
        value_fn=_level_now,
        attrs_fn=_level_attrs,
    ),
    _price("average_today", _average("today")),
    _price("average_tomorrow", _average("tomorrow")),
    _timestamp("cheapest_hour_today", _extreme("today", True)),
    _timestamp("most_expensive_hour_today", _extreme("today", False)),
    _timestamp("cheapest_hour_tomorrow", _extreme("tomorrow", True)),
    _timestamp("most_expensive_hour_tomorrow", _extreme("tomorrow", False)),
    StroomSensorDescription(
        key="negative_hours_today",
        translation_key="negative_hours_today",
        native_unit_of_measurement=UnitOfTime.HOURS,
        value_fn=_negative("today"),
        attrs_fn=_negative_attrs("today"),
    ),
    StroomSensorDescription(
        key="negative_hours_tomorrow",
        translation_key="negative_hours_tomorrow",
        native_unit_of_measurement=UnitOfTime.HOURS,
        value_fn=_negative("tomorrow"),
        attrs_fn=_negative_attrs("tomorrow"),
    ),
    StroomSensorDescription(
        key="data_generated",
        translation_key="data_generated",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda ctx: ctx.feed.generated,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: StroomvoorspellerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(StroomSensor(coordinator, description) for description in SENSORS)


class StroomSensor(CoordinatorEntity[StroomvoorspellerCoordinator], SensorEntity):
    """Een sensor die zijn waarde uit de feed haalt en elk uur bijwerkt."""

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION
    entity_description: StroomSensorDescription

    def __init__(
        self, coordinator: StroomvoorspellerCoordinator, description: StroomSensorDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name="Stroomvoorspeller",
            manufacturer="stroomvoorspeller.nl",
            model="Day-ahead stroomprijzen NL",
            sw_version=VERSION,
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=DOCS_URL,
        )
        self._unsub_hour: CALLBACK_TYPE | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # Op elk heel uur (en elk kwartier, voor de zekerheid rond zomertijd)
        # opnieuw berekenen, zonder opnieuw op te halen.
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
        )

    @property
    def native_value(self) -> Any:
        ctx = self._build_context()
        return self.entity_description.value_fn(ctx) if ctx else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        ctx = self._build_context()
        if ctx is None:
            return None
        attrs: dict[str, Any] = {}
        if self.entity_description.attrs_fn:
            attrs.update(self.entity_description.attrs_fn(ctx))
        if self.entity_description.key == "price":
            attrs["supplier"] = self.coordinator.supplier_name
        return attrs or None
