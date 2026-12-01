"""Each tool runs its schema on the arguments before its own code, as the tools of Home
Assistant do, and answers a fault there with its own error result (finding H1).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any
import unittest

from support import Context, Hass, ToolInput, load

tools = load("tools")
dashboard_tools = load("dashboard_tools")
converter_tools = load("converter_tools")
entry_tools = load("entry_tools")
setting_tools = load("setting_tools")
helper_tools = load("helper_tools")

PREFIX = "The arguments do not fit this tool: "


def every_tool() -> list[Any]:
    """Return one instance for each tool, 20 in all."""
    return [
        *tools.all_tools(),
        *dashboard_tools.dashboard_tools(),
        *converter_tools.converter_tools(),
        *entry_tools.entry_tools(),
        *setting_tools.setting_tools(),
        *helper_tools.helper_tools(),
    ]


def required_keys(tool: Any) -> list[str]:
    """Return the keys that the tool's schema requires."""
    return [m.key for m in tool.parameters.schema if type(m).__name__ == "Required"]


class ArgumentTest(unittest.TestCase):
    """A call with arguments that the schema refuses gets an error result, not an exception."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.hass = Hass(Path(temporary.name))
        self.llm_context = SimpleNamespace(context=Context(user_id="user-1"))

    def call(self, tool: Any, arguments: dict[str, Any]) -> Any:
        tool_input = ToolInput(tool_name=tool.name, tool_args=arguments)
        return asyncio.run(tool.async_call(self.hass, tool_input, self.llm_context))

    def test_there_are_20_tools(self) -> None:
        self.assertEqual(len(every_tool()), 20)

    def test_an_unknown_argument_is_an_error_result(self) -> None:
        for tool in every_tool():
            with self.subTest(tool=tool.name):
                result = self.call(tool, {"no_such_argument": 1})
                self.assertTrue(result.error)
                self.assertTrue(result.data["error"].startswith(PREFIX))
                self.assertIn("no_such_argument", result.data["error"])

    def test_a_missing_required_argument_is_an_error_result(self) -> None:
        for tool in every_tool():
            if not required_keys(tool):
                continue
            with self.subTest(tool=tool.name):
                result = self.call(tool, {})
                self.assertTrue(result.error)
                self.assertEqual(
                    result.data["error"],
                    f"{PREFIX}required key not provided at '{required_keys(tool)[0]}'",
                )

    def test_a_number_where_the_schema_wants_text_is_an_error_result(self) -> None:
        for tool in every_tool():
            texts = [
                m.key
                for m, v in tool.parameters.schema.items()
                if v is str and type(m).__name__ == "Required"
            ]
            if not texts:
                continue
            with self.subTest(tool=tool.name):
                result = self.call(tool, {texts[0]: 123})
                self.assertTrue(result.error)
                self.assertIn(f"expected str at '{texts[0]}'", result.data["error"])

    def test_no_tool_reads_the_raw_arguments(self) -> None:
        source = Path(tools.__file__).parent
        for path in sorted(source.glob("*.py")):
            with self.subTest(file=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("tool_input.tool_args[", text)
                self.assertNotIn("arguments = tool_input.tool_args", text)


if __name__ == "__main__":
    unittest.main()
