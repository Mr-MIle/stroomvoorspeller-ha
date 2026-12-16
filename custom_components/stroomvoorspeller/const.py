"""Constanten voor de Stroomvoorspeller-integratie."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "stroomvoorspeller"
VERSION: Final = "0.2.0"

FEED_URL: Final = "https://stroomvoorspeller.nl/data/ha-v2.json"
DOCS_URL: Final = "https://stroomvoorspeller.nl/home-assistant"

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
