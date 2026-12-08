"""The tools for the config entries of Home Assistant.

One tool deletes one config entry: a helper, or one setup of an integration. One tool
changes the title of one config entry. The module entries holds what the tools do.
"""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.llm import LLMContext, ToolResult

from .const import DOMAIN, SHOW_TEXT, TOOL_PREFIX
from .definitions import WriteRefused
from .entries import (
    SYSTEM_SOURCE,
    async_delete,
    async_plan_delete,
    async_plan_title,
    async_set_title,
)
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
SYSTEM_ENTRY_TEXT = (
    "True to delete an entry that Home Assistant made itself, with the source system. "
    "Without true, the tool refuses such an entry. Its integration can make it again, "
    "such as at the next start, unless another entry of that integration exists then."
)
SYSTEM_TEXT = (
    "Home Assistant made this entry itself, with the source system. Its integration "
    "can make it again, such as at the next start, unless another entry of that "
    "integration exists then."
)
TITLE_TEXT = (
    "The entry's new title, which the UI shows for the entry on its integration's "
    "page. It needs a character other than a space, and it must differ from the "
    "title now."
)


def _refused(error: Exception) -> ToolResult:
    """Return the result of a call that changed nothing, with the reason."""
    return ToolResult(data={"error": str(error)}, error=True)


def _warnings(entry: dict[str, Any]) -> list[str]:
    """Return what a caller must know before the removal of this entry."""
    warnings: list[str] = []
    if entry["integration_type"] != "helper" or entry["holds_setup_data"]:
        warnings.append(NO_HELPER_TEXT)
    if entry["source"] == SYSTEM_SOURCE:
        warnings.append(SYSTEM_TEXT)
    return warnings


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
        "a login. The tool does not delete the entry of its own integration. It "
        "refuses an entry that Home Assistant made itself, with the source system, "
        "unless the call sets system_entry to true. " + SHOW_TEXT
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = probatio.Schema(
        {
            probatio.Required("entry_id", description=ENTRY_TEXT): str,
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
            probatio.Optional("system_entry", description=SYSTEM_ENTRY_TEXT): bool,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Plan the removal, and make it when the call holds the plan's change code."""
        given: str = arguments["entry_id"]
        code: str | None = arguments.get("change_code")
        system_entry: bool = arguments.get("system_entry") is True
        try:
            if code is None:
                removal = await async_plan_delete(
                    hass, given, system_entry=system_entry
                )
                also = " and system_entry true" if system_entry else ""
                planned: dict[str, Any] = {
                    "dry_run": True,
                    "entry": removal.now,
                    "state": removal.state,
                    "warnings": _warnings(removal.now),
                    "change_code": removal.code,
                    "next": f"{SHOW_TEXT} To delete this entry, call this tool again "
                    f"with the entry_id {removal.entry_id!r}, change_code "
                    f"{removal.code!r}{also}.",
                }
                return ToolResult(data=planned)
            removed = await async_delete(
                hass,
                given,
                code,
                tool=self.name,
                context=llm_context.context,
                system_entry=system_entry,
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


class UpdateConfigEntryTool(CheckedTool):
    """Change the title of one config entry."""

    name = f"{TOOL_PREFIX}update_config_entry"
    title = "Change a config entry's title"
    description = (
        "Changes the title of one config entry: a helper, or one setup of an "
        "integration, as the UI's menu item Rename for the entry does. The tool "
        "changes only the title. The change itself changes no device name, no entity "
        "name and no entity ID: Home Assistant keeps each of them in its registries, "
        "apart from the entry. An integration that names a device or an entity with "
        "the entry's title gives it the new title at the entry's next setup, such as "
        "at a restart, and a name that a user gave it stays. After the change, Home "
        "Assistant runs the entry's update listeners, and some integrations reload "
        "their entry then. A call with no change code is a dry run: it changes "
        "nothing, and returns the title now, the title after, the entry's domain and "
        "a change code. To make the change, call again with the same entry, the same "
        "title and that change code. The call is refused when the entry's title "
        "changed after the dry run. A record file keeps the title from before the "
        "change. " + SHOW_TEXT
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = probatio.Schema(
        {
            probatio.Required("entry_id", description=ENTRY_TEXT): str,
            probatio.Required("title", description=TITLE_TEXT): str,
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Plan the title change, and make it when the call holds the plan's code."""
        given: str = arguments["entry_id"]
        title: str = arguments["title"]
        code: str | None = arguments.get("change_code")
        try:
            if code is None:
                change = await async_plan_title(hass, given, title)
                planned: dict[str, Any] = {
                    "dry_run": True,
                    "entry_id": change.entry_id,
                    "domain": change.domain,
                    "title_now": change.now,
                    "title_after": change.new,
                    "change_code": change.code,
                    "next": f"{SHOW_TEXT} To make this change, call this tool again "
                    f"with the entry_id {change.entry_id!r}, the same title and "
                    f"change_code {change.code!r}.",
                }
                return ToolResult(data=planned)
            applied = await async_set_title(
                hass, given, title, code, tool=self.name, context=llm_context.context
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        as_asked = applied.after == title
        done: dict[str, Any] = {
            "done": as_asked,
            "entry_id": applied.entry_id,
            "domain": applied.domain,
            "title_before": applied.before,
            "title": applied.after,
            "record": applied.record_path,
        }
        if not as_asked:
            done["error"] = (
                "Home Assistant holds another title for the entry than this call set. "
                "The record holds the title from before."
            )
        return ToolResult(data=done, error=not as_asked)


def entry_tools() -> list[llm.Tool]:
    """Return one instance of each tool for the config entries."""
    return [DeleteConfigEntryTool(), UpdateConfigEntryTool()]
