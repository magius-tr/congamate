"""Configuration flow for CongaMate, including legacy YAML import."""
from __future__ import annotations
import os
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD
from .const import DOMAIN, CONF_EMAIL, CONF_ANIMATE


class CongaMateConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """One CongaMate account per Home Assistant installation."""
    VERSION = 1

    async def async_step_import(self, user_input):
        await self.async_set_unique_id("congamate_account")
        self._abort_if_unique_id_configured()
        # Preserve explicit YAML options. Environment credentials stay in env.
        return self.async_create_entry(title="CongaMate", data=dict(user_input))

    async def async_step_user(self, user_input=None):
        await self.async_set_unique_id("congamate_account")
        self._abort_if_unique_id_configured()
        errors = {}
        if user_input is not None:
            email = user_input.get(CONF_EMAIL) or os.environ.get("CONGA_EMAIL")
            password = user_input.get(CONF_PASSWORD) or os.environ.get("CONGA_PASSWORD")
            if email and password:
                return self.async_create_entry(title="CongaMate", data=user_input)
            errors["base"] = "missing_credentials"
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Optional(CONF_EMAIL): str,
                vol.Optional(CONF_PASSWORD): str,
                vol.Optional(CONF_ANIMATE, default=False): bool,
            }),
            errors=errors,
        )
