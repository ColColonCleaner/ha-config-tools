"""The tools that this integration adds to the tool set "Home Assistant"."""

from __future__ import annotations

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.llm import LLMContext, ToolAnnotations, ToolInput, ToolResult

from .automations import async_get_automation
from .const import DOMAIN, TOOL_PREFIX
from .items import as_json, change_code

# A tool that only reads what Home Assistant holds.
READS = ToolAnnotations(
    read_only=True, destructive=False, idempotent=True, open_world=False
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


def all_tools() -> list[llm.Tool]:
    """Return one instance of each tool of the integration."""
    return [GetAutomationTool()]
