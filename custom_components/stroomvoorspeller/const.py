"""Constanten voor de Stroomvoorspeller-integratie."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "stroomvoorspeller"
VERSION: Final = "0.6.0"

FEED_URL: Final = "https://stroomvoorspeller.nl/data/ha-v2.json"
ARCHIVE_URL: Final = "https://stroomvoorspeller.nl/data/archief15/{month}.json"
DOCS_URL: Final = "https://stroomvoorspeller.nl/home-assistant"

CARD_URL: Final = "/stroomvoorspeller/stroomvoorspeller-card.js"

CONF_SUPPLIER: Final = "supplier"
CONF_MARKUP: Final = "markup"

SUPPLIER_AVERAGE: Final = "average"
SUPPLIER_CUSTOM: Final = "custom"

ATTRIBUTION: Final = "Data van stroomvoorspeller.nl (CC-BY 4.0)"

PRICE_LEVELS: Final = [
    "negative",
    "very_cheap",
    "cheap",
    "normal",
    "pricey",
    "very_pricey",
]

# --- batterij koppelen (v0.4) ---
# Ontvangstpunt voor meterstanden. Leeg = de koppeling is nog niet open; het menu toont hem dan niet.
BATTERY_URL: Final = "https://batterij.ontvangstpunt.workers.dev"
BATTERY_PAGE: Final = "https://stroomvoorspeller.nl/batterij-besparing"

CONF_BATTERY: Final = "battery"
CONF_KEY: Final = "key"
CONF_IMPORT: Final = "grid_import"
CONF_EXPORT: Final = "grid_export"
CONF_CHARGED: Final = "charged"
CONF_DISCHARGED: Final = "discharged"
CONF_SOC: Final = "soc"
# Volgorde van de tellers in een bericht aan het ontvangstpunt.
METERS: Final = (CONF_IMPORT, CONF_EXPORT, CONF_CHARGED, CONF_DISCHARGED)
