"""Instellen via de UI: leverancier kiezen of een eigen opslag invullen."""

from __future__ import annotations

import logging
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import CONF_MARKUP, CONF_SUPPLIER, DOMAIN, SUPPLIER_AVERAGE, SUPPLIER_CUSTOM
from .coordinator import async_fetch_feed
from .prices import Feed

_LOGGER = logging.getLogger(__name__)

MARKUP_SELECTOR = NumberSelector(
    NumberSelectorConfig(
        min=-0.1,
        max=0.5,
        step="any",
        mode=NumberSelectorMode.BOX,
        unit_of_measurement="EUR/kWh",
    )
)


def _supplier_selector(feed: Feed) -> SelectSelector:
    suppliers = sorted(
        feed.suppliers.values(),
        key=lambda s: (s.id != SUPPLIER_AVERAGE, s.name.lower()),
    )
    options = [
        SelectOptionDict(value=s.id, label=f"{s.name} (opslag € {s.markup_per_kwh:.4f}/kWh)")
        for s in suppliers
    ]
    options.append(SelectOptionDict(value=SUPPLIER_CUSTOM, label="Eigen opslag invullen"))
    return SelectSelector(
        SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
    )


async def _fetch(flow: ConfigFlow | OptionsFlow) -> Feed | None:
    try:
        return await async_fetch_feed(flow.hass)
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        _LOGGER.warning("ha-v2.json ophalen mislukt: %s", err)
        return None


class StroomvoorspellerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Config flow."""

    VERSION = 1

    def __init__(self) -> None:
        self._supplier: str | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        errors: dict[str, str] = {}
        if user_input is not None and CONF_SUPPLIER in user_input:
            self._supplier = user_input[CONF_SUPPLIER]
            if self._supplier == SUPPLIER_CUSTOM:
                return await self.async_step_custom()
            return self.async_create_entry(
                title="Stroomvoorspeller", data={CONF_SUPPLIER: self._supplier}
            )

        feed = await _fetch(self)
        if feed is None:
            errors["base"] = "cannot_connect"
            return self.async_show_form(step_id="user", data_schema=vol.Schema({}), errors=errors)

        schema = vol.Schema(
            {vol.Required(CONF_SUPPLIER, default=SUPPLIER_AVERAGE): _supplier_selector(feed)}
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_custom(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None and CONF_MARKUP in user_input:
            return self.async_create_entry(
                title="Stroomvoorspeller",
                data={CONF_SUPPLIER: SUPPLIER_CUSTOM, CONF_MARKUP: float(user_input[CONF_MARKUP])},
            )
        schema = vol.Schema({vol.Required(CONF_MARKUP, default=0.02): MARKUP_SELECTOR})
        return self.async_show_form(step_id="custom", data_schema=schema)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return StroomvoorspellerOptionsFlow()


class StroomvoorspellerOptionsFlow(OptionsFlow):
    """Later een andere leverancier kiezen."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        current = {**self.config_entry.data, **self.config_entry.options}
        if user_input is not None and CONF_SUPPLIER in user_input:
            if user_input[CONF_SUPPLIER] == SUPPLIER_CUSTOM:
                return await self.async_step_custom()
            return self.async_create_entry(data={CONF_SUPPLIER: user_input[CONF_SUPPLIER]})

        feed = await _fetch(self)
        if feed is None:
            return self.async_abort(reason="cannot_connect")
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SUPPLIER, default=current.get(CONF_SUPPLIER, SUPPLIER_AVERAGE)
                ): _supplier_selector(feed)
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)

    async def async_step_custom(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        current = {**self.config_entry.data, **self.config_entry.options}
        if user_input is not None and CONF_MARKUP in user_input:
            return self.async_create_entry(
                data={CONF_SUPPLIER: SUPPLIER_CUSTOM, CONF_MARKUP: float(user_input[CONF_MARKUP])}
            )
        schema = vol.Schema(
            {vol.Required(CONF_MARKUP, default=float(current.get(CONF_MARKUP, 0.02))): MARKUP_SELECTOR}
        )
        return self.async_show_form(step_id="custom", data_schema=schema)
