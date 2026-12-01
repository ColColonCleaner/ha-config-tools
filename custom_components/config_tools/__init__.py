"""Config Tools: tools that read and change what the UI of Home Assistant edits.

The tools join the tool set "Home Assistant", which Home Assistant offers to an
administrator's AI model, and which its integration Model Context Protocol serves to an
MCP client. Home Assistant finds the tools in llm.py, and asks that file for each request.
"""

from __future__ import annotations

import importlib

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Set the integration up.

    The entry holds no data. llm.py offers the tools while the entry is loaded. The
    setup imports llm.py and its tool modules, so a Home Assistant release that breaks
    one of their imports fails the entry, where the UI shows it. Without this import,
    Home Assistant caches the platform as missing and offers no tool, while the entry
    shows as loaded (finding B12).

    Core takes None as success, and accepts a boolean from a custom integration only
    as a deprecated form (config_entries.py, finding D7).
    """
    await hass.async_add_import_executor_job(
        importlib.import_module, f"{__package__}.llm"
    )


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Unload the entry. llm.py then offers no tool."""
