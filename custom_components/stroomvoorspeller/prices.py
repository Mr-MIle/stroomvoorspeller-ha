"""Inlezen van ha-v2.json en de prijsberekening.

Dit bestand gebruikt bewust geen Home Assistant-code, zodat het los te testen is.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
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
    # Per jaar wat je bij teruglevering bovenop de marktprijs krijgt (of betaalt, als het negatief is).
    feed_in: dict[int, float] = field(default_factory=dict)

    def feed_in_for(self, year: int) -> float:
        """Het bedrag van dit jaar, anders van het laatste jaar ervoor."""
        known = [y for y in self.feed_in if y <= year]
        return self.feed_in[max(known)] if known else 0.0


@dataclass(frozen=True)
class Hour:
    """Eén uur day-ahead."""

    start: datetime
    end: datetime
    market: float
    level: str | None


@dataclass(frozen=True)
class ForecastHour:
    """Eén uur uit de voorspelling (na het laatste day-ahead-uur)."""

    start: datetime
    end: datetime
    market: float
    low: float
    high: float
    p_negative: float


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
    forecast: list[ForecastHour] = field(default_factory=list)
    forecast_model: str | None = None
    forecast_generated: datetime | None = None

    def price(self, start: datetime, market: float, markup: float) -> float:
        """All-in prijs voor een willekeurige marktprijs op dit moment."""
        return round((market + markup + self.energy_tax(start)) * self.vat_factor, 5)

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
        return self.price(hour.start, hour.market, markup)

    def forecast_level(self, hour: ForecastHour) -> str | None:
        """Prijsniveau van een voorspeld uur, met dezelfde regel als de vaste uren in de feed.

        De site rekent met de gemiddelde opslag, zodat het niveau niet van je leverancier afhangt.
        """
        average = self.suppliers.get("average")
        if average is None:
            return None
        price = self.price(hour.start, hour.market, average.markup_per_kwh)
        if price < 0:
            return "negative"
        week = self.week_average_all_in
        if week is None:
            return None
        if price < week * 0.70:
            return "very_cheap"
        if price < week * 0.90:
            return "cheap"
        if price > week * 1.30:
            return "very_pricey"
        if price > week * 1.10:
            return "pricey"
        return "normal"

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
                feed_in={
                    int(year): float(value)
                    for year, value in (item.get("feed_in_per_kwh") or {}).items()
                    if value is not None
                },
            )
        except (AttributeError, KeyError, TypeError, ValueError):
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

    forecast: list[ForecastHour] = []
    info = raw.get("forecast_info") or {}
    if info.get("available", True):
        for item in raw.get("forecast") or []:
            try:
                start = _parse_time(item["start"])
                forecast.append(
                    ForecastHour(
                        start=start,
                        end=start + HOUR,
                        market=float(item["market"]),
                        low=float(item.get("low", item["market"])),
                        high=float(item.get("high", item["market"])),
                        p_negative=float(item.get("p_negative") or 0.0),
                    )
                )
            except (KeyError, TypeError, ValueError):
                continue
        forecast.sort(key=lambda h: h.start)
        # Alleen uren ná de vaste day-ahead-prijzen.
        if hours:
            forecast = [h for h in forecast if h.start >= hours[-1].end]
    forecast_generated = None
    if info.get("generated_at"):
        try:
            forecast_generated = _parse_time(info["generated_at"])
        except ValueError:
            forecast_generated = None

    week = raw.get("week_average_all_in")
    return Feed(
        forecast=forecast,
        forecast_model=info.get("model_version"),
        forecast_generated=forecast_generated,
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


# --- Voorspelling en signalen (v0.2) ---------------------------------------

# Wachten loont pas als het verwachte uur minstens zoveel goedkoper is
# (marktprijs, excl. btw). 1 ct/kWh is ongeveer 1,2 ct all-in.
WAIT_MARGIN = 0.01


def forecast_days(feed: Feed, markup: float) -> list[dict]:
    """Per dag de verwachte all-in prijs (gemiddelde, band) en het verwachte aantal negatieve uren."""
    days: dict[date, list[ForecastHour]] = {}
    for h in feed.forecast:
        days.setdefault(h.start.astimezone(TZ).date(), []).append(h)
    out = []
    for day, hours in sorted(days.items()):
        n = len(hours)
        cheapest = min(hours, key=lambda h: (h.market, h.start))
        out.append(
            {
                "date": day.isoformat(),
                "hours": n,
                "average": round(sum(feed.price(h.start, h.market, markup) for h in hours) / n, 5),
                "low": round(sum(feed.price(h.start, h.low, markup) for h in hours) / n, 5),
                "high": round(sum(feed.price(h.start, h.high, markup) for h in hours) / n, 5),
                "cheapest_start": cheapest.start.isoformat(),
                "cheapest": feed.price(cheapest.start, cheapest.market, markup),
                "expected_negative_hours": round(sum(h.p_negative for h in hours), 1),
            }
        )
    return out


def expected_day(feed: Feed, day: date, markup: float) -> dict | None:
    """Verwachte all-in daggemiddelde: vaste prijzen als die er zijn, anders de voorspelling."""
    if feed.day_complete(day):
        hours = feed.hours_on(day)
        avg = round(sum(feed.all_in(h, markup) for h in hours) / len(hours), 5)
        return {"date": day.isoformat(), "source": "day_ahead", "average": avg, "low": avg, "high": avg}
    for item in forecast_days(feed, markup):
        if item["date"] == day.isoformat():
            # Een dag die maar half in de voorspelling zit, is geen daggemiddelde.
            if item["hours"] < 23:
                return None
            return {"source": "forecast", **item}
    return None


def wait_signal(feed: Feed, now: datetime, markup: float) -> dict | None:
    """Loont het om te wachten op de dagen ná de bekende prijzen?

    Vergelijkt het goedkoopste nog komende uur met vaste prijzen met het
    goedkoopste voorspelde uur. Voorzichtig: het voorspelde uur telt met de
    bovenkant van de onzekerheidsband, en moet WAIT_MARGIN goedkoper zijn.
    """
    known = [h for h in feed.hours if h.end > now]
    if not known or not feed.forecast:
        return None
    best_known = min(known, key=lambda h: (h.market, h.start))
    best_cautious = min(feed.forecast, key=lambda h: (h.high, h.start))
    best_expected = min(feed.forecast, key=lambda h: (h.market, h.start))
    return {
        "wait": best_cautious.high < best_known.market - WAIT_MARGIN,
        "probably_cheaper_later": best_expected.market < best_known.market - WAIT_MARGIN,
        "best_known_start": best_known.start.isoformat(),
        "best_known_price": feed.all_in(best_known, markup),
        "best_forecast_start": best_expected.start.isoformat(),
        "best_forecast_price": feed.price(best_expected.start, best_expected.market, markup),
        "best_forecast_price_high": feed.price(best_expected.start, best_expected.high, markup),
        "cautious_forecast_start": best_cautious.start.isoformat(),
        "cautious_forecast_price": feed.price(best_cautious.start, best_cautious.high, markup),
        "forecast_until": feed.forecast[-1].end.isoformat(),
    }


def next_negative_period(feed: Feed, now: datetime) -> dict | None:
    """De eerstvolgende aaneengesloten reeks uren met een negatieve beursprijs (vaste prijzen)."""
    run: list[Hour] = []
    for h in feed.hours:
        if h.end <= now:
            continue
        if h.market < 0:
            if run and run[-1].end != h.start:
                break
            run.append(h)
        elif run:
            break
    if not run:
        return None
    return {
        "start": run[0].start,
        "end": run[-1].end,
        "hours": len(run),
        "lowest_market": min(h.market for h in run),
    }


def probable_negative_forecast(feed: Feed, threshold: float = 0.5) -> ForecastHour | None:
    """Eerste voorspelde uur met minstens deze kans op een negatieve beursprijs."""
    for h in feed.forecast:
        if h.p_negative >= threshold:
            return h
    return None


# --- Planning (v0.3) -----------------------------------------------------------
# Dezelfde regels als de blueprints goedkoopste-blok.yaml en auto-laden.yaml op
# stroomvoorspeller.nl: alleen vaste day-ahead-prijzen, nooit een uur dat al
# voorbij is, en wachten zolang de prijzen tot de deadline nog niet bekend zijn.


def _hour_floor(moment: datetime) -> datetime:
    return moment.replace(minute=0, second=0, microsecond=0)


def _known_enough(hours_known: int, start: datetime, deadline: datetime) -> bool:
    """Zijn (bijna) alle uren tot de deadline bekend? Eén uur speling, zoals de blueprints."""
    needed = int((deadline - start).total_seconds() // 3600)
    return hours_known >= needed - 1


def cheapest_block(
    feed: Feed, now: datetime, duration: int, deadline: datetime, markup: float
) -> dict:
    """Goedkoopste aaneengesloten blok van `duration` uur dat vóór `deadline` klaar is."""
    current = _hour_floor(now)
    usable = [h for h in feed.hours if h.start >= current and h.start < deadline]
    known = len(usable)
    best: list[Hour] | None = None
    best_sum = 0.0
    for i in range(len(usable) - duration + 1):
        block = usable[i : i + duration]
        if block[-1].end > deadline:
            continue
        if any(block[j + 1].start != block[j].end for j in range(len(block) - 1)):
            continue
        total = sum(h.market for h in block)
        if best is None or total < best_sum:
            best, best_sum = block, total
    complete = _known_enough(known, current, deadline)
    # Laatste kans: nu starten is nog net op tijd klaar.
    last_chance = deadline - HOUR <= current + duration * HOUR <= deadline + HOUR - timedelta(seconds=1)

    if best is not None and complete:
        status = "start_now" if best[0].start == current else "wait"
    elif last_chance:
        status = "start_now"
    elif best is None and complete:
        status = "no_block"
    else:
        status = "wait"

    result: dict = {
        "status": status,
        "start_now": status == "start_now",
        "prices_complete": complete,
        "deadline": deadline.isoformat(),
        "duration_hours": duration,
    }
    if best is not None:
        prices = [feed.all_in(h, markup) for h in best]
        result.update(
            start=best[0].start.isoformat(),
            end=best[-1].end.isoformat(),
            average_price=round(sum(prices) / len(prices), 5),
            hours=[{"start": h.start.isoformat(), "price": p} for h, p in zip(best, prices)],
        )
    return result


def charging_plan(
    feed: Feed,
    now: datetime,
    energy_kwh: float,
    power_kw: float,
    deadline: datetime,
    markup: float,
) -> dict:
    """De goedkoopste losse uren om `energy_kwh` te laden met `power_kw` vóór `deadline`."""
    if power_kw <= 0:
        raise ValueError("power_kw moet groter dan 0 zijn")
    needed = max(0, math.ceil(round(energy_kwh / power_kw, 6)))
    current = _hour_floor(now)
    usable = [h for h in feed.hours if h.start >= current and h.end <= deadline]
    complete = _known_enough(len(usable), current, deadline)
    hours_left = int((deadline - current).total_seconds() // 3600)

    if complete:
        chosen = sorted(usable, key=lambda h: (h.market, h.start))[:needed]
        charge_now = any(h.start == current for h in chosen)
    else:
        # Nog niet alles bekend: alvast de goedkoopste bekende uren tonen, maar
        # alleen nu laden als er geen tijd meer is om te wachten.
        chosen = sorted(usable, key=lambda h: (h.market, h.start))[:needed]
        charge_now = needed > 0 and hours_left <= needed

    chosen.sort(key=lambda h: h.start)
    plan = []
    remaining = energy_kwh
    cost = 0.0
    for h in chosen:
        kwh = min(power_kw, remaining)
        remaining -= kwh
        price = feed.all_in(h, markup)
        cost += kwh * price
        plan.append({"start": h.start.isoformat(), "end": h.end.isoformat(), "price": price, "kwh": round(kwh, 3)})

    return {
        "charge_now": charge_now,
        "prices_complete": complete,
        "hours_needed": needed,
        "hours_available": len(usable),
        "enough_time": len(usable) >= needed or not complete,
        "deadline": deadline.isoformat(),
        "estimated_cost": round(cost, 2),
        "average_price": round(cost / (energy_kwh - remaining), 5) if energy_kwh - remaining > 0 else None,
        "hours": plan,
    }


def next_deadline(now: datetime, at: time) -> datetime:
    """Het eerstvolgende moment op dit tijdstip (Nederlandse tijd), strikt na nu."""
    local = now.astimezone(TZ)
    candidate = datetime.combine(local.date(), at, TZ)
    if candidate <= local:
        candidate = datetime.combine(local.date() + timedelta(days=1), at, TZ)
    return candidate
