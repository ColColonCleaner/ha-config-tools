"""The tools for the config entries of Home Assistant.

One tool deletes one config entry: a helper, or one setup of an integration. One tool
changes one config entry's title and its two system options. One tool reads the data,
the options and the subentries of config entries, with each credential masked. The
module entries holds what the two writing tools do.
"""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, llm
from homeassistant.helpers.llm import LLMContext, ToolResult

from .const import DOMAIN, SHOW_TEXT, TOOL_PREFIX
from .core_internals import core_log_mask, internal_refusal
from .definitions import WriteRefused
from .entries import (
    SYSTEM_SOURCE,
    async_delete,
    async_plan_delete,
    async_plan_update,
    async_update,
)
from .entry_ids import UPDATE_FIELDS, EntryNotFound, find_entry
from .masks import masked
from .records import RecordError
from .tools import CHANGE_CODE_TEXT, READS, WRITES, CheckedTool

DATA_LIMIT = 50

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
POLLING_TEXT = (
    "True to stop the entry's polling, so its entities update only at a push or at "
    "the action homeassistant.update_entity. False to poll again. A change on a "
    "loaded entry reloads the entry."
)
NEW_ENTITIES_TEXT = (
    "True so that each new entity that the entry adds starts disabled. False so that "
    "a new entity starts enabled."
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
    """Change the title or the system options of one config entry."""

    name = f"{TOOL_PREFIX}update_config_entry"
    title = "Change a config entry"
    description = (
        "Changes one config entry, a helper or one setup of an integration: its "
        "title, as the UI's menu item Rename does, and its two system options, as the "
        "UI's menu item System options does. pref_disable_polling true stops the "
        "entry's polling, and pref_disable_new_entities true makes each new entity "
        "that the entry adds start disabled. A call gives a title, an option or more, "
        "and each given value must differ from the value now. When "
        "pref_disable_polling changes on a loaded entry, Home Assistant reloads the "
        "entry, as its own command does, and the result says whether the reload "
        "passed and whether a restart is needed. A title change changes no device "
        "name, no entity name and no entity ID: Home Assistant keeps each of them in "
        "its registries, apart from the entry. An integration that names a device or "
        "an entity with the entry's title gives it the new title at the entry's next "
        "setup, such as at a restart, and a name that a user gave it stays. After the "
        "change, Home Assistant runs the entry's update listeners, and some "
        "integrations reload their entry then. A call with no change code is a dry "
        "run: it changes nothing, and returns the given values now and after, the "
        "entry's domain, whether the change reloads the entry, and a change code. To "
        "make the change, call again with the same entry, the same values and that "
        "change code. The call is refused when a given value changed after the dry "
        "run. A record file keeps the values from before the change. " + SHOW_TEXT
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = probatio.Schema(
        {
            probatio.Required("entry_id", description=ENTRY_TEXT): str,
            probatio.Optional("title", description=TITLE_TEXT): str,
            probatio.Optional("pref_disable_polling", description=POLLING_TEXT): bool,
            probatio.Optional(
                "pref_disable_new_entities", description=NEW_ENTITIES_TEXT
            ): bool,
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Plan the update, and make it when the call holds the plan's code."""
        given: str = arguments["entry_id"]
        fields = {key: arguments[key] for key in UPDATE_FIELDS if key in arguments}
        code: str | None = arguments.get("change_code")
        try:
            if code is None:
                change = await async_plan_update(hass, given, fields)
                values = ", ".join(
                    f"{key} {value!r}" for key, value in change.new.items()
                )
                planned: dict[str, Any] = {
                    "dry_run": True,
                    "entry_id": change.entry_id,
                    "domain": change.domain,
                    "now": change.now,
                    "new": change.new,
                    "reloads": change.reloads,
                    "change_code": change.code,
                    "next": f"{SHOW_TEXT} To make this change, call this tool again "
                    f"with the entry_id {change.entry_id!r}, {values} and "
                    f"change_code {change.code!r}.",
                }
                return ToolResult(data=planned)
            applied = await async_update(
                hass, given, fields, code, tool=self.name, context=llm_context.context
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        as_asked = applied.after == fields
        done: dict[str, Any] = {
            "done": as_asked,
            "entry_id": applied.entry_id,
            "domain": applied.domain,
            "before": applied.before,
            "after": applied.after,
            "reloaded": applied.reloaded,
            "require_restart": applied.require_restart,
            "record": applied.record_path,
        }
        errors: list[str] = []
        if not as_asked:
            errors.append(
                "Home Assistant holds other values for the entry than this call set. "
                "The record holds the values from before."
            )
        if applied.reload_error is not None:
            done["reload_error"] = applied.reload_error
            errors.append(
                "The entry holds the change, and its reload after the change failed, "
                "so the entry can still poll as before. Reload the entry in the UI."
            )
        if errors:
            done["error"] = " ".join(errors)
        return ToolResult(data=done, error=bool(errors))


class GetConfigEntryDataTool(CheckedTool):
    """Read config entries' data, options and subentries, with each credential masked."""

    name = f"{TOOL_PREFIX}get_config_entry_data"
    title = "Get config entry data"
    description = (
        "Returns the setup of config entries, which config__get_config_entries does not "
        "give: each entry's data, such as a host, a port or a broker, its options, and "
        "each subentry with its type, title, unique ID and data, beside the entry's ID, "
        "domain, title, state, source and count of devices. Each value whose key names "
        "a credential, such as password, token, key or code, shows as ***, and each "
        "other text passes the log mask of core's tool hassio__get_logs. A call names "
        "the entries by domain, by entry ID, or both, and an entry ID's short form, "
        "such as mqtt:8409, names its entry too. The result holds count, the entries "
        "before the limit, and limited. It only reads."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            probatio.Optional(
                "domains",
                description="The integrations' domains, such as mqtt, from 1 to 50.",
            ): probatio.All([str], probatio.Length(min=1, max=50)),
            probatio.Optional(
                "entry_ids",
                description=(
                    "Entry IDs, from 1 to 50. "
                    + ENTRY_TEXT.removeprefix("The config entry's ID. ")
                ),
            ): probatio.All([str], probatio.Length(min=1, max=50)),
            probatio.Optional(
                "limit",
                description=(
                    f"The most entries to return, from 1 to 200. The default is "
                    f"{DATA_LIMIT}."
                ),
            ): probatio.All(int, probatio.Range(min=1, max=200)),
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Return the named entries' setup, masked."""
        if "domains" not in arguments and "entry_ids" not in arguments:
            return _refused(
                WriteRefused("Give domains, entry_ids or both, to name the entries.")
            )
        try:
            mask = core_log_mask()
        except ImportError as error:
            return _refused(
                WriteRefused(str(internal_refusal("Core's log mask", error)))
            )
        entries = {
            entry.entry_id: entry for entry in hass.config_entries.async_entries()
        }
        listed = [
            {"entry_id": entry_id, "domain": entry.domain}
            for entry_id, entry in entries.items()
        ]
        wanted: list[str] = []
        try:
            for given in arguments.get("entry_ids", []):
                found = find_entry(listed, given)["entry_id"]
                if found not in wanted:
                    wanted.append(found)
        except EntryNotFound as error:
            return _refused(error)
        domains = set(arguments.get("domains", []))
        for entry_id, entry in entries.items():
            if entry.domain in domains and entry_id not in wanted:
                wanted.append(entry_id)
        limit: int = arguments.get("limit", DATA_LIMIT)
        registry = dr.async_get(hass)
        rows = [
            self._row(entries[entry_id], registry, mask) for entry_id in wanted[:limit]
        ]
        data: dict[str, Any] = {
            "entries": rows,
            "count": len(wanted),
            "limited": len(wanted) > limit,
        }
        return ToolResult(data=data)

    @staticmethod
    def _row(entry: Any, registry: Any, mask: Any) -> dict[str, Any]:
        state = getattr(entry, "state", None)
        subentries = getattr(entry, "subentries", None) or {}
        return {
            "entry_id": entry.entry_id,
            "domain": entry.domain,
            "title": entry.title,
            "state": getattr(state, "value", state),
            "source": entry.source,
            "disabled_by": getattr(entry.disabled_by, "value", entry.disabled_by),
            "data": masked(dict(entry.data), mask),
            "options": masked(dict(entry.options), mask),
            "subentries": [
                {
                    "subentry_id": subentry.subentry_id,
                    "subentry_type": subentry.subentry_type,
                    "title": subentry.title,
                    "unique_id": subentry.unique_id,
                    "data": masked(dict(subentry.data), mask),
                }
                for subentry in subentries.values()
            ],
            "device_count": len(
                dr.async_entries_for_config_entry(registry, entry.entry_id)
            ),
        }


def entry_tools() -> list[llm.Tool]:
    """Return one instance of each tool for the config entries."""
    return [DeleteConfigEntryTool(), UpdateConfigEntryTool(), GetConfigEntryDataTool()]
