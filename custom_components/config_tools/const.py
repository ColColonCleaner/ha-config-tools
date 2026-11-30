"""The constants of the integration."""

from __future__ import annotations

DOMAIN = "config_tools"
# The title of the integration's one config entry.
TITLE = "Config Tools"
# Each tool name starts with the integration's domain and two underscores. Home Assistant
# asks for that prefix of a tool that an integration adds to a tool set.
TOOL_PREFIX = f"{DOMAIN}__"
