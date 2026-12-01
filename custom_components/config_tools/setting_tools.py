"""The tools for the settings of an entity that the tool set of Home Assistant leaves out.

One tool sets the exposure of entities to an assistant, and the module exposure holds
what it does. One tool sets the category of an automation, a script, a scene or a
helper, and the module categories holds what it does.
"""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.llm import LLMContext, ToolResult

from . import categories
from .category_names import SCOPES
from .const import DOMAIN, SHOW_TEXT, TOOL_PREFIX
from .definitions import WriteRefused
from .exposure import MAX_ENTITIES, async_apply, plan
from .records import RecordError
from .tools import CHANGE_CODE_TEXT, WRITES, CheckedTool

ASSISTANT_TEXT = (
    "The assistant: conversation for Assist, or cloud.alexa or cloud.google_assistant "
    "for an assistant of Home Assistant Cloud."
)
ENTITY_IDS_TEXT = f"The entity IDs, 1 to {MAX_ENTITIES} of them."
EXPOSE_TEXT = (
    "True to expose each entity to the assistant, and false to hide each one from it."
)


def _refused(error: Exception) -> ToolResult:
    """Return the result of a call that changed nothing, with the reason."""
    return ToolResult(data={"error": str(error)}, error=True)


class SetExposureTool(CheckedTool):
    """Expose entities to an assistant, or hide them from it."""

    name = f"{TOOL_PREFIX}set_exposure"
    title = "Set the exposure of entities to an assistant"
    description = (
        "Exposes entities to one assistant, or hides them from it. An assistant sees "
        "and controls only the entities that are exposed to it. A call with no change "
        "code is a dry run: it changes nothing, and returns for each entity whether "
        "it is exposed now and whether the call changes it, and a change code. To "
        "make the change, call again with the same values and that change code. The "
        "call is refused when one entity's exposure changed after the "
        "dry run. A record file keeps the exposure of each entity from before the "
        "change. To read the exposure of entities, make a dry run. " + SHOW_TEXT
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = probatio.Schema(
        {
            probatio.Required("assistant", description=ASSISTANT_TEXT): str,
            probatio.Required("entity_ids", description=ENTITY_IDS_TEXT): [str],
            probatio.Required("expose", description=EXPOSE_TEXT): bool,
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Plan the change, and make it when the call holds the plan's change code."""
        assistant: str = arguments["assistant"]
        entity_ids: list[str] = arguments["entity_ids"]
        expose: bool = arguments["expose"]
        code: str | None = arguments.get("change_code")
        try:
            if code is None:
                change = plan(hass, assistant, entity_ids, expose)
                planned: dict[str, Any] = {
                    "dry_run": True,
                    "assistant": assistant,
                    "expose": expose,
                    "entities": [
                        {
                            "entity_id": entity_id,
                            "exposed_now": exposed,
                            "changes": exposed != expose,
                        }
                        for entity_id, exposed in change.now.items()
                    ],
                    "change_code": change.code,
                    "next": f"{SHOW_TEXT} To make this change, call this tool again "
                    f"with the same values and change_code {change.code!r}.",
                }
                return ToolResult(data=planned)
            applied = await async_apply(
                hass,
                assistant,
                entity_ids,
                expose,
                code,
                tool=self.name,
                context=llm_context.context,
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        differ = sorted(
            entity_id
            for entity_id, exposed in applied.after.items()
            if exposed != expose
        )
        done: dict[str, Any] = {
            "done": not differ,
            "assistant": assistant,
            "entities": [
                {"entity_id": entity_id, "exposed": exposed}
                for entity_id, exposed in applied.after.items()
            ],
            "record": applied.record_path,
        }
        if differ:
            done["error"] = (
                "Home Assistant holds another exposure than this call set for "
                f"{', '.join(differ)}. The record holds the exposure from before."
            )
        return ToolResult(data=done, error=bool(differ))


CATEGORY_ENTITY_TEXT = (
    "The entity ID for the automation, script, scene or helper, such as "
    "automation.morning_lights."
)
CATEGORY_TEXT = (
    "The category's name, as the UI shows it. The tool makes a category of a "
    "name that the scope does not hold yet. The empty text takes the entity out of "
    "its category."
)
SCOPE_TEXT = (
    f"The UI page that shows the category: one of {', '.join(SCOPES)}. With "
    "no scope, an automation, a script and a scene get the scope of their domain, "
    "and each other entity gets helpers. The scope helpers takes only an entity that "
    "the helpers page lists: a helper domain such as input_boolean, or a helper "
    "integration such as template."
)


class SetCategoryTool(CheckedTool):
    """Set the category of an automation, a script, a scene or a helper."""

    name = f"{TOOL_PREFIX}set_category"
    title = "Set the category of an item"
    description = (
        "Sets the category of one automation, script, scene or helper, which the UI "
        "shows on the page of those items. A call with no change code is a dry run: "
        "it changes nothing, and returns the category now, the category after, "
        "whether the call makes a new category, and a change code. To make the "
        "change, call again with the same values and that change code. The call is "
        "refused when the entity's category changed after the dry run. A record "
        "file keeps the category from before the change. The tool deletes no "
        "category. " + SHOW_TEXT
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = probatio.Schema(
        {
            probatio.Required("entity_id", description=CATEGORY_ENTITY_TEXT): str,
            probatio.Required("category", description=CATEGORY_TEXT): str,
            probatio.Optional("scope", description=SCOPE_TEXT): str,
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Plan the change, and make it when the call holds the plan's change code."""
        entity_id: str = arguments["entity_id"]
        name: str = arguments["category"]
        scope: str | None = arguments.get("scope")
        code: str | None = arguments.get("change_code")
        try:
            if code is None:
                change = await categories.async_plan(hass, entity_id, name, scope)
                planned: dict[str, Any] = {
                    "dry_run": True,
                    "entity_id": entity_id,
                    "scope": change.scope,
                    "category_now": change.now,
                    "category_after": change.new,
                    "changes": change.now != change.new,
                    "makes_category": change.makes_category,
                    "change_code": change.code,
                    "next": f"{SHOW_TEXT} To make this change, call this tool again "
                    f"with the same values and change_code {change.code!r}.",
                }
                return ToolResult(data=planned)
            applied = await categories.async_apply(
                hass,
                entity_id,
                name,
                scope,
                code,
                tool=self.name,
                context=llm_context.context,
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        done: dict[str, Any] = {
            "done": applied.as_asked,
            "entity_id": entity_id,
            "scope": applied.scope,
            "category_before": applied.before,
            "category": applied.after,
            "made_category": applied.made_category,
            "record": applied.record_path,
        }
        if not applied.as_asked:
            done["error"] = (
                "Home Assistant holds another category for the entity than this call "
                "set. The record holds the category from before."
            )
        return ToolResult(data=done, error=not applied.as_asked)


def setting_tools() -> list[llm.Tool]:
    """Return one instance of each tool for the settings of an entity."""
    return [SetExposureTool(), SetCategoryTool()]
