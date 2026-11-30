"""The tools of the integration, and what Home Assistant gets from llm.py."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any, ClassVar
import unittest
from unittest import mock

from support import REFUSED_KEY, Context, Hass, RegistryEntry, ToolInput, load

const = load("const")
items = load("items")
tools = load("tools")
dashboard_tools = load("dashboard_tools")
converter_tools = load("converter_tools")
entry_tools = load("entry_tools")
setting_tools = load("setting_tools")
helper_tools = load("helper_tools")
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

    def test_result_holds_the_item_its_text_and_its_content_code(self) -> None:
        # The code of a get fits no write tool, so it has another name (L1).
        result = self.call("automation.evening_lights")
        self.assertFalse(result.error)
        self.assertEqual(result.data["id"], "evening")
        self.assertEqual(result.data["entity_id"], "automation.evening_lights")
        self.assertEqual(result.data["config"]["alias"], "Evening lights")
        self.assertIn("alias: Evening lights", result.data["yaml"])
        self.assertEqual(
            result.data["content_code"], items.change_code(result.data["config"])
        )
        self.assertNotIn("change_code", result.data)

    def test_result_is_json(self) -> None:
        result = self.call("evening")
        self.assertEqual(json.loads(json.dumps(result.data)), result.data)

    def test_unknown_automation_is_an_error_that_names_what_was_asked(self) -> None:
        result = self.call("automation.no_such_entity")
        self.assertTrue(result.error)
        self.assertIn("automation.no_such_entity", result.data["error"])
        self.assertEqual(list(result.data), ["error"])


class WriteToolFrameTest(unittest.TestCase):
    """What the two tools that write declare."""

    def test_each_write_tool_says_that_it_changes_what_exists(self) -> None:
        for tool in (tools.SaveAutomationTool, tools.DeleteAutomationTool):
            notes = tool.annotations
            self.assertEqual(
                (
                    notes.read_only,
                    notes.destructive,
                    notes.idempotent,
                    notes.open_world,
                ),
                (False, True, False, False),
                tool.name,
            )

    def test_save_needs_the_configuration_and_takes_two_more_arguments(self) -> None:
        keys = {
            key.key: type(key).__name__
            for key in tools.SaveAutomationTool.parameters.schema
        }
        self.assertEqual(
            keys,
            {"config": "Required", "automation": "Optional", "change_code": "Optional"},
        )

    def test_delete_needs_the_automation_and_takes_the_change_code(self) -> None:
        keys = {
            key.key: type(key).__name__
            for key in tools.DeleteAutomationTool.parameters.schema
        }
        self.assertEqual(keys, {"automation": "Required", "change_code": "Optional"})

    def test_each_argument_has_a_description(self) -> None:
        for tool in tools.all_tools():
            for key in tool.parameters.schema:
                self.assertTrue(key.description, f"{tool.name} {key.key}")

    def test_each_write_tool_describes_the_dry_run(self) -> None:
        for tool in (tools.SaveAutomationTool, tools.DeleteAutomationTool):
            self.assertIn("dry run", tool.description, tool.name)
            self.assertIn("change code", tool.description, tool.name)


class WriteToolCallTest(unittest.TestCase):
    """Calls of the tools save_automation and delete_automation."""

    CONFIG: ClassVar[dict[str, Any]] = {
        "alias": "Evening lights",
        "triggers": [],
        "actions": [],
        "mode": "single",
    }

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        self.file = self.folder / "automations.yaml"
        self.file.write_text(FILE, encoding="utf-8", newline="\n")
        self.hass = Hass(self.folder)
        self.hass.entity_registry.entries = [
            RegistryEntry("automation.evening_lights", "evening", "automation")
        ]
        self.hass.state_values["automation.evening_lights"] = "on"
        self.llm_context = SimpleNamespace(context=Context(user_id="user-1"))

    def call(self, tool, **arguments):
        tool_input = ToolInput(tool.name, arguments)
        return asyncio.run(tool().async_call(self.hass, tool_input, self.llm_context))

    def test_save_with_no_change_code_is_a_dry_run_that_changes_nothing(self) -> None:
        result = self.call(
            tools.SaveAutomationTool, automation="evening", config=self.CONFIG
        )
        self.assertFalse(result.error)
        self.assertIs(result.data["dry_run"], True)
        self.assertIs(result.data["exists"], True)
        self.assertEqual(result.data["id"], "evening")
        self.assertIn("alias: Evening lights", result.data["now"])
        self.assertIn("mode: single", result.data["new"])
        self.assertNotIn("mode: single", result.data["now"])
        self.assertRegex(result.data["change_code"], r"^[0-9a-f]{16}$")
        self.assertIn(result.data["change_code"], result.data["next"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), FILE)
        self.assertEqual(json.loads(json.dumps(result.data)), result.data)

    def test_save_with_the_change_code_of_the_dry_run_makes_the_change(self) -> None:
        dry = self.call(
            tools.SaveAutomationTool, automation="evening", config=self.CONFIG
        )
        result = self.call(
            tools.SaveAutomationTool,
            automation="evening",
            config=self.CONFIG,
            change_code=dry.data["change_code"],
        )
        self.assertFalse(result.error)
        self.assertIs(result.data["done"], True)
        self.assertEqual(result.data["config"]["mode"], "single")
        self.assertEqual(result.data["yaml"], dry.data["new"])
        self.assertEqual(result.data["entity_id"], "automation.evening_lights")
        self.assertEqual(result.data["state"], "on")
        self.assertTrue(Path(result.data["record"]).is_file())
        self.assertIn("mode: single", self.file.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(json.dumps(result.data)), result.data)

    def test_dry_run_of_a_new_automation_returns_its_new_id(self) -> None:
        dry = self.call(tools.SaveAutomationTool, config=self.CONFIG)
        self.assertIs(dry.data["exists"], False)
        self.assertIsNone(dry.data["now"])
        self.assertIn(dry.data["id"], dry.data["next"])
        made = self.call(
            tools.SaveAutomationTool,
            automation=dry.data["id"],
            config=self.CONFIG,
            change_code=dry.data["change_code"],
        )
        self.assertIs(made.data["done"], True)
        self.assertEqual(made.data["id"], dry.data["id"])

    def test_change_code_with_no_automation_is_refused(self) -> None:
        result = self.call(
            tools.SaveAutomationTool, config=self.CONFIG, change_code="0" * 16
        )
        self.assertTrue(result.error)
        self.assertIn("the ID that the dry run returned", result.data["error"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), FILE)

    def test_wrong_change_code_is_an_error_result_and_changes_nothing(self) -> None:
        result = self.call(
            tools.SaveAutomationTool,
            automation="evening",
            config=self.CONFIG,
            change_code="0" * 16,
        )
        self.assertTrue(result.error)
        self.assertEqual(list(result.data), ["error"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), FILE)

    def test_configuration_that_home_assistant_refuses_is_an_error_result(self) -> None:
        result = self.call(
            tools.SaveAutomationTool,
            automation="evening",
            config={**self.CONFIG, REFUSED_KEY: "invalid"},
        )
        self.assertTrue(result.error)
        self.assertIn("Home Assistant refuses the configuration", result.data["error"])

    def test_delete_is_a_dry_run_first_and_then_deletes(self) -> None:
        dry = self.call(tools.DeleteAutomationTool, automation="evening")
        self.assertIs(dry.data["dry_run"], True)
        self.assertIsNone(dry.data["new"])
        self.assertIn("alias: Evening lights", dry.data["now"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), FILE)
        gone = self.call(
            tools.DeleteAutomationTool,
            automation="evening",
            change_code=dry.data["change_code"],
        )
        self.assertIs(gone.data["done"], True)
        self.assertIsNone(gone.data["config"])
        self.assertIsNone(gone.data["yaml"])
        self.assertIsNone(gone.data["entity_id"])
        self.assertNotIn("Evening lights", self.file.read_text(encoding="utf-8"))

    def test_delete_of_an_unknown_automation_is_an_error_result(self) -> None:
        result = self.call(tools.DeleteAutomationTool, automation="no-such-id")
        self.assertTrue(result.error)
        self.assertIn("no-such-id", result.data["error"])

    def test_record_that_does_not_reach_the_disk_stops_the_save(self) -> None:
        dry = self.call(
            tools.SaveAutomationTool, automation="evening", config=self.CONFIG
        )
        records = load("records")
        with mock.patch.object(
            load("definitions"),
            "write_record",
            side_effect=records.RecordError("The record does not read back."),
        ):
            result = self.call(
                tools.SaveAutomationTool,
                automation="evening",
                config=self.CONFIG,
                change_code=dry.data["change_code"],
            )
        self.assertTrue(result.error)
        self.assertIn("does not read back", result.data["error"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), FILE)


class KindToolsTest(unittest.TestCase):
    """The nine tools: three for each kind of item."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        (self.folder / "scripts.yaml").write_text(
            "morning:\n  alias: Morning routine\n  sequence: []\n",
            encoding="utf-8",
            newline="\n",
        )
        (self.folder / "scenes.yaml").write_text(
            "- id: movie\n  name: Movie night\n  entities: {}\n",
            encoding="utf-8",
            newline="\n",
        )
        self.hass = Hass(self.folder)
        self.llm_context = SimpleNamespace(context=Context(user_id="user-1"))

    def call(self, tool, **arguments):
        tool_input = ToolInput(tool.name, arguments)
        return asyncio.run(tool().async_call(self.hass, tool_input, self.llm_context))

    def test_each_kind_has_a_get_a_save_and_a_delete_tool(self) -> None:
        self.assertEqual(
            [tool.name for tool in tools.all_tools()],
            [
                f"config_tools__{verb}_{kind}"
                for kind in ("automation", "script", "scene")
                for verb in ("get", "save", "delete")
            ],
        )

    def test_each_tool_takes_its_item_by_the_name_of_its_kind(self) -> None:
        for tool in tools.all_tools():
            kind = tool.name.rsplit("_", 1)[1]
            keys = [key.key for key in tool.parameters.schema]
            self.assertIn(kind, keys, tool.name)
            self.assertEqual(tool.kind.domain, kind, tool.name)

    def test_a_get_tool_reads_and_a_save_or_delete_tool_writes(self) -> None:
        for tool in tools.all_tools():
            reads = tool.name.startswith("config_tools__get_")
            self.assertIs(tool.annotations.read_only, reads, tool.name)
            self.assertIs(tool.annotations.destructive, not reads, tool.name)

    def test_save_of_a_script_needs_the_script_and_the_others_do_not(self) -> None:
        def kind_of_key(tool, name: str) -> str:
            return next(
                type(key).__name__ for key in tool.parameters.schema if key.key == name
            )

        self.assertEqual(kind_of_key(tools.SaveScriptTool, "script"), "Required")
        self.assertEqual(kind_of_key(tools.SaveSceneTool, "scene"), "Optional")
        self.assertEqual(
            kind_of_key(tools.SaveAutomationTool, "automation"), "Optional"
        )

    def test_script_goes_through_get_dry_run_save_and_delete(self) -> None:
        got = self.call(tools.GetScriptTool, script="morning")
        self.assertEqual(got.data["id"], "morning")
        config = {"alias": "Morning routine", "sequence": [], "mode": "single"}
        dry = self.call(tools.SaveScriptTool, script="morning", config=config)
        self.assertIs(dry.data["dry_run"], True)
        self.assertIn("script 'morning'", dry.data["next"])
        done = self.call(
            tools.SaveScriptTool,
            script="morning",
            config=config,
            change_code=dry.data["change_code"],
        )
        self.assertIs(done.data["done"], True)
        self.assertEqual(done.data["config"], config)
        self.assertEqual(done.data["entity_id"], "script.morning")
        dry = self.call(tools.DeleteScriptTool, script="script.morning")
        gone = self.call(
            tools.DeleteScriptTool,
            script="script.morning",
            change_code=dry.data["change_code"],
        )
        self.assertIs(gone.data["done"], True)
        self.assertTrue(self.call(tools.GetScriptTool, script="morning").error)

    def test_new_script_with_no_object_id_is_an_error_result(self) -> None:
        result = self.call(tools.SaveScriptTool, config={"sequence": []})
        self.assertTrue(result.error)
        self.assertIn("required key not provided at 'script'", result.data["error"])

    def test_scene_goes_through_get_dry_run_save_and_delete(self) -> None:
        got = self.call(tools.GetSceneTool, scene="movie")
        self.assertEqual(got.data["config"]["name"], "Movie night")
        config = {"name": "Cinema", "entities": {"light.sofa": "off"}}
        dry = self.call(tools.SaveSceneTool, config=config)
        self.assertIs(dry.data["exists"], False)
        key = dry.data["id"]
        done = self.call(
            tools.SaveSceneTool,
            scene=key,
            config=config,
            change_code=dry.data["change_code"],
        )
        self.assertIs(done.data["done"], True)
        self.assertEqual(done.data["config"]["id"], key)
        self.assertEqual(done.data["entity_id"], f"scene.{key}")
        dry = self.call(tools.DeleteSceneTool, scene=key)
        gone = self.call(
            tools.DeleteSceneTool, scene=key, change_code=dry.data["change_code"]
        )
        self.assertIs(gone.data["done"], True)
        self.assertTrue(self.call(tools.GetSceneTool, scene=key).error)
        self.assertFalse(self.call(tools.GetSceneTool, scene="movie").error)

    def test_unknown_item_names_its_kind_in_the_error(self) -> None:
        for tool, kind in (
            (tools.GetScriptTool, "script"),
            (tools.GetSceneTool, "scene"),
        ):
            result = self.call(tool, **{kind: "no_such_item"})
            self.assertTrue(result.error)
            self.assertIn(f"holds no {kind} 'no_such_item'", result.data["error"])


