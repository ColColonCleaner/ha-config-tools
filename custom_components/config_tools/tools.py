"""The tools that this integration adds to the tool set "Home Assistant"."""

from __future__ import annotations

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.llm import LLMContext, ToolAnnotations, ToolInput, ToolResult

from .automations import (
    Applied,
    Change,
    WriteRefused,
    async_delete,
    async_get_automation,
    async_plan_delete,
    async_plan_save,
    async_save,
    text_of,
)
from .const import DOMAIN, TOOL_PREFIX
from .items import as_json, change_code
from .records import RecordError

# A tool that only reads what Home Assistant holds.
READS = ToolAnnotations(
    read_only=True, destructive=False, idempotent=True, open_world=False
)
# A tool that changes what Home Assistant holds. A second call with the same arguments
# is refused, because the change code of the first call no longer fits.
WRITES = ToolAnnotations(
    read_only=False, destructive=True, idempotent=False, open_world=False
)
CHANGE_CODE_TEXT = (
    "The change code of the dry run. With no change code, the call is a dry run and "
    "changes nothing."
)


def _refused(error: Exception) -> ToolResult:
    """Return the result of a call that changed nothing, with the reason."""
    return ToolResult(data={"error": str(error)}, error=True)


def _dry_run(change: Change, next_call: str) -> ToolResult:
    """Return the result of a dry run: the item now, the item after, and the code."""
    return ToolResult(
        data={
            "dry_run": True,
            "id": change.key,
            "entity_id": change.entity_id,
            "exists": change.now is not None,
            "now": text_of(change.now),
            "new": text_of(change.new),
            "change_code": change.code,
            "next": next_call,
        }
    )


def _done(applied: Applied) -> ToolResult:
    """Return the result of a change that is made: what Home Assistant holds now."""
    return ToolResult(
        data={
            "done": True,
            "id": applied.key,
            "entity_id": applied.entity_id,
            "state": applied.state,
            "config": as_json(applied.after),
            "yaml": text_of(applied.after),
            "record": applied.record_path,
        }
    )


class GetAutomationTool(llm.Tool):
    """Return one automation of the UI's file."""

    name = f"{TOOL_PREFIX}get_automation"
    title = "Get an automation's configuration"
    description = (
        "Returns the configuration of one automation that the automation editor of the "
        "UI can edit: its ID, its entity ID, its configuration, the same as YAML text, "
        "and a change code of that content. An automation of another YAML file, such "
        "as a package, is not found."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            probatio.Required(
                "automation",
                description=(
                    "The automation's entity ID, such as automation.morning_lights, "
                    "or its ID."
                ),
            ): str,
        }
    )

    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """Read the automation, and return it or the reason for no result."""
        asked: str = tool_input.tool_args["automation"]
        found = await async_get_automation(hass, asked)
        if found is None:
            return ToolResult(
                data={
                    "error": (
                        f"The automation file of the UI holds no automation {asked!r}. "
                        "An automation of another YAML file is not in that file."
                    )
                },
                error=True,
            )
        return ToolResult(
            data={
                "id": found.key,
                "entity_id": found.entity_id,
                "config": as_json(found.config),
                "yaml": found.yaml,
                "change_code": change_code(found.config),
            }
        )


class SaveAutomationTool(llm.Tool):
    """Make a new automation in the UI's file, or replace one."""

    name = f"{TOOL_PREFIX}save_automation"
    title = "Save an automation"
    description = (
        "Saves one automation of the automation editor of the UI: a new one, or the "
        "whole configuration of one that exists. A call with no change code is a dry "
        "run: it changes nothing, and returns the YAML text now, the new YAML text, "
        "the automation's ID and a change code. To make the change, call again with "
        "the same configuration, that ID as the automation, and that change code. "
        "The call is refused when the automation changed after the dry run. Home "
        "Assistant validates the configuration, and loads the automation after the "
        "save. A record file keeps the configuration from before the save."
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = probatio.Schema(
        {
            probatio.Required(
                "config",
                description=(
                    "The whole configuration of the automation, with the keys of the "
                    "automation editor, such as alias, description, triggers, "
                    "conditions, actions and mode. It needs no id."
                ),
            ): dict,
            probatio.Optional(
                "automation",
                description=(
                    "The entity ID or the ID of the automation to replace. With no "
                    "value, a dry run plans a new automation and returns its new ID."
                ),
            ): str,
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )

    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """Plan the save, and make it when the call holds the plan's change code."""
        arguments = tool_input.tool_args
        automation: str | None = arguments.get("automation")
        code: str | None = arguments.get("change_code")
        try:
            if code is None:
                change = await async_plan_save(hass, automation, arguments["config"])
                return _dry_run(
                    change,
                    "To make this change, call this tool again with the same config, "
                    f"automation {change.key!r} and change_code {change.code!r}.",
                )
            if automation is None:
                return _refused(
                    WriteRefused(
                        "A call with a change code needs the automation. For a new "
                        "automation, give the ID that the dry run returned."
                    )
                )
            applied = await async_save(
                hass,
                automation,
                arguments["config"],
                code,
                tool=self.name,
                context=llm_context.context,
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        return _done(applied)


class DeleteAutomationTool(llm.Tool):
    """Delete one automation of the UI's file."""

    name = f"{TOOL_PREFIX}delete_automation"
    title = "Delete an automation"
    description = (
        "Deletes one automation of the automation editor of the UI. A call with no "
        "change code is a dry run: it changes nothing, and returns the YAML text of "
        "the automation and a change code. To delete the automation, call again with "
        "that change code. The call is refused when the automation changed after the "
        "dry run. A record file keeps the configuration of the deleted automation."
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = probatio.Schema(
        {
            probatio.Required(
                "automation",
                description="The entity ID or the ID of the automation to delete.",
            ): str,
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )

    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """Plan the delete, and make it when the call holds the plan's change code."""
        arguments = tool_input.tool_args
        automation: str = arguments["automation"]
        code: str | None = arguments.get("change_code")
        try:
            if code is None:
                change = await async_plan_delete(hass, automation)
                return _dry_run(
                    change,
                    "To delete this automation, call this tool again with "
                    f"automation {change.key!r} and change_code {change.code!r}.",
                )
            applied = await async_delete(
                hass, automation, code, tool=self.name, context=llm_context.context
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        return _done(applied)


def all_tools() -> list[llm.Tool]:
    """Return one instance of each tool of the integration."""
    return [GetAutomationTool(), SaveAutomationTool(), DeleteAutomationTool()]
