"""The tool that reads chosen steps from one stored run of an automation or a script.

Core's tool trace__get_trace returns a whole run, and one run with a large trigger can
exceed 200,000 characters. This tool calls core's own tool (components/trace/llm.py of
2026.12.2), so a trace ID, the run's summary and each step's fields are the same as
there, and it then returns only the steps that the filters name.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm
from homeassistant.helpers.llm import LLMContext, ToolInput, ToolResult

from .const import DOMAIN, TOOL_PREFIX
from .core_internals import INTERNAL_FAULTS, internal_refusal
from .tools import READS, CheckedTool

STEP_LIMIT = 100
# The name that core's tool has, which this tool calls.
CORE_TOOL = "trace__get_trace"
# The step key that holds the variables that a step changed.
VARIABLES = "changed_variables"
# The step keys that hold a step's error and its template errors
# (helpers/trace.py TraceElement.as_dict of 2026.12.2).
ERRORS = ("error", "template_errors")
TEXTS = {
    "trace_id": (
        "The run's trace ID, as trace__list_traces returns it, such as automation:3f2a."
    ),
    "paths": (
        "Step paths, such as action/2 or trigger. A step matches when its path is one "
        "of them, or starts with one of them and a slash, so action/2 gives "
        "action/2/then/0 and not action/20."
    ),
    "variables": (
        "Variable names, such as trigger or level. Only the steps that changed one of "
        "them match, and each step with an error or a template error, also when it "
        "changed none of them. Each step keeps only these variables."
    ),
    "limit": (
        f"The most steps to return, from 1 to 1000. The default is {STEP_LIMIT}."
    ),
}


def _refused(text: str) -> ToolResult:
    return ToolResult(data={"error": text}, error=True)


def path_wanted(path: Any, paths: Sequence[str]) -> bool:
    """Return whether a step's path is a given path, or lies inside one. None: each."""
    if not paths:
        return True
    text = str(path)
    return any(text == given or text.startswith(f"{given}/") for given in paths)


def wanted_steps(
    steps: Sequence[dict[str, Any]], paths: Sequence[str], variables: Sequence[str]
) -> list[dict[str, Any]]:
    """Return the steps that pass both filters, each with only the named variables.

    With variables, a step with an error or a template error passes that filter also
    when it changed no named variable, because an error is a usual reason to read a run.
    """
    kept: list[dict[str, Any]] = []
    for step in steps:
        if not path_wanted(step.get("path"), paths):
            continue
        if variables:
            changed = step.get(VARIABLES)
            named = (
                {key: value for key, value in changed.items() if key in variables}
                if isinstance(changed, dict)
                else {}
            )
            if not named and not any(step.get(key) for key in ERRORS):
                continue
            step = {key: value for key, value in step.items() if key != VARIABLES}
            if named:
                step[VARIABLES] = named
        kept.append(step)
    return kept


class GetTraceStepsTool(CheckedTool):
    """Return chosen steps from one stored run of an automation or a script."""

    name = f"{TOOL_PREFIX}get_trace_steps"
    title = "Get trace steps"
    description = (
        "Returns steps from one stored run of an automation or a script, as Home "
        "Assistant's tool trace__get_trace gives them: each step's path, time, changed "
        "variables, result, error and child trace ID, in the order that they ran, "
        "with the run's summary. Filters take step paths and variable names, and "
        "combine with AND. With paths, only the steps at those paths or inside them "
        "match. With variables, only the steps that changed one of them match, and "
        "each step with an error or a template error, also when it changed none of "
        "them. Each such step keeps only those variables. The result holds count, the "
        "number of matching "
        "steps, total_steps, the run's number of steps, and limited, which is true "
        "when the limit cut steps. Use trace__list_traces to find the trace ID."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            probatio.Required("trace_id", description=TEXTS["trace_id"]): str,
            probatio.Optional("paths", description=TEXTS["paths"]): [str],
            probatio.Optional("variables", description=TEXTS["variables"]): [str],
            probatio.Optional("limit", description=TEXTS["limit"]): probatio.All(
                int, probatio.Range(min=1, max=1000)
            ),
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Read the run through core's tool, and return the steps that match."""
        if "trace" not in hass.config.components:
            return _refused(
                "Home Assistant runs no trace integration, so it holds no stored run."
            )
        try:
            from homeassistant.components.trace.llm import GetTraceTool
        except ImportError as error:
            return _refused(
                str(internal_refusal("Core's tool trace__get_trace", error))
            )
        core_input = ToolInput(CORE_TOOL, {"trace_id": arguments["trace_id"]})
        try:
            result = await GetTraceTool().async_call(hass, core_input, llm_context)
        except (HomeAssistantError, probatio.Invalid) as error:
            return _refused(str(error))
        try:
            data: dict[str, Any] = dict(result.data)
            steps: list[dict[str, Any]] = list(data.pop("steps"))
        except INTERNAL_FAULTS as error:
            return _refused(str(internal_refusal("Core's trace result", error)))
        kept = wanted_steps(
            steps, arguments.get("paths", []), arguments.get("variables", [])
        )
        limit: int = arguments.get("limit", STEP_LIMIT)
        data.update(
            {
                "steps": kept[:limit],
                "count": len(kept),
                "total_steps": len(steps),
                "limited": len(kept) > limit,
            }
        )
        return ToolResult(data=data)


def trace_tools() -> list[llm.Tool]:
    """Return one instance: the tool that reads chosen trace steps."""
    return [GetTraceStepsTool()]
