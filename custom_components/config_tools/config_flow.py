"""The config flow of the integration: one step with no option."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import DOMAIN, TITLE


class ConfigToolsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set the integration up.

    The manifest allows one config entry, so Home Assistant itself refuses a second one.
    """

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the step, and make the entry when the user confirms it."""
        if user_input is None:
            return self.async_show_form(step_id="user")
        return self.async_create_entry(title=TITLE, data={})