class PlatformTest(unittest.TestCase):
    """What async_get_tools returns for a tool set."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)

    def test_set_home_assistant_gets_each_tool_and_a_prompt(self) -> None:
        got = llm.async_get_tools(Hass(self.folder), object(), "homeassistant")
        expected = [
            *tools.all_tools(),
            *dashboard_tools.dashboard_tools(),
            *converter_tools.converter_tools(),
            *entry_tools.entry_tools(),
            *setting_tools.setting_tools(),
            *helper_tools.helper_tools(),
        ]
        self.assertEqual(
            [tool.name for tool in got.tools], [tool.name for tool in expected]
        )
        self.assertEqual(len(got.tools), 23)
        self.assertEqual(len({tool.name for tool in got.tools}), 23)
        self.assertIn("config_tools__", got.prompt)
        self.assertIn("dashboards", got.prompt)

    def test_readme_and_changelog_name_each_tool(self) -> None:
        got = llm.async_get_tools(Hass(self.folder), object(), "homeassistant")
        root = Path(__file__).resolve().parents[1]
        for document in ("README.md", "CHANGELOG.md"):
            text = (root / document).read_text(encoding="utf-8")
            for tool in got.tools:
                with self.subTest(document=document, tool=tool.name):
                    self.assertIn(f"`{tool.name}`", text)

    def test_each_other_set_gets_nothing(self) -> None:
        hass = Hass(self.folder)
        for api_id in ("assist", "config_tools", ""):
            self.assertIsNone(llm.async_get_tools(hass, object(), api_id), api_id)

    def test_no_loaded_entry_gives_nothing(self) -> None:
        hass = Hass(self.folder, loaded_entries=0)
        self.assertIsNone(llm.async_get_tools(hass, object(), "homeassistant"))


if __name__ == "__main__":
    unittest.main()
