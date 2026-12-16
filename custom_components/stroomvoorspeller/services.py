"""Acties: goedkoopste blok en laadplan."""

from __future__ import annotations

from datetime import datetime, time

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import StroomvoorspellerCoordinator
from .prices import TZ, charging_plan, cheapest_block, next_deadline

SERVICE_CHEAPEST_BLOCK = "cheapest_block"
SERVICE_CHARGING_PLAN = "charging_plan"

ATTR_DURATION = "duration"
ATTR_READY_BY = "ready_by"
ATTR_ENERGY = "energy"
ATTR_POWER = "power"

CHEAPEST_BLOCK_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_DURATION): vol.All(vol.Coerce(int), vol.Range(min=1, max=24)),
        vol.Required(ATTR_READY_BY): cv.string,
    }
)

CHARGING_PLAN_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENERGY): vol.All(vol.Coerce(float), vol.Range(min=0, max=500)),
        vol.Required(ATTR_POWER): vol.All(vol.Coerce(float), vol.Range(min=0.1, max=100)),
        vol.Required(ATTR_READY_BY): cv.string,
    }
)


def _coordinator(hass: HomeAssistant) -> StroomvoorspellerCoordinator:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return entry.runtime_data
    raise ServiceValidationError(
        translation_domain=DOMAIN, translation_key="not_loaded"
    )


def _deadline(value: str, now: datetime) -> datetime:
    """`ready_by` is een tijd ("07:00", eerstvolgende keer) of een datum en tijd."""
    parsed_time = dt_util.parse_time(value)
    if parsed_time is not None:
        return next_deadline(now, time(parsed_time.hour, parsed_time.minute))
    parsed = dt_util.parse_datetime(value)
    if parsed is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="invalid_ready_by",
            translation_placeholders={"value": value},
        )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=TZ)
    if parsed <= now:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="ready_by_in_past",
            translation_placeholders={"value": value},
        )
    return parsed


def async_setup_services(hass: HomeAssistant) -> None:
    """Acties registreren (één keer, bij het laden van het domein)."""

    async def handle_cheapest_block(call: ServiceCall) -> ServiceResponse:
        coordinator = _coordinator(hass)
        now = dt_util.utcnow()
        deadline = _deadline(call.data[ATTR_READY_BY], now)
        return cheapest_block(
            coordinator.data, now, call.data[ATTR_DURATION], deadline, coordinator.markup
        )

    async def handle_charging_plan(call: ServiceCall) -> ServiceResponse:
        coordinator = _coordinator(hass)
        now = dt_util.utcnow()
        deadline = _deadline(call.data[ATTR_READY_BY], now)
        return charging_plan(
            coordinator.data,
            now,
            call.data[ATTR_ENERGY],
            call.data[ATTR_POWER],
            deadline,
            coordinator.markup,
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_CHEAPEST_BLOCK,
        handle_cheapest_block,
        schema=CHEAPEST_BLOCK_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CHARGING_PLAN,
        handle_charging_plan,
        schema=CHARGING_PLAN_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
