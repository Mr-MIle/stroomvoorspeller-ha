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
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from . import const
from .battery import (
    KEY_PATTERN,
    BatteryError,
    async_check_key,
    async_energy_defaults,
    check_meters,
)
from .const import (
    BATTERY_PAGE,
    CONF_BATTERY,
    CONF_KEY,
    CONF_MARKUP,
    CONF_SOC,
    CONF_SUPPLIER,
    DOMAIN,
    METERS,
    SUPPLIER_AVERAGE,
    SUPPLIER_CUSTOM,
)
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

METER_SELECTOR = EntitySelector(
    EntitySelectorConfig(domain="sensor", device_class="energy", multiple=True)
)
# De koppelcode is een geheim: afgeschermd, en zonder dat de browser een opgeslagen wachtwoord invult.
KEY_SELECTOR = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="new-password")
)
SOC_SELECTOR = EntitySelector(EntitySelectorConfig(domain="sensor", device_class="battery"))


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
    """Andere leverancier kiezen of een batterij koppelen."""

    def _save(self, changes: dict[str, Any], drop: str | None = None) -> ConfigFlowResult:
        """Opties worden in hun geheel vervangen, dus de rest gaat mee."""
        data = {**self.config_entry.options, **changes}
        data.pop(drop, None)
        return self.async_create_entry(data=data)

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        linked = CONF_BATTERY in self.config_entry.options
        if not const.BATTERY_URL and not linked:
            return await self.async_step_supplier()
        menu = ["supplier", "battery"] + (["battery_off"] if linked else [])
        return self.async_show_menu(step_id="init", menu_options=menu)

    async def async_step_supplier(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        current = {**self.config_entry.data, **self.config_entry.options}
        if user_input is not None and CONF_SUPPLIER in user_input:
            if user_input[CONF_SUPPLIER] == SUPPLIER_CUSTOM:
                return await self.async_step_custom()
            return self._save({CONF_SUPPLIER: user_input[CONF_SUPPLIER]})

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
        return self.async_show_form(step_id="supplier", data_schema=schema)

    async def async_step_custom(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        current = {**self.config_entry.data, **self.config_entry.options}
        if user_input is not None and CONF_MARKUP in user_input:
            return self._save(
                {CONF_SUPPLIER: SUPPLIER_CUSTOM, CONF_MARKUP: float(user_input[CONF_MARKUP])}
            )
        schema = vol.Schema(
            {vol.Required(CONF_MARKUP, default=float(current.get(CONF_MARKUP, 0.02))): MARKUP_SELECTOR}
        )
        return self.async_show_form(step_id="custom", data_schema=schema)

    async def async_step_battery(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Sleutel plakken en sensoren kiezen."""
        errors: dict[str, str] = {}
        saved = self.config_entry.options.get(CONF_BATTERY)
        if user_input is not None:
            # Ook goed als iemand de hele link plakt in plaats van alleen de sleutel.
            # Leeg gelaten: de opgeslagen sleutel blijft.
            match = KEY_PATTERN.search(user_input.get(CONF_KEY) or (saved or {}).get(CONF_KEY, ""))
            errors = check_meters(self.hass, user_input)
            if match is None:
                errors[CONF_KEY] = "key_invalid"
            elif not errors:
                try:
                    await async_check_key(self.hass, match[0])
                except BatteryError as err:
                    errors[CONF_KEY if err.code == "key_unknown" else "base"] = err.code
            if not errors:
                return self._save({CONF_BATTERY: {**user_input, CONF_KEY: match[0]}})
            suggested = user_input
        elif saved is not None:
            # De opgeslagen sleutel gaat niet terug naar het scherm.
            suggested = {k: v for k, v in saved.items() if k != CONF_KEY}
        else:
            found = await async_energy_defaults(self.hass)
            suggested = {k: v[0] if k == CONF_SOC else v for k, v in found.items()}

        schema = vol.Schema(
            {
                (vol.Optional if saved else vol.Required)(CONF_KEY): KEY_SELECTOR,
                **{vol.Required(field): METER_SELECTOR for field in METERS},
                vol.Optional(CONF_SOC): SOC_SELECTOR,
            }
        )
        return self.async_show_form(
            step_id="battery",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
            description_placeholders={"url": BATTERY_PAGE},
        )

    async def async_step_battery_off(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self._save({}, drop=CONF_BATTERY)
        return self.async_show_form(
            step_id="battery_off",
            data_schema=vol.Schema({}),
            description_placeholders={"url": BATTERY_PAGE},
        )
