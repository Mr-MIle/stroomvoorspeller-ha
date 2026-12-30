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
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.util import dt as dt_util

from .const import PRICE_LEVELS
from .coordinator import StroomvoorspellerConfigEntry
from .entity import Context, StroomDescription, StroomEntity, device_info
from .prices import (
    TZ,
    Hour,
    expected_day,
    forecast_days,
    next_negative_period,
    probable_negative_forecast,
)

PRICE_UNIT = f"{CURRENCY_EURO}/{UnitOfEnergy.KILO_WATT_HOUR}"

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class StroomSensorDescription(StroomDescription, SensorEntityDescription):
    """Sensorbeschrijving."""


# --- vaste prijzen (v0.1) ----------------------------------------------------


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
        "supplier": ctx.supplier,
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


def _which(ctx: Context, which: str) -> list[Hour] | None:
    return ctx.day(ctx.today if which == "today" else ctx.tomorrow)


def _average(which: str) -> Callable[[Context], float | None]:
    def fn(ctx: Context) -> float | None:
        hours = _which(ctx, which)
        if not hours:
            return None
        return round(sum(ctx.all_in(h) for h in hours) / len(hours), 5)

    return fn


def _extreme(which: str, cheapest: bool):
    def pick(ctx: Context) -> Hour | None:
        hours = _which(ctx, which)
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

    return value, attrs


def _negative(which: str) -> Callable[[Context], int | None]:
    def fn(ctx: Context) -> int | None:
        hours = _which(ctx, which)
        if hours is None:
            return None
        return sum(1 for h in hours if h.market < 0)

    return fn


def _negative_attrs(which: str) -> Callable[[Context], dict[str, Any]]:
    def fn(ctx: Context) -> dict[str, Any]:
        hours = _which(ctx, which)
        if hours is None:
            return {}
        neg = [h for h in hours if h.market < 0]
        return {
            "all_in_negative_hours": sum(1 for h in hours if ctx.all_in(h) < 0),
            "first_start": neg[0].start.isoformat() if neg else None,
            "last_end": neg[-1].end.isoformat() if neg else None,
        }

    return fn


# --- voorspelling (v0.2) -----------------------------------------------------


def _expected_tomorrow(ctx: Context) -> float | None:
    item = expected_day(ctx.feed, ctx.tomorrow, ctx.markup)
    return item["average"] if item else None


def _expected_tomorrow_attrs(ctx: Context) -> dict[str, Any]:
    item = expected_day(ctx.feed, ctx.tomorrow, ctx.markup)
    if item is None:
        return {}
    return {k: item[k] for k in ("date", "source", "low", "high") if k in item}


def _first_forecast_day(ctx: Context) -> dict[str, Any] | None:
    for item in forecast_days(ctx.feed, ctx.markup):
        if item["hours"] >= 23:
            return item
    return None


def _forecast_value(ctx: Context) -> float | None:
    item = _first_forecast_day(ctx)
    return item["average"] if item else None


def _forecast_attrs(ctx: Context) -> dict[str, Any]:
    first = _first_forecast_day(ctx)
    feed = ctx.feed
    return {
        "date": first["date"] if first else None,
        "low": first["low"] if first else None,
        "high": first["high"] if first else None,
        "model_version": feed.forecast_model,
        "forecast_generated": feed.forecast_generated.isoformat() if feed.forecast_generated else None,
        "days": forecast_days(feed, ctx.markup),
        "hours": [
            {
                "start": h.start.isoformat(),
                "market": h.market,
                "low": h.low,
                "high": h.high,
                "all_in": feed.price(h.start, h.market, ctx.markup),
                "all_in_low": feed.price(h.start, h.low, ctx.markup),
                "all_in_high": feed.price(h.start, h.high, ctx.markup),
                "p_negative": h.p_negative,
                "level": feed.forecast_level(h),
            }
            for h in feed.forecast
        ],
    }


def _next_negative(ctx: Context) -> datetime | None:
    period = next_negative_period(ctx.feed, ctx.now)
    return period["start"] if period else None


def _next_negative_attrs(ctx: Context) -> dict[str, Any]:
    period = next_negative_period(ctx.feed, ctx.now)
    probable = probable_negative_forecast(ctx.feed)
    attrs: dict[str, Any] = {
        "end": period["end"].isoformat() if period else None,
        "hours": period["hours"] if period else 0,
        "lowest_market": period["lowest_market"] if period else None,
        "forecast_probable_start": probable.start.isoformat() if probable else None,
        "forecast_probability": probable.p_negative if probable else None,
    }
    return attrs


