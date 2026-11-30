"""The tools of the integration, and what Home Assistant gets from llm.py."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tempfile
import unittest

from support import Hass, RegistryEntry, ToolInput, load

const = load("const")
items = load("items")
tools = load("tools")
llm = load("llm")

FILE = """\
- id: evening
  alias: Evening lights
  triggers: []
  actions: []
"""


class ToolFrameTest(unittest.TestCase):
    """What each tool declares."""

    def test_each_tool_name_is_unique_and_has_the_prefix_of_the_domain(self) -> None:
        names = [tool.name for tool in tools.all_tools()]
        self.assertEqual(len(names), len(set(names)))
        for name in names:
            self.assertTrue(name.startswith("config_tools__"), name)

    def test_each_tool_names_the_integration_a_title_and_a_description(self) -> None:
        for tool in tools.all_tools():
            self.assertEqual(tool.integration, const.DOMAIN, tool.name)
            self.assertTrue(tool.title, tool.name)
            self.assertTrue(tool.description, tool.name)

    def test_get_automation_only_reads(self) -> None:
        notes = tools.GetAutomationTool.annotations
        self.assertEqual(
            (notes.read_only, notes.destructive, notes.idempotent, notes.open_world),
            (True, False, True, False),
        )

    def test_get_automation_needs_the_one_argument_automation(self) -> None:
        keys = list(tools.GetAutomationTool.parameters.schema)
        self.assertEqual([key.key for key in keys], ["automation"])
        self.assertEqual(type(keys[0]).__name__, "Required")
        self.assertTrue(keys[0].description)
        self.assertIs(tools.GetAutomationTool.parameters.schema[keys[0]], str)


class GetAutomationTest(unittest.TestCase):
    """A call of the tool get_automation."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        folder = Path(self._tmp.name)
        (folder / "automations.yaml").write_text(FILE, encoding="utf-8", newline="\n")
        self.hass = Hass(folder)
        self.hass.entity_registry.entries = [
            RegistryEntry("automation.evening_lights", "evening", "automation")
        ]

    def call(self, automation: str):
        tool = tools.GetAutomationTool()
        tool_input = ToolInput(tool.name, {"automation": automation})
        return asyncio.run(tool.async_call(self.hass, tool_input, object()))

    def test_result_holds_the_item_its_text_and_its_change_code(self) -> None:
        result = self.call("automation.evening_lights")
        self.assertFalse(result.error)
        self.assertEqual(result.data["id"], "evening")
        self.assertEqual(result.data["entity_id"], "automation.evening_lights")
        self.assertEqual(result.data["config"]["alias"], "Evening lights")
        self.assertIn("alias: Evening lights", result.data["yaml"])
        self.assertEqual(
            result.data["change_code"], items.change_code(result.data["config"])
        )

    def test_result_is_json(self) -> None:
        result = self.call("evening")
        self.assertEqual(json.loads(json.dumps(result.data)), result.data)

    def test_unknown_automation_is_an_error_that_names_what_was_asked(self) -> None:
        result = self.call("automation.no_such_entity")
        self.assertTrue(result.error)
        self.assertIn("automation.no_such_entity", result.data["error"])
        self.assertEqual(list(result.data), ["error"])


class PlatformTest(unittest.TestCase):
    """What async_get_tools returns for a tool set."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)

    def test_set_home_assistant_gets_each_tool_and_a_prompt(self) -> None:
        got = llm.async_get_tools(Hass(self.folder), object(), "homeassistant")
        self.assertEqual(
            [tool.name for tool in got.tools],
            [tool.name for tool in tools.all_tools()],
        )
        self.assertIn("config_tools__", got.prompt)

    def test_each_other_set_gets_nothing(self) -> None:
        hass = Hass(self.folder)
        for api_id in ("assist", "config_tools", ""):
            self.assertIsNone(llm.async_get_tools(hass, object(), api_id), api_id)

    def test_no_loaded_entry_gives_nothing(self) -> None:
        hass = Hass(self.folder, loaded_entries=0)
        self.assertIsNone(llm.async_get_tools(hass, object(), "homeassistant"))


if __name__ == "__main__":
    unittest.main()
