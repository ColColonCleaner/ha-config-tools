"""The trace read with filters, against a stand-in for core's tool trace__get_trace.

The stand-in returns a run in the form of core's tool in 2026.12.2
(components/trace/llm.py): the run's summary, its entity ID, and each step with its
path, its time, its changed variables, its result and its error.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import tempfile
import types
from types import SimpleNamespace
from typing import Any, ClassVar
import unittest

from support import Context, Hass, HomeAssistantError, ToolInput, load

trace_tools = load("trace_tools")

TOOL = trace_tools.GetTraceStepsTool
TRACE_ID = "automation:3f2a"
SUMMARY = {
    "trace_id": TRACE_ID,
    "start": "2026-12-11T21:00:00+00:00",
    "finish": "2026-12-11T21:00:02+00:00",
    "state": "stopped",
    "script_execution": "finished",
    "last_step": "action/1/then/0",
    "trigger": "state of binary_sensor.example_door",
    "entity_id": "automation.example_lamp_at_dusk",
}
STEPS = [
    {
        "path": "trigger/0",
        "timestamp": "2026-12-11T21:00:00+00:00",
        "changed_variables": {"trigger": {"to_state": "on"}, "this": {"state": "on"}},
    },
    {
        "path": "condition/0",
        "timestamp": "2026-12-11T21:00:00.100000+00:00",
        "result": {"result": True},
    },
    {
        "path": "action/1",
        "timestamp": "2026-12-11T21:00:01+00:00",
        "result": {"choice": 0},
    },
    {
        "path": "action/1/then/0",
        "timestamp": "2026-12-11T21:00:01.500000+00:00",
        "changed_variables": {"level": 40, "context": {"id": "c1"}},
        "error": "Example fault",
    },
    {
        "path": "action/10",
        "timestamp": "2026-12-11T21:00:02+00:00",
        "changed_variables": {"level": 50},
    },
    {
        "path": "action/11",
        "timestamp": "2026-12-11T21:00:02.500000+00:00",
        "changed_variables": {"other": 1},
        "result": {"stop": "Example stop", "error": True},
        "error": "Example stop",
    },
    {
        "path": "action/12",
        "timestamp": "2026-12-11T21:00:03+00:00",
        "template_errors": ["Example template fault"],
    },
]


class CoreTraceTool:
    """Stand-in for core's GetTraceTool, which finds one run by its trace ID."""

    calls: ClassVar[list[tuple[Any, Any]]] = []

    async def async_call(self, hass: Any, tool_input: Any, llm_context: Any) -> Any:
        CoreTraceTool.calls.append((tool_input, llm_context))
        if tool_input.tool_args["trace_id"] != TRACE_ID:
            raise HomeAssistantError(
                f"Trace '{tool_input.tool_args['trace_id']}' not found."
            )
        return SimpleNamespace(
            data={**SUMMARY, "steps": [dict(step) for step in STEPS]}, error=False
        )


def _install(name: str, **values: Any) -> types.ModuleType:
    parent, _, child = name.rpartition(".")
    module = sys.modules.setdefault(name, types.ModuleType(name))
    if parent:
        setattr(_install(parent), child, module)
    for key, value in values.items():
        setattr(module, key, value)
    return module


CORE_MODULE = "homeassistant.components.trace.llm"


