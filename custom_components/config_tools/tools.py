"""The tools that this integration adds to the tool set "Home Assistant".

Each kind of item has two tools: one that saves an item, and one that deletes an item.
The kinds are an automation, a script and a scene. Home Assistant's own tools
automation__get_config, script__get_config and scene__get_config read an item from
2026.12 on. The two base classes hold what a tool does, and each tool below holds its
kind, its title, its description and its argument descriptions.
"""

from __future__ import annotations

from collections.abc import Mapping
import logging
import time
from typing import Any, ClassVar

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.llm import LLMContext, ToolAnnotations, ToolInput, ToolResult

from .const import DOMAIN, SHOW_TEXT, TOOL_PREFIX
from .definitions import (
    AUTOMATION,
    SCENE,
    SCRIPT,
    Applied,
    Change,
    Kind,
    WriteRefused,
    async_delete,
    async_plan_delete,
    async_plan_save,
    async_save,
    text_of,
)
from .items import as_json
from .records import RecordError

_LOGGER = logging.getLogger(__name__)
# The arguments whose values a debug record shows, because each one names an item or a
# choice. Another argument, such as a config or a template, shows only its type and its
# size, because it can hold a secret. A change code shows only that the call holds one.
SHOWN_ARGUMENTS = frozenset(
    {
        "assistant",
        "automation",
        "batch",
        "category",
        "dashboard",
        "domain",
        "entity_id",
        "entity_ids",
        "entry_id",
        "expose",
        "helper_id",
        "kind",
        "path",
        "scene",
        "scope",
        "script",
    }
)
# The result keys that a debug record shows, when the result holds them.
SHOWN_RESULT_KEYS = ("dry_run", "done", "running", "batch", "record")


def argument_summary(arguments: Mapping[str, Any]) -> dict[str, Any]:
    """Return the arguments as a debug record shows them, with no value that hides."""
    shown: dict[str, Any] = {}
    for key, value in sorted(arguments.items()):
        if key == "change_code":
            shown[key] = "given"
        elif key in SHOWN_ARGUMENTS:
            shown[key] = value
        elif isinstance(value, (dict, list, str)):
            shown[key] = f"<{type(value).__name__} of {len(value)}>"
        else:
            shown[key] = f"<{type(value).__name__}>"
    return shown


def result_summary(result: ToolResult) -> str:
    """Return a result as a debug record shows it: the outcome and the keys that name it."""
    data = result.data if isinstance(result.data, dict) else {}
    parts = ["error" if result.error else "ok"]
    parts += [f"{key}={data[key]}" for key in SHOWN_RESULT_KEYS if key in data]
    if result.error and "error" in data:
        parts.append(f"reason: {data['error']}")
    return ", ".join(parts)


# A tool that only reads what Home Assistant holds.
READS = ToolAnnotations(
    read_only=True, destructive=False, idempotent=True, open_world=False
)
# A tool that changes what Home Assistant holds. A second call with the same arguments
# is refused, because the first call's change code no longer fits.
WRITES = ToolAnnotations(
    read_only=False, destructive=True, idempotent=False, open_world=False
)
CHANGE_CODE_TEXT = (
    "The dry run's change code. With no change code, the call is a dry run and "
    "changes nothing."
)
DRY_RUN_TEXT = (
    "A call with no change code is a dry run: it changes nothing, and returns the YAML "
    "text now, the new YAML text, the ID and a change code. To make the change, call "
    "again with the same arguments, the returned ID as the item, and that change "
    "code. The call is refused when the item changed after the dry run. A record "
    "file keeps the configuration from before the change. " + SHOW_TEXT
)
# How each kind names an item to a caller: the argument's description.
NAMES: dict[str, str] = {
    "automation": (
        "The automation's entity ID, such as automation.morning_lights, or its ID."
    ),
    "script": (
        "The script's entity ID, such as script.morning_routine, or its object ID, "
        "which is its key in scripts.yaml. An entity rename keeps the old key, "
        "so after a rename, give the entity ID."
    ),
    "scene": "The scene's entity ID, such as scene.movie_night, or its ID.",
}


