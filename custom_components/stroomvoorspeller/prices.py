"""Inlezen van ha-v2.json en de prijsberekening.

Dit bestand gebruikt bewust geen Home Assistant-code, zodat het los te testen is.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Amsterdam")
HOUR = timedelta(hours=1)


@dataclass(frozen=True)
class Supplier:
    """Een leverancier uit tariffs.suppliers."""

    id: str
    name: str
    markup_per_kwh: float


@dataclass(frozen=True)
class Hour:
    """Eén uur day-ahead."""

    start: datetime
    end: datetime
    market: float
    level: str | None


@dataclass
class Feed:
    """De inhoud van ha-v2.json die de integratie gebruikt."""

    generated: datetime
    day_ahead_until: datetime
    hours: list[Hour]
    vat_factor: float
    tax_by_year: dict[int, float]
    week_average_all_in: float | None
    suppliers: dict[str, Supplier] = field(default_factory=dict)

    def energy_tax(self, moment: datetime) -> float:
        """Energiebelasting per kWh (excl. btw) voor het jaar van dit moment."""
        year = moment.astimezone(TZ).year
        if year in self.tax_by_year:
            return self.tax_by_year[year]
        # Onbekend jaar: neem het dichtstbijzijnde bekende jaar.
        closest = min(self.tax_by_year, key=lambda y: abs(y - year))
        return self.tax_by_year[closest]

    def all_in(self, hour: Hour, markup: float) -> float:
        """Consumentenprijs incl. btw: (markt + opslag + energiebelasting) x btw."""
        price = (hour.market + markup + self.energy_tax(hour.start)) * self.vat_factor
        return round(price, 5)

    def hour_at(self, moment: datetime) -> Hour | None:
        """Het uur waar dit moment in valt."""
        for hour in self.hours:
            if hour.start <= moment < hour.end:
                return hour
        return None

    def hours_on(self, day: date) -> list[Hour]:
        """Alle uren die op deze kalenderdag (Nederlandse tijd) beginnen."""
        return [h for h in self.hours if h.start.astimezone(TZ).date() == day]

    def day_complete(self, day: date) -> bool:
        """True als de day-ahead-prijzen voor deze hele dag bekend zijn."""
        next_midnight = datetime.combine(day + timedelta(days=1), datetime.min.time(), TZ)
        return bool(self.hours_on(day)) and self.day_ahead_until >= next_midnight


def _parse_time(value: Any) -> datetime:
    moment = datetime.fromisoformat(str(value))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=TZ)
    return moment


def parse_feed(raw: Any) -> Feed:
    """Zet ha-v2.json om in een Feed. Geeft ValueError bij een onbruikbaar bestand."""
    if not isinstance(raw, dict):
        raise ValueError("ha-v2.json is geen JSON-object")
    if raw.get("schema_version") != 2:
        raise ValueError(f"onverwachte schema_version: {raw.get('schema_version')}")

    try:
        starts_markets = [
            (_parse_time(item["start"]), float(item["market"]), item.get("level"))
            for item in raw["day_ahead"]
        ]
    except (KeyError, TypeError, ValueError) as err:
        raise ValueError(f"day_ahead is onleesbaar: {err}") from err
    starts_markets.sort(key=lambda x: x[0])

    hours: list[Hour] = []
    for i, (start, market, level) in enumerate(starts_markets):
        end = starts_markets[i + 1][0] if i + 1 < len(starts_markets) else start + HOUR
        # Een gat in de reeks: houd het uur op één uur lang.
        if end - start > HOUR:
            end = start + HOUR
        hours.append(Hour(start=start, end=end, market=market, level=level))

    tariffs = raw.get("tariffs") or {}
    tax = raw.get("tax") or {}
    try:
        vat_factor = float(tariffs.get("vat_factor", tax.get("vat_factor")))
        tax_by_year = {
            int(tariffs.get("year", tax.get("year"))): float(
                tariffs.get("energy_tax_per_kwh", tax.get("energy_tax_per_kwh"))
            )
        }
    except (TypeError, ValueError) as err:
        raise ValueError(f"belasting of btw ontbreekt: {err}") from err
    next_year = tariffs.get("next_year") or {}
    if "year" in next_year and "energy_tax_per_kwh" in next_year:
        tax_by_year[int(next_year["year"])] = float(next_year["energy_tax_per_kwh"])

    suppliers: dict[str, Supplier] = {}
    for item in tariffs.get("suppliers") or []:
        try:
            supplier = Supplier(
                id=str(item["id"]),
                name=str(item["name"]),
                markup_per_kwh=float(item["markup_per_kwh"]),
            )
        except (KeyError, TypeError, ValueError):
            continue
        suppliers[supplier.id] = supplier
    if "average" not in suppliers and "average_markup_per_kwh" in tax:
        suppliers["average"] = Supplier(
            "average", "Algemeen gemiddelde", float(tax["average_markup_per_kwh"])
        )

    until_raw = raw.get("day_ahead_until")
    day_ahead_until = (
        _parse_time(until_raw)
        if until_raw
        else (hours[-1].end if hours else _parse_time(raw["generated"]))
    )

    week = raw.get("week_average_all_in")
    return Feed(
        generated=_parse_time(raw.get("generated")),
        day_ahead_until=day_ahead_until,
        hours=hours,
        vat_factor=vat_factor,
        tax_by_year=tax_by_year,
        week_average_all_in=float(week) if week is not None else None,
        suppliers=suppliers,
    )


def next_interval(now: datetime, feed: Feed | None) -> timedelta:
    """Hoe lang tot de volgende ophaalactie.

    De prijzen voor morgen komen rond 13:00. Tussen 12:45 en 15:00 halen we elk
    kwartier op zolang morgen nog niet compleet is; verder elk uur. Dat is
    ongeveer 25 verzoeken per dag in plaats van 48.
    """
    local = now.astimezone(TZ)
    window = (local.hour, local.minute) >= (12, 45) and local.hour < 15
    tomorrow = local.date() + timedelta(days=1)
    if window and (feed is None or not feed.day_complete(tomorrow)):
        return timedelta(minutes=15)
    return timedelta(hours=1)
