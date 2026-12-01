"""The three tools for the storage helpers of Home Assistant.

One tool lists the helpers of a kind. One tool makes a helper or changes one, and one
tool deletes a helper. The module helpers holds what the tools do.
"""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.llm import LLMContext, ToolResult

from .const import DOMAIN, SHOW_TEXT, TOOL_PREFIX
from .dashboards import shown
from .definitions import WriteRefused
from .helper_kinds import KINDS
from .helpers import (
    HelperApplied,
    async_delete,
    async_list,
    async_plan_delete,
    async_plan_save,
    async_save,
)
from .records import RecordError
from .tools import CHANGE_CODE_TEXT, READS, WRITES, CheckedTool

KIND_TEXT = f"The helper's kind: one of {', '.join(KINDS)}."
HELPER_ID_TEXT = (
    "The helper's ID, as the tool that lists the helpers returns it. It is the "
    "part after the dot in the helper's first entity ID."
)
CONFIG_TEXT = (
    "The helper's fields, as its UI form has them: name and "
    "icon for each kind, and the kind's own fields, such as min, max and step for an "
    "input_number, options for an input_select, or duration for a timer. For a helper "
    "that exists, give only the fields to change, and each other field stays. A field "
    "with the value null goes back to its default, or leaves the helper when it has "
    "no default. The dry run checks the fields with the schema of Home Assistant's "
    "command. Some rules run only in the command, such as a date or a time for an "
    "input_datetime. The call then returns the refusal of Home Assistant and changes "
    "nothing."
)


def _refused(error: Exception) -> ToolResult:
    """Return the result of a call that changed nothing, with the reason."""
    return ToolResult(data={"error": str(error)}, error=True)


def _held(applied: HelperApplied) -> dict[str, Any]:
    """Return what a caller reads of a helper after a change."""
    return {
        "kind": applied.kind,
        "helper_id": applied.helper_id,
        "entity_id": applied.entity_id,
        "config": applied.after,
        "yaml": shown(applied.after),
        "record": applied.record_path,
    }


class ListHelpersTool(CheckedTool):
    """Return the storage helpers of one kind."""

    name = f"{TOOL_PREFIX}list_helpers"
    title = "List the helpers of a kind"
    description = (
        "Returns each helper of one kind that the UI made with no integration entry: "
        "a counter, a timer, a schedule, or an input helper, which has six kinds. "
        "Each one "
        "has its ID, its entity ID and its fields. A helper of a YAML file is not in "
        "this list. A helper of another kind, such as a template helper, is a config "
        "entry, and the tools for config entries of Home Assistant list it."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {probatio.Required("kind", description=KIND_TEXT): str}
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Read the helpers, and return them or the reason for no result."""
        kind: str = arguments["kind"]
        try:
            helpers = await async_list(hass, llm_context.context, kind)
        except WriteRefused as error:
            return _refused(error)
        listed: dict[str, Any] = {"kind": kind, "helpers": helpers}
        return ToolResult(data=listed)


class SaveHelperTool(CheckedTool):
    """Make a storage helper, or change one."""

    name = f"{TOOL_PREFIX}save_helper"
    title = "Save a helper"
    description = (
        "Makes a helper of one kind, or changes one that exists: a counter, a timer, "
        "a schedule, or an input helper, which has six kinds. With no helper ID, the "
        "tool "
        "makes a new helper, and Home Assistant makes its ID from its name. A call "
        "with no change code is a dry run: it changes nothing, and returns the "
        "fields now and after, as YAML text, and a change code. To make the change, "
        "call again with the same values and that change code. The call is refused "
        "when the helper changed after the dry run. A record file keeps the fields "
        "from before the change. " + SHOW_TEXT
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = probatio.Schema(
        {
            probatio.Required("kind", description=KIND_TEXT): str,
            probatio.Required("config", description=CONFIG_TEXT): dict,
            probatio.Optional("helper_id", description=HELPER_ID_TEXT): str,
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Plan the save, and make it when the call holds the plan's change code."""
        kind: str = arguments["kind"]
        config: dict[str, Any] = arguments["config"]
        helper_id: str | None = arguments.get("helper_id")
        code: str | None = arguments.get("change_code")
        context = llm_context.context
        try:
            if code is None:
                change = await async_plan_save(hass, context, kind, helper_id, config)
                planned: dict[str, Any] = {
                    "dry_run": True,
                    "kind": kind,
                    "helper_id": helper_id,
                    "new_helper": helper_id is None,
                    "entity_id": change.entity_id,
                    "yaml_now": shown(change.now),
                    "yaml_after": shown(change.new),
                    "changes": change.now != change.new,
                    "change_code": change.code,
                    "next": f"{SHOW_TEXT} To make this change, call this tool again "
                    f"with the same values and change_code {change.code!r}.",
                }
                return ToolResult(data=planned)
            applied = await async_save(
                hass, context, kind, helper_id, config, code, tool=self.name
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        done: dict[str, Any] = {"done": applied.after is not None, **_held(applied)}
        if applied.after is None:
            done["error"] = (
                "Home Assistant does not list the helper after the save. The record "
                "holds what this call sent."
            )
        return ToolResult(data=done, error=applied.after is None)


class DeleteHelperTool(CheckedTool):
    """Delete a storage helper."""

    name = f"{TOOL_PREFIX}delete_helper"
    title = "Delete a helper"
    description = (
        "Deletes one helper of a kind that the UI made with no integration entry: a "
        "counter, a timer, a schedule, or an input helper, which has six kinds. Home "
        "Assistant removes the helper with its entity. A call with no change code is "
        "a dry run: it changes nothing, and returns the helper's fields and a change "
        "code. To delete the helper, call again with the same values and that change "
        "code. A record file keeps the helper's fields and its entity ID. A save with "
        "those fields makes a new helper, whose ID and entity ID Home Assistant makes "
        "from its name, so they can differ from the old ones. " + SHOW_TEXT
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = probatio.Schema(
        {
            probatio.Required("kind", description=KIND_TEXT): str,
            probatio.Required("helper_id", description=HELPER_ID_TEXT): str,
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Plan the removal, and make it when the call holds the plan's change code."""
        kind: str = arguments["kind"]
        helper_id: str = arguments["helper_id"]
        code: str | None = arguments.get("change_code")
        context = llm_context.context
        try:
            if code is None:
                change = await async_plan_delete(hass, context, kind, helper_id)
                planned: dict[str, Any] = {
                    "dry_run": True,
                    "kind": kind,
                    "helper_id": helper_id,
                    "entity_id": change.entity_id,
                    "config": change.now,
                    "yaml_now": shown(change.now),
                    "change_code": change.code,
                    "next": f"{SHOW_TEXT} To delete this helper, call this tool again "
                    f"with the same values and change_code {change.code!r}.",
                }
                return ToolResult(data=planned)
            applied = await async_delete(
                hass, context, kind, helper_id, code, tool=self.name
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        gone = applied.after is None
        done: dict[str, Any] = {
            "done": gone,
            "kind": kind,
            "helper_id": helper_id,
            "entity_id": applied.entity_id,
            "record": applied.record_path,
        }
        if not gone:
            done["error"] = (
                "Home Assistant still lists the helper after the removal. The record "
                "holds its fields."
            )
        return ToolResult(data=done, error=not gone)


def helper_tools() -> list[llm.Tool]:
    """Return one instance of each tool for the storage helpers."""
    return [ListHelpersTool(), SaveHelperTool(), DeleteHelperTool()]