def _refused(error: Exception) -> ToolResult:
    """Return the result of a call that changed nothing, with the reason."""
    return ToolResult(data={"error": str(error)}, error=True)


# The older automation keys that Home Assistant's validation renames, so a save keeps
# their content under the new name (components/automation/config.py).
_RENAMED = {"trigger": "triggers", "condition": "conditions", "action": "actions"}


def _dropped(now: Any, new: Any) -> list[str]:
    """Return each top-level key that the item holds now and a save's new item lacks.

    A key that the validation renames is no loss, when the new item holds its new name.
    """
    if not isinstance(now, dict) or not isinstance(new, dict):
        return []
    return sorted(key for key in set(now) - set(new) if _RENAMED.get(key) not in new)


def _dry_run(change: Change, next_call: str) -> ToolResult:
    """Return the result of a dry run: the item now, the item after, and the code."""
    data: dict[str, Any] = {
        "dry_run": True,
        "id": change.key,
        "entity_id": change.entity_id,
        "exists": change.now is not None,
        "now": text_of(change.now),
        "new": text_of(change.new),
        "change_code": change.code,
        "next": next_call,
    }
    if change.new is not None:
        # A save replaces the item whole, so a key that the config lacks is gone, such
        # as a scene's metadata, which core's scene__get_config does not return.
        dropped = _dropped(change.now, change.new)
        data["dropped_keys"] = dropped
        if dropped:
            data["next"] = (
                f"{next_call} The save drops the key(s) {', '.join(dropped)} that the "
                "item holds now. To keep one, add it to the config as `now` shows it."
            )
    return ToolResult(data=data)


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
    if applied.reload_error is None and (
        applied.after is None or applied.entity_id is not None
    ):
        return ToolResult(data=data)
    if applied.reload_error is None:
        # The reload passed and loaded no entity, as when configuration.yaml includes
        # no UI file for this domain (finding B4).
        data["error"] = (
            "The file holds the item, and Home Assistant loaded no entity for it after "
            "the reload. Check that configuration.yaml includes the UI's file for this "
            "domain."
        )
        return ToolResult(data=data, error=True)
    data["reload_error"] = applied.reload_error
    data["error"] = (
        "The file holds the change, and the reload after it failed, so Home Assistant "
        "does not run the change yet. Correct the cause and reload the domain. Do not "
        "call this tool again with the same change code."
    )
    return ToolResult(data=data, error=True)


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
        """Check the arguments with the schema, then run the tool on the result.

        Each call writes debug records: the call with `argument_summary`, and its
        result with `result_summary` and the time that it took.
        """
        started = time.monotonic()
        try:
            arguments: dict[str, Any] = self.parameters(tool_input.tool_args)
        except probatio.Invalid as error:
            _LOGGER.debug("Tool %s refused its arguments: %s", self.name, error)
            return ToolResult(
                data={"error": f"The arguments do not fit this tool: {error}"},
                error=True,
            )
        _LOGGER.debug("Tool %s called with %s", self.name, argument_summary(arguments))
        try:
            result = await self.async_run(hass, arguments, llm_context)
        except Exception:
            _LOGGER.debug(
                "Tool %s raised after %.2f s",
                self.name,
                time.monotonic() - started,
                exc_info=True,
            )
            raise
        _LOGGER.debug(
            "Tool %s returned after %.2f s: %s",
            self.name,
            time.monotonic() - started,
            result_summary(result),
        )
        return result

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Do what the tool does, with the arguments after the schema."""
        raise NotImplementedError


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
                    f"{SHOW_TEXT} To make this change, call this tool again with the "
                    f"same config, {kind.domain} {change.key!r} and change_code "
                    f"{change.code!r}.",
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
                    f"{SHOW_TEXT} To delete this {kind.domain}, call this tool again "
                    f"with {kind.domain} {change.key!r} and change_code "
                    f"{change.code!r}.",
                )
            applied = await async_delete(
                hass, kind, name, code, tool=self.name, context=llm_context.context
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        return _done(applied)


class SaveAutomationTool(SaveTool):
    """Make a new automation in the automation editor, or replace one."""

    kind = AUTOMATION
    name = f"{TOOL_PREFIX}save_automation"
    title = "Save an automation"
    description = (
        "Saves one automation in the UI's automation editor: a new one, or the whole "
        "configuration for one that exists. Home Assistant validates the "
        "configuration, and its validation renames older keys in the file: trigger, "
        "condition and action become triggers, conditions and actions, and service "
        "becomes action. Home Assistant loads the automation after the save. "
        + DRY_RUN_TEXT
    )
    parameters = _save_schema(
        AUTOMATION,
        "The automation's whole configuration, with the automation editor's keys, "
        "such as alias, description, triggers, conditions, actions and mode. "
        "It needs no id.",
        "The entity ID or the ID for the automation to replace. An ID that the file "
        "does not hold makes a new automation with that ID. With no value, a dry run "
        "plans a new automation and returns its new ID.",
        required=False,
    )


class DeleteAutomationTool(DeleteTool):
    """Delete one automation in the automation editor."""

    kind = AUTOMATION
    name = f"{TOOL_PREFIX}delete_automation"
    title = "Delete an automation"
    description = (
        "Deletes one automation in the UI's automation editor, with its entity. "
        + DRY_RUN_TEXT
    )
    parameters = _delete_schema(AUTOMATION)


class SaveScriptTool(SaveTool):
    """Make a new script in the script editor, or replace one."""

    kind = SCRIPT
    name = f"{TOOL_PREFIX}save_script"
    title = "Save a script"
    description = (
        "Saves one script in the UI's script editor: a new one, or the whole "
        "configuration for one that exists. Home Assistant validates the "
        "configuration, and loads the scripts after the save. " + DRY_RUN_TEXT
    )
    parameters = _save_schema(
        SCRIPT,
        "The script's whole configuration, with the script editor's keys, "
        "such as alias, description, sequence, fields and mode.",
        "The script's entity ID or object ID. A new script needs its object "
        "ID, which holds only lowercase letters, digits and underscores, and which "
        "becomes its entity ID's part after the dot. An entity ID names only a "
        "script that exists.",
        required=True,
    )


class DeleteScriptTool(DeleteTool):
    """Delete one script in the script editor."""

    kind = SCRIPT
    name = f"{TOOL_PREFIX}delete_script"
    title = "Delete a script"
    description = (
        "Deletes one script in the UI's script editor, with its entity. " + DRY_RUN_TEXT
    )
    parameters = _delete_schema(SCRIPT)


class SaveSceneTool(SaveTool):
    """Make a new scene in the scene editor, or replace one."""

    kind = SCENE
    name = f"{TOOL_PREFIX}save_scene"
    title = "Save a scene"
    description = (
        "Saves one scene in the UI's scene editor: a new one, or the whole "
        "configuration for one that exists. Home Assistant validates the "
        "configuration, and loads the scenes after the save. Home Assistant's "
        "scene__get_config returns no metadata, so the dry run's now holds it, and its "
        "dropped_keys names each key that the save would drop. " + DRY_RUN_TEXT
    )
    parameters = _save_schema(
        SCENE,
        "The scene's whole configuration, with the scene editor's keys: "
        "name, entities, and optionally icon and metadata. It needs no id.",
        "The entity ID or the ID for the scene to replace. An ID that the file does "
        "not hold makes a new scene with that ID. With no value, a dry run plans a "
        "new scene and returns its new ID.",
        required=False,
    )


class DeleteSceneTool(DeleteTool):
    """Delete one scene in the scene editor."""

    kind = SCENE
    name = f"{TOOL_PREFIX}delete_scene"
    title = "Delete a scene"
    description = (
        "Deletes one scene in the UI's scene editor, with its entity. " + DRY_RUN_TEXT
    )
    parameters = _delete_schema(SCENE)


def all_tools() -> list[llm.Tool]:
    """Return one instance for each tool in the integration."""
    return [
        SaveAutomationTool(),
        DeleteAutomationTool(),
        SaveScriptTool(),
        DeleteScriptTool(),
        SaveSceneTool(),
        DeleteSceneTool(),
    ]
