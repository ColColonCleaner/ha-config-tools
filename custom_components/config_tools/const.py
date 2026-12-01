"""The integration's constants."""

from __future__ import annotations

DOMAIN = "config_tools"
# The integration's config entry title. The integration has one entry.
TITLE = "Config Tools"
# Each tool name starts with the integration's domain and two underscores. Home Assistant
# asks for that prefix of a tool that an integration adds to a tool set.
TOOL_PREFIX = f"{DOMAIN}__"
# The MCP server serves the API prompt only through prompts/get, and gives the model no
# instructions with the tools (components/mcp_server/server.py). So each write tool's
# description and each dry run's next text ask for the user's word (finding D4).
SHOW_TEXT = (
    "Show this dry run to the user, and make the change only after the user agrees."
)
SHOW_PLAN_TEXT = "Show this plan to the user, and convert only after the user agrees."
