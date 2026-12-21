"""Each tool runs its schema on the arguments before its own code, as the tools of Home
Assistant do, and answers a fault there with its own error result (finding H1).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import re
import tempfile
from types import SimpleNamespace
from typing import Any
import unittest

from support import Context, Hass, ToolInput, load

const = load("const")
tools = load("tools")
dashboard_tools = load("dashboard_tools")
converter_tools = load("converter_tools")
entry_tools = load("entry_tools")
setting_tools = load("setting_tools")
helper_tools = load("helper_tools")
blueprint_tools = load("blueprint_tools")
registry_tools = load("registry_tools")
registry_change_tools = load("registry_change_tools")
lookup_tools = load("lookup_tools")
recorder_tools = load("recorder_tools")
delay_tools = load("delay_tools")
config_part_tools = load("config_part_tools")
trace_tools = load("trace_tools")
mqtt_tools = load("mqtt_tools")
bluetooth_tools = load("bluetooth_tools")
app_tools = load("app_tools")

PREFIX = "The arguments do not fit this tool: "


def every_tool() -> list[Any]:
    """Return one instance for each tool, 44 in all."""
    return [
        *tools.all_tools(),
        *dashboard_tools.dashboard_tools(),
        *converter_tools.converter_tools(),
        *entry_tools.entry_tools(),
        *setting_tools.setting_tools(),
        *helper_tools.helper_tools(),
        *blueprint_tools.blueprint_tools(),
        *registry_tools.registry_tools(),
        *registry_change_tools.registry_change_tools(),
        *lookup_tools.lookup_tools(),
        *recorder_tools.recorder_tools(),
        *delay_tools.delay_tools(),
        *config_part_tools.config_part_tools(),
        *trace_tools.trace_tools(),
        *mqtt_tools.mqtt_tools(),
        *bluetooth_tools.bluetooth_tools(),
        *app_tools.app_tools(),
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

    def test_there_are_44_tools(self) -> None:
        self.assertEqual(len(every_tool()), 44)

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

    def test_changelog_entry_of_the_manifest_version_fits_the_code(self) -> None:
        # Finding D6: the entry that a release publishes named three tools that are gone
        # and an older core version. Between two releases, the section Unreleased names
        # each new tool. scripts/release_notes.py refuses a release while that section
        # holds text, so at a release the version's entry alone names each tool.
        package = Path(tools.__file__).resolve().parent
        root = package.parents[1]
        manifest = json.loads((package / "manifest.json").read_text(encoding="utf-8"))
        changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
        # The heading can carry the release date, as scripts/release_notes.py reads it.
        heading = re.compile(
            rf"^## {re.escape(manifest['version'])}(?: - .*)?$", re.MULTILINE
        )
        found = heading.search(changelog)
        assert found is not None, manifest["version"]
        after = changelog[found.end() :]
        entry = re.split(r"^## ", after, flags=re.MULTILINE)[0]
        unreleased = re.search(
            r"^## Unreleased\n(.*?)(?=^## )", changelog, re.MULTILINE | re.DOTALL
        )
        assert unreleased is not None
        entry += unreleased.group(1)
        self.assertEqual(
            set(re.findall(r"config_tools__\w+", entry)),
            {tool.name for tool in every_tool()},
        )
        mapping = (package / "converter" / "mapping.py").read_text(encoding="utf-8")
        (tested,) = re.findall(r'^TESTED_VERSION = "([^"]+)"$', mapping, re.MULTILINE)
        self.assertEqual(
            set(re.findall(r"\b\d{4}\.\d{1,2}\.\d+(?:b\d+)?\b", entry)), {tested}
        )

    def test_each_tool_with_a_change_code_asks_to_show_its_dry_run(self) -> None:
        # Finding D4: the MCP server gives the model no API prompt, so only a tool's
        # own texts can ask for the user's word before the change.
        for tool in every_tool():
            keys = [marker.key for marker in tool.parameters.schema]
            if "change_code" in keys:
                with self.subTest(tool=tool.name):
                    self.assertIn(const.SHOW_TEXT, tool.description)

    def test_no_tool_reads_the_raw_arguments(self) -> None:
        # Finding B10: the old check searched for two literal forms, and a read such as
        # tool_input.tool_args.get(...) passed it. Only CheckedTool.async_call reads
        # the raw arguments, through the schema.
        source = Path(tools.__file__).parent
        reads = [
            (path.relative_to(source).as_posix(), line.strip())
            for path in sorted(source.rglob("*.py"))
            for line in path.read_text(encoding="utf-8").splitlines()
            if "tool_args" in line
        ]
        self.assertEqual(
            reads,
            [
                (
                    "tools.py",
                    "arguments: dict[str, Any] = self.parameters(tool_input.tool_args)",
                )
            ],
        )


if __name__ == "__main__":
    unittest.main()
