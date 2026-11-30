"""Config Tools: tools that read and change what the UI of Home Assistant edits.

The tools join the tool set "Home Assistant", which Home Assistant offers to an
administrator's AI model, and which its integration Model Context Protocol serves to an
MCP client. Home Assistant finds the tools in llm.py, and asks that file for each request.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set the integration up.

    The entry holds no data. llm.py offers the tools while the entry is loaded.
    """
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the entry. llm.py then offers no tool."""
    return True
