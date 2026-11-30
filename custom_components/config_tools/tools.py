"""The tools that this integration adds to the tool set "Home Assistant".

Each kind of item has three tools: one that reads an item, one that saves an item, and
one that deletes an item. The kinds are an automation, a script and a scene. The three
base classes hold what a tool does, and each tool below holds its kind and its texts.
"""

from __future__ import annotations

from typing import Any, ClassVar

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.llm import LLMContext, ToolAnnotations, ToolInput, ToolResult

from .const import DOMAIN, TOOL_PREFIX
from .definitions import (
    AUTOMATION,
    SCENE,
    SCRIPT,
    Applied,
    Change,
    Kind,
    WriteRefused,
    async_delete,
    async_get,
    async_plan_delete,
    async_plan_save,
    async_save,
    text_of,
)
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
DRY_RUN_TEXT = (
    "A call with no change code is a dry run: it changes nothing, and returns the YAML "
    "text now, the new YAML text, the ID and a change code. To make the change, call "
    "again with the same arguments, the returned ID as the item, and that change "
    "code. The call is refused when the item changed after the dry run. A record "
    "file keeps the configuration from before the change."
)
# How each kind names an item to a caller: the argument's description.
NAMES: dict[str, str] = {
    "automation": (
        "The automation's entity ID, such as automation.morning_lights, or its ID."
    ),
    "script": (
        "The script's entity ID, such as script.morning_routine, or its object ID, "
        "which is its key in scripts.yaml. A rename of the entity keeps the old key, "
        "so after a rename, give the entity ID."
    ),
    "scene": "The scene's entity ID, such as scene.movie_night, or its ID.",
}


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
    """Return the result of a change that is made: what Home Assistant holds now.

    When the reload after the write failed, the file holds the change and Home
    Assistant does not run it yet. The result says both, and a second call with the
    same change code is refused, because the file holds the change already.
    """
    data: dict[str, Any] = {
        "done": True,
        "id": applied.key,
        "entity_id": applied.entity_id,
        "state": applied.state,
        "config": as_json(applied.after),
        "yaml": text_of(applied.after),
        "record": applied.record_path,
    }
    if applied.reload_error is None:
        return ToolResult(data=data)
    data["reload_error"] = applied.reload_error
    data["error"] = (
        "The file holds the change, and the reload after it failed, so Home Assistant "
        "does not run the change yet. Correct the cause and reload the domain. Do not "
        "call this tool again with the same change code."
    )
    return ToolResult(data=data, error=True)


def _get_schema(kind: Kind) -> Any:
    return probatio.Schema(
        {probatio.Required(kind.domain, description=NAMES[kind.domain]): str}
    )


