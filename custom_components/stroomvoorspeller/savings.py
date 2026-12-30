"""Wat bespaarde je batterij? Hetzelfde rekenmodel als stroomvoorspeller.nl/batterij-besparing.

Per kwartier trekken we de batterij van de meter af. Het verschil in kosten is de besparing.
Dit bestand gebruikt bewust geen Home Assistant-code, zodat het los te testen is.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

QUARTER = 900
MAX_GAP = 3700  # hooguit een uur zonder standen; een groter gat telt niet mee
MAX_KWH = 20  # per kwartier; meer kan niet en is dus een sprong in de teller
RULES_FROM = 2027  # zonder salderen; oudere dagen rekenen we met deze regels
FULL_DAY = 92  # een dag telt pas als bijna alle 96 kwartieren er zijn (23 uur bij de zomertijd)


@dataclass(frozen=True)
class Tariff:
    """Bedragen in EUR per kWh, zonder btw. feed_in komt bij de marktprijs als je teruglevert."""

    markup: float
    energy_tax: float
    vat_factor: float
    feed_in: float

    def cost(self, price: float, imported: float, exported: float) -> float:
        return (
            imported * (price + self.markup + self.energy_tax) * self.vat_factor
            - exported * (price + self.feed_in)
        )


def parse_quarters(raw: Any) -> dict[int, tuple[float, str]]:
    """archief15/jjjj-mm.json: begin van het kwartier -> (EUR/kWh, datum in Nederland)."""
    prices: dict[int, tuple[float, str]] = {}
    for item in raw["prices"]:
        if isinstance(item.get("price"), (int, float)):
            start = int(datetime.fromisoformat(item["time"]).timestamp())
            prices[start] = (item["price"] / 1000, item["time"][:10])
    return prices


def without_battery(imported: float, exported: float, net: float) -> tuple[float, float]:
    """De meter zonder batterij. net = ontladen - geladen (kWh)."""
    if net >= 0:
        left = max(0.0, exported - net)
        return imported + net - (exported - left), left
    left = max(0.0, imported + net)
    return left, exported - net - (imported - left)


def day_savings(
    rows: list[list[Any]], prices: dict[int, tuple[float, str]], tariff: Tariff
) -> dict[str, dict[str, float]]:
    """Besparing per hele dag. rows: [tijd, afname, teruglevering, geladen, ontladen, ...] in kWh."""
    days: dict[str, dict[str, float]] = {}
    for a, b in zip(rows, rows[1:]):
        gap = b[0] - a[0]
        if gap <= 0 or gap > MAX_GAP:
            continue
        # Mist er een kwartier, dan verdelen we het verbruik gelijk.
        count = gap // QUARTER
        used = [(b[i] - a[i]) / count for i in range(1, 5)]
        if any(x < 0 or x > MAX_KWH for x in used):
            continue
        imported, exported, charged, discharged = used
        for k in range(count):
            quarter = prices.get(a[0] + k * QUARTER)
            if quarter is None:
                continue
            price, date = quarter
            before = tariff.cost(price, *without_battery(imported, exported, discharged - charged))
            day = days.setdefault(date, {"saved": 0.0, "charged": 0.0, "discharged": 0.0, "quarters": 0})
            day["saved"] += before - tariff.cost(price, imported, exported)
            day["charged"] += charged
            day["discharged"] += discharged
            day["quarters"] += 1
    return {
        date: {key: round(day[key], 4) for key in ("saved", "charged", "discharged")}
        for date, day in days.items()
        if day["quarters"] >= FULL_DAY
    }
