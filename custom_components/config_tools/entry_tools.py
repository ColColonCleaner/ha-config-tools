"""The tool for the config entries of Home Assistant.

It deletes one config entry: a helper, or one setup of an integration. The module
entries holds what the tool does.
"""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.llm import LLMContext, ToolResult

from .const import DOMAIN, SHOW_TEXT, TOOL_PREFIX
from .definitions import WriteRefused
from .entries import async_delete, async_plan_delete
from .records import RecordError
from .tools import CHANGE_CODE_TEXT, WRITES, CheckedTool

ENTRY_TEXT = (
    "The config entry's ID. An entry ID's short form also names it: the integration's "
    "domain, a colon and at least 4 characters from the entry ID's end, such as "
    "template:X001."
)
NO_HELPER_TEXT = (
    "This entry is no helper with its whole configuration in its options. It holds "
    "the setup of an integration, and the record keeps no value of that setup. Only a "
    "new integration setup makes this entry again."
)


def _refused(error: Exception) -> ToolResult:
    """Return the result of a call that changed nothing, with the reason."""
    return ToolResult(data={"error": str(error)}, error=True)


def _warnings(entry: dict[str, Any]) -> list[str]:
    """Return what a caller must know before the removal of this entry."""
    if entry["integration_type"] == "helper" and not entry["holds_setup_data"]:
        return []
    return [NO_HELPER_TEXT]


class DeleteConfigEntryTool(CheckedTool):
    """Delete one config entry, with its entities."""

    name = f"{TOOL_PREFIX}delete_config_entry"
    title = "Delete a config entry"
    description = (
        "Deletes one config entry: a helper, or one setup of an integration. Home "
        "Assistant removes the entry with each entity of it, and with each device "
        "that no other entry holds. A call with no change code is a dry run: it "
        "changes nothing, and returns the entry with its entities, its devices and a "
        "change code. To delete the entry, call again with the same entry and that "
        "change code. The call is refused when the entry changed after the dry run. A "
        "record file keeps the entry's options, which are the whole "
        "configuration of a helper. It keeps no setup data of an integration, such as "
        "a login. The tool does not delete the entry of its own integration. "
        + SHOW_TEXT
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = probatio.Schema(
        {
            probatio.Required("entry_id", description=ENTRY_TEXT): str,
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Plan the removal, and make it when the call holds the plan's change code."""
        given: str = arguments["entry_id"]
        code: str | None = arguments.get("change_code")
        try:
            if code is None:
                removal = await async_plan_delete(hass, given)
                planned: dict[str, Any] = {
                    "dry_run": True,
                    "entry": removal.now,
                    "state": removal.state,
                    "warnings": _warnings(removal.now),
                    "change_code": removal.code,
                    "next": f"{SHOW_TEXT} To delete this entry, call this tool again "
                    f"with the entry_id {removal.entry_id!r} and change_code "
                    f"{removal.code!r}.",
                }
                return ToolResult(data=planned)
            removed = await async_delete(
                hass, given, code, tool=self.name, context=llm_context.context
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        done: dict[str, Any] = {
            "done": removed.gone,
            "entry": removed.before,
            "require_restart": removed.require_restart,
            "record": removed.record_path,
        }
        if not removed.gone:
            done["error"] = (
                "Home Assistant still holds the entry after the removal. The record "
                "holds what the entry was."
            )
        return ToolResult(data=done, error=not removed.gone)


def entry_tools() -> list[llm.Tool]:
    """Return one instance of each tool for the config entries."""
    return [DeleteConfigEntryTool()]
