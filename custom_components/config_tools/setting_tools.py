"""The tools for the settings of an entity that the tool set of Home Assistant leaves out.

One tool sets the exposure of entities to an assistant. The module exposure holds what
it does.
"""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.llm import LLMContext, ToolInput, ToolResult

from .const import DOMAIN, TOOL_PREFIX
from .definitions import WriteRefused
from .exposure import MAX_ENTITIES, async_apply, plan
from .records import RecordError
from .tools import CHANGE_CODE_TEXT, WRITES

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


class SetExposureTool(llm.Tool):
    """Expose entities to an assistant, or hide them from it."""

    name = f"{TOOL_PREFIX}set_exposure"
    title = "Set the exposure of entities to an assistant"
    description = (
        "Exposes entities to one assistant, or hides them from it. An assistant sees "
        "and controls only the entities that are exposed to it. A call with no change "
        "code is a dry run: it changes nothing, and returns for each entity whether "
        "it is exposed now and whether the call changes it, and a change code. To "
        "make the change, call again with the same values and that change code. The "
        "call is refused when the exposure of one of the entities changed after the "
        "dry run. A record file keeps the exposure of each entity from before the "
        "change. To read the exposure of entities, make a dry run."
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

    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """Plan the change, and make it when the call holds the plan's change code."""
        arguments = tool_input.tool_args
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
                    "next": "To make this change, call this tool again with the "
                    f"same values and change_code {change.code!r}.",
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


def setting_tools() -> list[llm.Tool]:
    """Return one instance of each tool for the settings of an entity."""
    return [SetExposureTool()]
