import logging
import time
from zoneinfo import ZoneInfo
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import DOMAIN, CONF_EMAIL, CONF_PASSWORD, CONF_REALTIME_INTERVAL, DEFAULT_REALTIME_INTERVAL, CONF_BATTERY_HTTP, DEFAULT_BATTERY_HTTP
from .const import CONF_LOCAL_HOST, CONF_LOCAL_PAIR
from .local import read_pair, map_pair, validate_host
from .api import FelicitySolarAPI, create_felicity_client_session

_LOGGER = logging.getLogger(__name__)

DATA_SCHEMA = vol.Schema({
    vol.Required(CONF_EMAIL): selector.TextSelector(
        selector.TextSelectorConfig(type=selector.TextSelectorType.EMAIL)
    ),
    vol.Required(CONF_PASSWORD): selector.TextSelector(
        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
    ),
})


class FelicitySolarConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Felicity Solar."""
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry):
        """Get the options flow for this handler."""
        return FelicitySolarOptionsFlowHandler()

    async def async_step_user(self, user_input=None):
        """Handle the initial setup step."""
        errors = {}

        if user_input is not None:
            email = user_input[CONF_EMAIL]
            password = user_input[CONF_PASSWORD]

            try:
                # Authenticate with the account before discovering its devices
                async with create_felicity_client_session(self.hass) as session:
                    api = FelicitySolarAPI(email, password, session)
                    await api.initialize()

                return self.async_create_entry(
                    title=email,
                    data=user_input
                )
            except Exception as err:
                _LOGGER.error(
                    f"Failed to authenticate with Felicity Solar: {err}")
                errors["base"] = "invalid_auth"

        # Show the form (with red errors if authentication failed)
        return self.async_show_form(
            step_id="user",
            data_schema=DATA_SCHEMA,
            errors=errors
        )

    async def async_step_reauth(self, entry_data=None):
        """Perform reauth upon an authentication error."""
        self._reauth_entry = self.hass.config_entries.async_get_entry(self.context.get("entry_id"))
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        """Dialog that informs the user that reauth is required."""
        errors = {}
        if not hasattr(self, "_reauth_entry") or self._reauth_entry is None:
            self._reauth_entry = self.hass.config_entries.async_get_entry(self.context.get("entry_id"))

        email = self._reauth_entry.data.get(CONF_EMAIL, "") if self._reauth_entry else ""

        if user_input is not None and self._reauth_entry:
            new_password = user_input[CONF_PASSWORD]
            try:
                async with create_felicity_client_session(self.hass) as session:
                    api = FelicitySolarAPI(email, new_password, session)
                    await api.initialize()

                self.hass.config_entries.async_update_entry(
                    self._reauth_entry,
                    data={
                        **self._reauth_entry.data,
                        CONF_PASSWORD: new_password,
                    },
                )
                await self.hass.config_entries.async_reload(self._reauth_entry.entry_id)
                return self.async_abort(reason="reauth_successful")
            except Exception as err:
                _LOGGER.error("Re-authentication failed for %s: %s", email, err)
                errors["base"] = "invalid_auth"

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({
                vol.Required(CONF_PASSWORD): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
            }),
            description_placeholders={"email": email},
            errors=errors,
        )



class FelicitySolarOptionsFlowHandler(config_entries.OptionsFlow):
    """Handle options flow for Felicity Solar."""

    async def async_step_init(self, user_input=None):
        """Manage the options."""
        errors = {}
        if user_input is not None:
            options = dict(user_input)
            host = (options.pop(CONF_LOCAL_HOST, "") or "").strip()
            options.pop(CONF_LOCAL_PAIR, None)
            if not host:
                return self.async_create_entry(title="", data=options)
            try:
                host = validate_host(host)
                entry = self.config_entry
                binding = entry.options.get(CONF_LOCAL_PAIR)
                if not binding or entry.options.get(CONF_LOCAL_HOST) != host:
                    coordinator = self.hass.data[DOMAIN][entry.entry_id]
                    inv, bat = await read_pair(host)
                    inv_sn, bat_sn = str(inv["DevSN"]), str(bat["DevSN"])
                    if inv_sn == bat_sn or set(coordinator.api.devices) != {inv_sn, bat_sn}:
                        raise ValueError("Serial mismatch or multiple pairs")
                    meta = coordinator.api.devices[inv_sn]
                    collector = meta.get("collectorSn2") or meta.get("collectorSn")
                    if not collector:
                        raise ValueError("Unknown collector")
                    binding = {"inverter": inv_sn, "battery": bat_sn,
                               "model": meta.get("deviceModel") or "IVGM15KLP3G1",
                               "collector": str(collector)}
                    map_pair((inv, bat), binding, ZoneInfo(self.hass.config.time_zone), time.time())
                options.update({CONF_LOCAL_HOST: host, CONF_LOCAL_PAIR: binding})
                return self.async_create_entry(title="", data=options)
            except (ValueError, KeyError, TypeError, IndexError, OSError, OverflowError):
                errors[CONF_LOCAL_HOST] = "local_unavailable"

        current_interval = self.config_entry.options.get(
            CONF_REALTIME_INTERVAL,
            self.config_entry.data.get(CONF_REALTIME_INTERVAL, DEFAULT_REALTIME_INTERVAL)
        )

        return self.async_show_form(
            step_id="init",
            errors=errors,
            data_schema=vol.Schema({
                vol.Optional(CONF_LOCAL_HOST, description={"suggested_value":
                    (user_input or self.config_entry.options).get(CONF_LOCAL_HOST, "")}):
                    selector.TextSelector(),
                vol.Required(CONF_REALTIME_INTERVAL, default=current_interval): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=2,
                        max=60,
                        step=1,
                        unit_of_measurement="s",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(CONF_BATTERY_HTTP, default=self.config_entry.options.get(
                    CONF_BATTERY_HTTP, DEFAULT_BATTERY_HTTP)): selector.BooleanSelector(),
            }),
        )