_cheap_today = _extreme("today", True)
_pricey_today = _extreme("today", False)
_cheap_tomorrow = _extreme("tomorrow", True)
_pricey_tomorrow = _extreme("tomorrow", False)


def _price(key: str, fn, attrs=None, precision: int = 3, **kw) -> StroomSensorDescription:
    return StroomSensorDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=PRICE_UNIT,
        suggested_display_precision=precision,
        value_fn=fn,
        attrs_fn=attrs,
        **kw,
    )


def _timestamp(key: str, pair) -> StroomSensorDescription:
    value, attrs = pair
    return StroomSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=value,
        attrs_fn=attrs,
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
    _timestamp("cheapest_hour_today", _cheap_today),
    _timestamp("most_expensive_hour_today", _pricey_today),
    _timestamp("cheapest_hour_tomorrow", _cheap_tomorrow),
    _timestamp("most_expensive_hour_tomorrow", _pricey_tomorrow),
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
    _price("expected_price_tomorrow", _expected_tomorrow, _expected_tomorrow_attrs),
    _price("forecast", _forecast_value, _forecast_attrs),
    StroomSensorDescription(
        key="next_negative_period",
        translation_key="next_negative_period",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=_next_negative,
        attrs_fn=_next_negative_attrs,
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
    if coordinator.battery:
        async_add_entities(
            [BatterySentSensor(entry), SavedYesterdaySensor(entry), SavedMonthSensor(entry)]
        )


class BatterySentSensor(SensorEntity):
    """Tot wanneer de meterstanden verstuurd zijn."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "battery_sent"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: StroomvoorspellerConfigEntry) -> None:
        self._link = entry.runtime_data.battery
        self._attr_unique_id = f"{entry.entry_id}_battery_sent"
        self._attr_device_info = device_info(entry.entry_id)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._link.async_add_listener(self.async_write_ha_state))

    @property
    def native_value(self) -> datetime | None:
        return self._link.last_reading

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"last_error": self._link.last_error}


class SavedSensor(SensorEntity):
    """Basis voor de besparing van je batterij, in euro."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = CURRENCY_EURO
    _attr_suggested_display_precision = 2

    def __init__(self, entry: StroomvoorspellerConfigEntry) -> None:
        self._link = entry.runtime_data.battery
        self._attr_unique_id = f"{entry.entry_id}_{self._attr_translation_key}"
        self._attr_device_info = device_info(entry.entry_id)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._link.async_add_listener(self.async_write_ha_state))
        # Elk uur opnieuw, zodat "gisteren" en "deze maand" na middernacht kloppen.
        self.async_on_remove(
            async_track_time_change(self.hass, self._tick, minute=0, second=5)
        )

    @callback
    def _tick(self, _now: datetime) -> None:
        self.async_write_ha_state()

    @property
    def _yesterday(self) -> date:
        return dt_util.utcnow().astimezone(TZ).date() - timedelta(days=1)

    def _days(self) -> dict[str, dict[str, float]]:
        raise NotImplementedError

    @property
    def native_value(self) -> float | None:
        days = self._days()
        return round(sum(d["saved"] for d in days.values()), 2) if days else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        days = self._days()
        return {
            "charged_kwh": round(sum(d["charged"] for d in days.values()), 2),
            "discharged_kwh": round(sum(d["discharged"] for d in days.values()), 2),
            "days": len(days),
        }


class SavedYesterdaySensor(SavedSensor):
    """Bespaard gisteren. Onbekend tot de dag 's nachts is uitgerekend."""

    _attr_translation_key = "battery_saved_yesterday"

    def _days(self) -> dict[str, dict[str, float]]:
        key = self._yesterday.isoformat()
        return {key: self._link.days[key]} if key in self._link.days else {}


class SavedMonthSensor(SavedSensor):
    """Bespaard in de maand van gisteren; op de 1e zie je dus nog de hele vorige maand."""

    _attr_translation_key = "battery_saved_month"

    def _days(self) -> dict[str, dict[str, float]]:
        month = self._yesterday.isoformat()[:7]
        return {day: v for day, v in self._link.days.items() if day.startswith(month)}


class StroomSensor(StroomEntity, SensorEntity):
    """Een sensor die zijn waarde uit de feed haalt."""

    entity_description: StroomSensorDescription

    @property
    def native_value(self) -> Any:
        ctx = self._build_context()
        return self.entity_description.value_fn(ctx) if ctx else None
