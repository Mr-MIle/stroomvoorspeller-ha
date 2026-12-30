"""De dashboardkaart: wordt hij geserveerd en geladen?"""

from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.stroomvoorspeller.const import CARD_URL, DOMAIN, VERSION


async def test_card_served_and_loaded(hass: HomeAssistant, hass_client_no_auth) -> None:
    assert await async_setup_component(hass, DOMAIN, {})
    client = await hass_client_no_auth()
    resp = await client.get(CARD_URL)
    assert resp.status == 200
    assert 'customElements.define("stroomvoorspeller-card"' in await resp.text()
    assert f"{CARD_URL}?v={VERSION}" in hass.data[DATA_EXTRA_MODULE_URL].urls
