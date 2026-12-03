"""The two tools for the blueprint files.

One tool saves a blueprint file: a new one, or a change to one that exists. One tool
deletes a blueprint file. Home Assistant's own tools blueprint__list_blueprints and
blueprint__get_blueprint list the blueprints and read one, so this integration has no
tool that reads them. The module blueprints holds what the tools do.
"""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.llm import LLMContext, ToolResult

from .blueprint_paths import BLUEPRINT_DOMAINS
from .blueprints import (
    BlueprintApplied,
    BlueprintUsed,
    async_delete,
    async_plan_delete,
    async_plan_save,
    async_save,
)
from .const import DOMAIN, SHOW_TEXT, TOOL_PREFIX
from .definitions import WriteRefused
from .records import RecordError
from .tools import CHANGE_CODE_TEXT, WRITES, CheckedTool

DOMAIN_TEXT = f"The blueprint's domain: {', '.join(BLUEPRINT_DOMAINS)}."
PATH_TEXT = (
    "The blueprint's path in its domain's blueprint folder, with / between folders, as "
    "Home Assistant's tool blueprint__list_blueprints returns it, such as "
    "homeassistant/motion_light.yaml. A path with no suffix gets .yaml."
)
YAML_TEXT = (
    "The whole blueprint as YAML text, with its !input tags, in the form that Home "
    "Assistant's tool blueprint__get_blueprint returns."
)
RELOAD_ERROR_TEXT = (
    "The file holds the new blueprint, and the domain's reload after the save failed, "
    "so an entity that uses the blueprint can still run the old version. Correct the "
    "cause, and reload the domain under Settings, Developer tools, YAML."
)
LOAD_ERROR_TEXT = (
    "The file holds the new blueprint, and Home Assistant cannot load it, so each "
    "entity that uses it does not run. Correct the blueprint with a new save."
)
NO_CHANGE_TEXT = (
    "The file holds this text already, so nothing changed: the tool wrote no record "
    "and reloaded nothing."
)


def _refused(error: Exception) -> ToolResult:
    """Return the result of a call that changed nothing, with the reason."""
    data: dict[str, Any] = {"error": str(error)}
    if isinstance(error, BlueprintUsed):
        data["used_by"] = error.used_by
    return ToolResult(data=data, error=True)


def _saved(applied: BlueprintApplied) -> ToolResult:
    """Return the result of a save, with each error that followed the change."""
    data: dict[str, Any] = {
        "done": True,
        "changed": applied.changed,
        "domain": applied.domain,
        "path": applied.path,
        "yaml": applied.after,
        "used_by": applied.used_by,
        "reloaded": applied.reloaded,
        "record": applied.record_path,
    }
    if not applied.changed:
        data["message"] = NO_CHANGE_TEXT
        return ToolResult(data=data)
    data["made_unavailable"] = applied.made_unavailable
    errors: list[str] = []
    if applied.reload_error is not None:
        data["reload_error"] = applied.reload_error
        errors.append(RELOAD_ERROR_TEXT)
    if applied.load_error is not None:
        data["load_error"] = applied.load_error
        errors.append(LOAD_ERROR_TEXT)
    if applied.made_unavailable:
        errors.append(
            "The file holds the new blueprint, and after the reload these entities "
            f"are unavailable, so they do not run: {', '.join(applied.made_unavailable)}. "
            "Each one ran before the save. Correct the blueprint or the entities, such "
            "as an input that the blueprint now needs."
        )
    errors.extend(
        f"The file holds the new blueprint. {fault}" for fault in applied.faults
    )
    if errors:
        data["error"] = " ".join(errors)
    return ToolResult(data=data, error=bool(errors))