def _save_schema(kind: Kind, config_text: str, name_text: str, required: bool) -> Any:
    name = probatio.Required if required else probatio.Optional
    return probatio.Schema(
        {
            probatio.Required("config", description=config_text): dict,
            name(kind.domain, description=name_text): str,
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )


def _delete_schema(kind: Kind) -> Any:
    return probatio.Schema(
        {
            probatio.Required(kind.domain, description=NAMES[kind.domain]): str,
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )


class CheckedTool(llm.Tool):
    """A tool that runs its schema on the arguments before its own code.

    `async_call_tool` of Home Assistant's LLM API calls a tool with the client's raw
    arguments and runs no schema (`helpers/llm.py` line 273 of 2026.11.3). So each tool
    of Home Assistant checks its own arguments. A fault becomes this integration's error
    result, so each refusal keeps one form, also on the conversation path.
    """

    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """Check the arguments with the schema, then run the tool on the result."""
        try:
            arguments: dict[str, Any] = self.parameters(tool_input.tool_args)
        except probatio.Invalid as error:
            return ToolResult(
                data={"error": f"The arguments do not fit this tool: {error}"},
                error=True,
            )
        return await self.async_run(hass, arguments, llm_context)

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Do what the tool does, with the arguments after the schema."""
        raise NotImplementedError


class GetTool(CheckedTool):
    """Return one item of a UI file."""

    kind: ClassVar[Kind]
    integration = DOMAIN
    annotations = READS

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Read the item, and return it or the reason for no result."""
        kind = self.kind
        asked: str = arguments[kind.domain]
        found = await async_get(hass, kind, asked)
        if found is None:
            return _refused(
                WriteRefused(
                    f"The {kind.domain} file of the UI holds no {kind.domain} "
                    f"{asked!r}. An item of another YAML file is not in that file."
                )
            )
        return ToolResult(
            data={
                "id": found.key,
                "entity_id": found.entity_id,
                "config": as_json(found.config),
                "yaml": found.yaml,
                # A short code of the item's content, which changes with the item.
                # No write tool takes it: each write takes the code of its dry run.
                "content_code": change_code(found.config),
            }
        )


class SaveTool(CheckedTool):
    """Make a new item in a UI file, or replace one."""

    kind: ClassVar[Kind]
    integration = DOMAIN
    annotations = WRITES

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Plan the save, and make it when the call holds the plan's change code."""
        kind = self.kind
        name: str | None = arguments.get(kind.domain)
        code: str | None = arguments.get("change_code")
        try:
            if code is None:
                change = await async_plan_save(hass, kind, name, arguments["config"])
                return _dry_run(
                    change,
                    "To make this change, call this tool again with the same config, "
                    f"{kind.domain} {change.key!r} and change_code {change.code!r}.",
                )
            if name is None:
                return _refused(
                    WriteRefused(
                        f"A call with a change code needs the {kind.domain}. For a "
                        f"new {kind.domain}, give the ID that the dry run returned."
                    )
                )
            applied = await async_save(
                hass,
                kind,
                name,
                arguments["config"],
                code,
                tool=self.name,
                context=llm_context.context,
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        return _done(applied)


class DeleteTool(CheckedTool):
    """Delete one item of a UI file."""

    kind: ClassVar[Kind]
    integration = DOMAIN
    annotations = WRITES

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Plan the delete, and make it when the call holds the plan's change code."""
        kind = self.kind
        name: str = arguments[kind.domain]
        code: str | None = arguments.get("change_code")
        try:
            if code is None:
                change = await async_plan_delete(hass, kind, name)
                return _dry_run(
                    change,
                    f"To delete this {kind.domain}, call this tool again with "
                    f"{kind.domain} {change.key!r} and change_code {change.code!r}.",
                )
            applied = await async_delete(
                hass, kind, name, code, tool=self.name, context=llm_context.context
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        return _done(applied)


class GetAutomationTool(GetTool):
    """Return one automation of the automation editor."""

    kind = AUTOMATION
    name = f"{TOOL_PREFIX}get_automation"
    title = "Get an automation's configuration"
    description = (
        "Returns the configuration of one automation that the automation editor of the "
        "UI can edit: its ID, its entity ID, its configuration, the same as YAML text, "
        "and a content code that changes when the automation changes. No write tool "
        "takes that code. An automation of another YAML file, such as a package, is "
        "not found."
    )
    parameters = _get_schema(AUTOMATION)


class SaveAutomationTool(SaveTool):
    """Make a new automation in the automation editor, or replace one."""

    kind = AUTOMATION
    name = f"{TOOL_PREFIX}save_automation"
    title = "Save an automation"
    description = (
        "Saves one automation of the automation editor of the UI: a new one, or the "
        "whole configuration of one that exists. Home Assistant validates the "
        "configuration, and loads the automation after the save. " + DRY_RUN_TEXT
    )
    parameters = _save_schema(
        AUTOMATION,
        "The whole configuration of the automation, with the keys of the automation "
        "editor, such as alias, description, triggers, conditions, actions and mode. "
        "It needs no id.",
        "The entity ID or the ID of the automation to replace. An ID that the file "
        "does not hold makes a new automation with that ID. With no value, a dry run "
        "plans a new automation and returns its new ID.",
        required=False,
    )


class DeleteAutomationTool(DeleteTool):
    """Delete one automation of the automation editor."""

    kind = AUTOMATION
    name = f"{TOOL_PREFIX}delete_automation"
    title = "Delete an automation"
    description = (
        "Deletes one automation of the automation editor of the UI, with its entity. "
        + DRY_RUN_TEXT
    )
    parameters = _delete_schema(AUTOMATION)


class GetScriptTool(GetTool):
    """Return one script of the script editor."""

    kind = SCRIPT
    name = f"{TOOL_PREFIX}get_script"
    title = "Get a script's configuration"
    description = (
        "Returns the configuration of one script that the script editor of the UI can "
        "edit: its object ID, its entity ID, its configuration, the same as YAML "
        "text, and a content code that changes when the script changes. No write "
        "tool takes that code. A script of another YAML file, such as a package, is "
        "not found."
    )
    parameters = _get_schema(SCRIPT)


class SaveScriptTool(SaveTool):
    """Make a new script in the script editor, or replace one."""

    kind = SCRIPT
    name = f"{TOOL_PREFIX}save_script"
    title = "Save a script"
    description = (
        "Saves one script of the script editor of the UI: a new one, or the whole "
        "configuration of one that exists. Home Assistant validates the "
        "configuration, and loads the scripts after the save. " + DRY_RUN_TEXT
    )
    parameters = _save_schema(
        SCRIPT,
        "The whole configuration of the script, with the keys of the script editor, "
        "such as alias, description, sequence, fields and mode.",
        "The entity ID or the object ID of the script. A new script needs its object "
        "ID, which holds only lowercase letters, digits and underscores, and which "
        "becomes the part of its entity ID after the dot. An entity ID names only a "
        "script that exists.",
        required=True,
    )


class DeleteScriptTool(DeleteTool):
    """Delete one script of the script editor."""

    kind = SCRIPT
    name = f"{TOOL_PREFIX}delete_script"
    title = "Delete a script"
    description = (
        "Deletes one script of the script editor of the UI, with its entity. "
        + DRY_RUN_TEXT
    )
    parameters = _delete_schema(SCRIPT)


class GetSceneTool(GetTool):
    """Return one scene of the scene editor."""

    kind = SCENE
    name = f"{TOOL_PREFIX}get_scene"
    title = "Get a scene's configuration"
    description = (
        "Returns the configuration of one scene that the scene editor of the UI can "
        "edit: its ID, its entity ID, its configuration, the same as YAML text, and a "
        "content code that changes when the scene changes. No write tool takes that "
        "code. A scene of another YAML file, such as a package, is not found."
    )
    parameters = _get_schema(SCENE)


class SaveSceneTool(SaveTool):
    """Make a new scene in the scene editor, or replace one."""

    kind = SCENE
    name = f"{TOOL_PREFIX}save_scene"
    title = "Save a scene"
    description = (
        "Saves one scene of the scene editor of the UI: a new one, or the whole "
        "configuration of one that exists. Home Assistant validates the "
        "configuration, and loads the scenes after the save. " + DRY_RUN_TEXT
    )
    parameters = _save_schema(
        SCENE,
        "The whole configuration of the scene, with the keys of the scene editor: "
        "name, entities, and optionally icon and metadata. It needs no id.",
        "The entity ID or the ID of the scene to replace. An ID that the file does "
        "not hold makes a new scene with that ID. With no value, a dry run plans a "
        "new scene and returns its new ID.",
        required=False,
    )


class DeleteSceneTool(DeleteTool):
    """Delete one scene of the scene editor."""

    kind = SCENE
    name = f"{TOOL_PREFIX}delete_scene"
    title = "Delete a scene"
    description = (
        "Deletes one scene of the scene editor of the UI, with its entity. "
        + DRY_RUN_TEXT
    )
    parameters = _delete_schema(SCENE)


def all_tools() -> list[llm.Tool]:
    """Return one instance of each tool of the integration."""
    return [
        GetAutomationTool(),
        SaveAutomationTool(),
        DeleteAutomationTool(),
        GetScriptTool(),
        SaveScriptTool(),
        DeleteScriptTool(),
        GetSceneTool(),
        SaveSceneTool(),
        DeleteSceneTool(),
    ]
