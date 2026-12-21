"""The integration's tools, and what Home Assistant gets from llm.py."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any, ClassVar
import unittest
from unittest import mock

from support import (
    REFUSED_KEY,
    Context,
    Hass,
    RegistryEntry,
    ToolInput,
    ToolResult,
    load,
)

const = load("const")
items = load("items")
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

    def test_no_tool_repeats_a_get_tool_of_home_assistant(self) -> None:
        # Home Assistant reads an automation, a script and a scene with its own tools
        # automation__get_config, script__get_config and scene__get_config from 2026.12
        # on, so the integration has no tool of that kind.
        names = {tool.name for tool in tools.all_tools()}
        for kind in ("automation", "script", "scene"):
            self.assertNotIn(f"config_tools__get_{kind}", names)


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
    """Calls to the tools save_automation and delete_automation."""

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

    def test_each_call_writes_debug_records_with_no_config_value(self) -> None:
        with self.assertLogs(tools._LOGGER, level="DEBUG") as logs:
            dry = self.call(
                tools.SaveAutomationTool, automation="evening", config=self.CONFIG
            )
            self.call(
                tools.SaveAutomationTool,
                automation="evening",
                config=self.CONFIG,
                change_code=dry.data["change_code"],
            )
        text = "\n".join(logs.output)
        self.assertIn(
            "Tool config_tools__save_automation called with "
            "{'automation': 'evening', 'config': '<dict of 4>'}",
            text,
        )
        self.assertIn("'change_code': 'given'", text)
        self.assertRegex(text, r"returned after \d+\.\d\d s: ok, dry_run=True")
        self.assertRegex(text, r"returned after \d+\.\d\d s: ok, done=True, record=")
        self.assertNotIn("Evening lights", text)
        self.assertNotIn(dry.data["change_code"], text)

    def test_refused_arguments_write_a_debug_record(self) -> None:
        with self.assertLogs(tools._LOGGER, level="DEBUG") as logs:
            result = self.call(tools.SaveAutomationTool, config=7)
        self.assertTrue(result.error)
        self.assertIn(
            "Tool config_tools__save_automation refused its arguments", logs.output[0]
        )

    def test_summaries_hide_each_value_that_names_no_item(self) -> None:
        self.assertEqual(
            tools.argument_summary(
                {
                    "entity_ids": ["sensor.a"],
                    "state_templates": {"sensor.a": "{{ 1 }}"},
                    "operations": [1, 2],
                    "expose": True,
                    "limit": 3,
                    "change_code": "abc",
                }
            ),
            {
                "change_code": "given",
                "entity_ids": ["sensor.a"],
                "expose": True,
                "limit": "<int>",
                "operations": "<list of 2>",
                "state_templates": "<dict of 1>",
            },
        )
        refused = ToolResult(data={"error": "no such item", "batch": "x"}, error=True)
        self.assertEqual(
            tools.result_summary(refused), "error, batch=x, reason: no such item"
        )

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
        # Finding D4: the next text asks for the user's word first.
        self.assertTrue(result.data["next"].startswith(const.SHOW_TEXT))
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
    """The six tools: two for each kind of item."""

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

    def test_each_kind_has_a_save_and_a_delete_tool(self) -> None:
        self.assertEqual(
            [tool.name for tool in tools.all_tools()],
            [
                f"config_tools__{verb}_{kind}"
                for kind in ("automation", "script", "scene")
                for verb in ("save", "delete")
            ],
        )

    def test_each_tool_takes_its_item_by_the_name_of_its_kind(self) -> None:
        for tool in tools.all_tools():
            kind = tool.name.rsplit("_", 1)[1]
            keys = [key.key for key in tool.parameters.schema]
            self.assertIn(kind, keys, tool.name)
            self.assertEqual(tool.kind.domain, kind, tool.name)

    def test_each_save_or_delete_tool_writes(self) -> None:
        for tool in tools.all_tools():
            self.assertIs(tool.annotations.read_only, False, tool.name)
            self.assertIs(tool.annotations.destructive, True, tool.name)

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

    def test_script_goes_through_dry_run_save_and_delete(self) -> None:
        scripts = self.folder / "scripts.yaml"
        self.assertIn("morning:", scripts.read_text(encoding="utf-8"))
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
        self.assertNotIn("morning:", scripts.read_text(encoding="utf-8"))

    def test_new_script_with_no_object_id_is_an_error_result(self) -> None:
        result = self.call(tools.SaveScriptTool, config={"sequence": []})
        self.assertTrue(result.error)
        self.assertIn("required key not provided at 'script'", result.data["error"])

    def test_scene_goes_through_dry_run_save_and_delete(self) -> None:
        scenes = self.folder / "scenes.yaml"
        self.assertIn("name: Movie night", scenes.read_text(encoding="utf-8"))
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
        text = scenes.read_text(encoding="utf-8")
        self.assertNotIn(f"id: {key}", text)
        self.assertIn("name: Movie night", text)

    def test_scene_config_in_the_platform_form_is_refused(self) -> None:
        # Finding B9: core wraps a scene config only when it holds no platform, and
        # imports a module by that name, so the editor's form holds neither key.
        for config in (
            {"platform": "homeassistant", "states": []},
            {"name": "X", "entities": {}, "states": []},
        ):
            with self.subTest(config=config):
                result = self.call(tools.SaveSceneTool, config=config)
                self.assertTrue(result.error)
                self.assertIn("platform or states", result.data["error"])

    def test_save_that_home_assistant_does_not_load_is_an_error(self) -> None:
        # Finding B4: when configuration.yaml includes no UI file, the reload passes
        # and loads no entity, and the tool answered done with no warning.
        self.hass.loads_ui_files = False
        config = {"name": "Cinema", "entities": {"light.sofa": "off"}}
        dry = self.call(tools.SaveSceneTool, config=config)
        done = self.call(
            tools.SaveSceneTool,
            scene=dry.data["id"],
            config=config,
            change_code=dry.data["change_code"],
        )
        self.assertTrue(done.error)
        self.assertIsNone(done.data["entity_id"])
        self.assertIn("loaded no entity", done.data["error"])

    def test_dry_run_names_each_key_that_the_save_drops(self) -> None:
        # Finding B3: core's scene__get_config returns no metadata, so a save of what
        # it read drops the key, and the dry run must say so.
        (self.folder / "scenes.yaml").write_text(
            "- id: movie\n  name: Movie night\n  entities: {}\n"
            "  metadata:\n    light.sofa:\n      entity_only: true\n",
            encoding="utf-8",
            newline="\n",
        )
        config = {"name": "Movie night", "entities": {}}
        dry = self.call(tools.SaveSceneTool, scene="movie", config=config)
        self.assertEqual(dry.data["dropped_keys"], ["metadata"])
        self.assertIn("metadata", dry.data["next"])
        same = self.call(
            tools.SaveSceneTool, scene="movie", config={**config, "metadata": {}}
        )
        self.assertEqual(same.data["dropped_keys"], [])

    def test_unknown_item_names_its_kind_in_the_error(self) -> None:
        for tool, kind in (
            (tools.DeleteScriptTool, "script"),
            (tools.DeleteSceneTool, "scene"),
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
        self.assertEqual(
            [tool.name for tool in got.tools], [tool.name for tool in expected]
        )
        self.assertEqual(len(got.tools), 44)
        self.assertEqual(len({tool.name for tool in got.tools}), 44)
        self.assertIn("config_tools__", got.prompt)
        self.assertIn("dashboards", got.prompt)
        self.assertIn("blueprint", got.prompt)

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


class SetupTest(unittest.TestCase):
    """B12: the setup imports llm.py, so a broken import fails the entry visibly."""

    def test_setup_imports_the_tool_modules_through_the_executor(self) -> None:
        package = load("__init__")
        imported: list[tuple[Any, ...]] = []

        async def import_job(function: Any, *arguments: Any) -> Any:
            imported.append(arguments)
            return function(*arguments)

        hass = SimpleNamespace(async_add_import_executor_job=import_job)
        # Finding D7: core accepts a boolean from a custom integration only as a
        # deprecated form (config_entries.py, _async_process_entry_method_result).
        self.assertIsNone(asyncio.run(package.async_setup_entry(hass, None)))
        self.assertIsNone(asyncio.run(package.async_unload_entry(hass, None)))
        self.assertEqual(imported, [(f"{llm.__package__}.llm",)])

    def test_broken_import_fails_the_setup(self) -> None:
        package = load("__init__")

        async def broken(function: Any, *arguments: Any) -> Any:
            raise ImportError("a core name moved")

        hass = SimpleNamespace(async_add_import_executor_job=broken)
        with self.assertRaises(ImportError):
            asyncio.run(package.async_setup_entry(hass, None))


if __name__ == "__main__":
    unittest.main()