class SaveBlueprintTool(CheckedTool):
    """Save one blueprint file: a new one, or a change to one that exists."""

    name = f"{TOOL_PREFIX}save_blueprint"
    title = "Save a blueprint"
    description = (
        "Saves one blueprint file: a new one, or a change to one that exists. The "
        "blueprint is YAML text, because its !input tags have no form in JSON. The "
        "tool refuses each other YAML tag, such as !include, !env_var or !secret. "
        "Home Assistant validates the text with its blueprint schema, as its own save "
        "does, and with the schema that the domain loads its blueprints with. The "
        "file gets the YAML that Home Assistant's own save writes, with no comment. "
        "After a save over a file that exists, Home Assistant reloads the blueprint's "
        "domain, as after its own save, so each automation, script or template entity "
        "that uses the blueprint runs the new version. The tool waits for that "
        "reload, and the result is an error when an entity that ran before the save "
        "is unavailable after it. A call with no change code is a dry run: it changes "
        "nothing, and returns the file's text now, the new text, each entity that "
        "uses the blueprint, and a change code. To make the change, call again with "
        "the same arguments and that change code. The call is refused when the file "
        "changed after the dry run. When the file holds the new text already, the "
        "save changes nothing. A record file keeps the file's text from before the "
        "change. The tool refuses a path that is a symbolic link or that leads out "
        "of its domain's blueprint folder. " + SHOW_TEXT
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = probatio.Schema(
        {
            probatio.Required("domain", description=DOMAIN_TEXT): str,
            probatio.Required("path", description=PATH_TEXT): str,
            probatio.Required("yaml", description=YAML_TEXT): str,
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Plan the save, and make it when the call holds the plan's change code."""
        domain: str = arguments["domain"]
        path: str = arguments["path"]
        text: str = arguments["yaml"]
        code: str | None = arguments.get("change_code")
        try:
            if code is None:
                change = await async_plan_save(hass, domain, path, text)
                planned: dict[str, Any] = {
                    "dry_run": True,
                    "domain": domain,
                    "path": change.path,
                    "exists": change.now is not None,
                    "changes": change.changes,
                    "now": change.now,
                    "new": change.new,
                    "used_by": change.used_by,
                    "reload": change.reloads,
                    "warnings": change.warnings,
                    "change_code": change.code,
                    "next": f"{SHOW_TEXT} To make this change, call this tool again "
                    f"with the same arguments and change_code {change.code!r}.",
                }
                if not change.changes:
                    planned["next"] = (
                        "The file holds this text already, so a call with this "
                        "change code changes nothing."
                    )
                return ToolResult(data=planned)
            applied = await async_save(
                hass,
                domain,
                path,
                text,
                code,
                tool=self.name,
                context=llm_context.context,
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        return _saved(applied)


class DeleteBlueprintTool(CheckedTool):
    """Delete one blueprint file."""

    name = f"{TOOL_PREFIX}delete_blueprint"
    title = "Delete a blueprint"
    description = (
        "Deletes one blueprint file. Home Assistant does not delete a blueprint that "
        "an automation, a script or a template entity uses, so the tool refuses such "
        "a blueprint, and its result names each entity that uses it. A call with no "
        "change code is a dry run: it changes nothing, and returns the file's text "
        "and a change code. To delete the file, call again with the same arguments "
        "and that change code. The call is refused when the file changed after the "
        "dry run. A record file keeps the file's text, and config_tools__save_blueprint "
        "with that text makes the blueprint again. The tool refuses a path that is a "
        "symbolic link or that leads out of its domain's blueprint folder. " + SHOW_TEXT
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = probatio.Schema(
        {
            probatio.Required("domain", description=DOMAIN_TEXT): str,
            probatio.Required("path", description=PATH_TEXT): str,
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Plan the removal, and make it when the call holds the plan's change code."""
        domain: str = arguments["domain"]
        path: str = arguments["path"]
        code: str | None = arguments.get("change_code")
        try:
            if code is None:
                change = await async_plan_delete(hass, domain, path)
                planned: dict[str, Any] = {
                    "dry_run": True,
                    "domain": domain,
                    "path": change.path,
                    "now": change.now,
                    "change_code": change.code,
                    "next": f"{SHOW_TEXT} To delete this blueprint, call this tool "
                    f"again with the same arguments and change_code {change.code!r}.",
                }
                return ToolResult(data=planned)
            applied = await async_delete(
                hass, domain, path, code, tool=self.name, context=llm_context.context
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        gone = applied.after is None
        done: dict[str, Any] = {
            "done": gone,
            "domain": domain,
            "path": applied.path,
            "record": applied.record_path,
        }
        errors = [f"The blueprint file is gone. {fault}" for fault in applied.faults]
        if not gone:
            errors.insert(
                0,
                "The blueprint file still exists after the removal. The record holds "
                "its text.",
            )
        if errors:
            done["error"] = " ".join(errors)
        return ToolResult(data=done, error=bool(errors))


def blueprint_tools() -> list[llm.Tool]:
    """Return one instance of each tool for the blueprint files."""
    return [SaveBlueprintTool(), DeleteBlueprintTool()]