class TraceCase(unittest.TestCase):
    """A stand-in with the trace integration and one stored run."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.hass = Hass(Path(temporary.name))
        self.hass.config.components = {"trace"}
        _install(CORE_MODULE, GetTraceTool=CoreTraceTool)
        CoreTraceTool.calls = []
        self.llm_context = SimpleNamespace(context=Context(user_id="user-1"))

    def call(self, **arguments: Any) -> Any:
        tool = TOOL()
        return asyncio.run(
            tool.async_call(
                self.hass, ToolInput(tool.name, arguments), self.llm_context
            )
        )

    def paths(self, **arguments: Any) -> list[str]:
        result = self.call(trace_id=TRACE_ID, **arguments)
        self.assertFalse(result.error, result.data)
        return [step["path"] for step in result.data["steps"]]


class FilterTest(TraceCase):
    """The run's steps with each filter."""

    def test_no_filter_gives_each_step_and_core_summary(self) -> None:
        result = self.call(trace_id=TRACE_ID)
        self.assertFalse(result.error, result.data)
        self.assertEqual(result.data["steps"], STEPS)
        for key, value in SUMMARY.items():
            self.assertEqual(result.data[key], value)
        self.assertEqual(
            (
                result.data["count"],
                result.data["total_steps"],
                result.data["limited"],
            ),
            (7, 7, False),
        )
        ((tool_input, context),) = CoreTraceTool.calls
        self.assertEqual(tool_input.tool_args, {"trace_id": TRACE_ID})
        self.assertIs(context, self.llm_context)

    def test_path_gives_the_step_and_each_step_inside_it(self) -> None:
        self.assertEqual(
            self.paths(paths=["action/1"]), ["action/1", "action/1/then/0"]
        )
        self.assertEqual(
            self.paths(paths=["trigger", "action/10"]), ["trigger/0", "action/10"]
        )

    def test_variables_keep_the_steps_that_set_them_and_each_error(self) -> None:
        result = self.call(trace_id=TRACE_ID, variables=["level"])
        self.assertEqual(
            [
                (step["path"], step.get("changed_variables"))
                for step in result.data["steps"]
            ],
            [
                ("action/1/then/0", {"level": 40}),
                ("action/10", {"level": 50}),
                ("action/11", None),
                ("action/12", None),
            ],
        )
        # The other step fields stay.
        self.assertEqual(result.data["steps"][0]["error"], "Example fault")
        self.assertEqual(result.data["steps"][2]["error"], "Example stop")
        self.assertEqual(
            result.data["steps"][3]["template_errors"], ["Example template fault"]
        )

    def test_a_step_with_no_error_and_no_named_variable_is_left_out(self) -> None:
        self.assertEqual(
            self.paths(variables=["trigger"]),
            ["trigger/0", "action/1/then/0", "action/11", "action/12"],
        )

    def test_path_and_variables_combine_with_and(self) -> None:
        self.assertEqual(
            self.paths(paths=["action/1"], variables=["level"]), ["action/1/then/0"]
        )
        self.assertEqual(
            self.paths(paths=["action/11"], variables=["level"]), ["action/11"]
        )

    def test_limit_cuts_the_steps_and_says_so(self) -> None:
        result = self.call(trace_id=TRACE_ID, limit=2)
        self.assertEqual(len(result.data["steps"]), 2)
        self.assertEqual((result.data["count"], result.data["limited"]), (7, True))


class FaultTest(TraceCase):
    """A call that the tool refuses."""

    def test_unknown_trace_gives_core_reason(self) -> None:
        result = self.call(trace_id="automation:0000")
        self.assertTrue(result.error)
        self.assertEqual(result.data["error"], "Trace 'automation:0000' not found.")

    def test_no_trace_integration_is_refused(self) -> None:
        self.hass.config.components = set()
        result = self.call(trace_id=TRACE_ID)
        self.assertTrue(result.error)
        self.assertIn("trace", result.data["error"])
        self.assertEqual(CoreTraceTool.calls, [])

    def test_core_tool_that_moved_names_the_version(self) -> None:
        saved = sys.modules[CORE_MODULE]
        sys.modules[CORE_MODULE] = None  # type: ignore[assignment]
        self.addCleanup(sys.modules.__setitem__, CORE_MODULE, saved)
        result = self.call(trace_id=TRACE_ID)
        self.assertTrue(result.error)
        self.assertIn("does not fit Home Assistant", result.data["error"])


class ToolTest(unittest.TestCase):
    """What the tool says of itself."""

    def test_tool_reads_only_and_needs_the_trace_id(self) -> None:
        tool = TOOL()
        self.assertEqual(tool.name, "config_tools__get_trace_steps")
        self.assertIs(tool.annotations.read_only, True)
        markers = {
            marker.key: type(marker).__name__ for marker in tool.parameters.schema
        }
        self.assertEqual(
            markers,
            {
                "trace_id": "Required",
                "paths": "Optional",
                "variables": "Optional",
                "limit": "Optional",
            },
        )
        for text in ("trace__list_traces", "trace__get_trace", "count", "limited"):
            self.assertIn(text, tool.description)
        self.assertIn("error", tool.description.partition("With variables")[2])
        self.assertIn("error", trace_tools.TEXTS["variables"])


if __name__ == "__main__":
    unittest.main()
