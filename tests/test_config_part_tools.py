"""The tool that finds parts of automations, scripts, scenes and blueprints.

The stand-in for Home Assistant holds the three UI files in its configuration folder,
the entity registry entries of their items, and two blueprint folders.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any
import unittest

from support import BlueprintFolder, Context, Hass, RegistryEntry, ToolInput, load

config_part_tools = load("config_part_tools")

TOOL = config_part_tools.FindConfigPartsTool
AUTOMATIONS = """\
- id: '1700000000001'
  alias: Example lamp at dusk
  mode: queued
  triggers:
  - trigger: state
    entity_id: binary_sensor.example_door
    to: 'on'
  actions:
  - action: light.turn_on
    target:
      entity_id: light.example_lamp
  - action: hassio.host_reboot
- id: '1700000000003'
  alias: Example fan at night
  triggers:
  - trigger: time
    at: '23:00:00'
  actions:
  - action: fan.turn_off
    target:
      entity_id: fan.example_fan
"""
SCRIPTS = """\
example_routine:
  alias: Example routine
  mode: queued
  sequence:
  - action: light.turn_off
    target:
      entity_id: light.example_lamp
"""
SCENES = """\
- id: '1700000000002'
  name: Example evening
  entities:
    light.example_lamp:
      state: 'on'
    fan.example_fan: 'off'
"""
BLUEPRINT = """\
blueprint:
  name: Example motion lamp
  domain: automation
  input:
    motion:
      name: Motion
    lamp:
      name: Lamp
triggers:
- trigger: state
  entity_id: !input motion
actions:
- action: light.turn_on
  target:
    entity_id: !input lamp
"""


class ToolCase(unittest.TestCase):
    """A stand-in with two automations, a script, a scene and a blueprint."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.hass = Hass(self.folder)
        for name, text in (
            ("automations.yaml", AUTOMATIONS),
            ("scripts.yaml", SCRIPTS),
            ("scenes.yaml", SCENES),
        ):
            (self.folder / name).write_text(text, encoding="utf-8", newline="\n")
        self.hass.entity_registry.entries = [
            RegistryEntry(
                "automation.example_lamp_at_dusk", "1700000000001", "automation"
            ),
            RegistryEntry("script.example_routine", "example_routine", "script"),
            RegistryEntry("scene.example_evening", "1700000000002", "homeassistant"),
        ]
        BlueprintFolder(self.hass, "automation")
        BlueprintFolder(self.hass, "script")
        self.blueprint = (
            self.folder / "blueprints" / "automation" / "example" / "motion_lamp.yaml"
        )
        self.blueprint.parent.mkdir(parents=True)
        self.blueprint.write_text(BLUEPRINT, encoding="utf-8", newline="\n")

    def call(self, **arguments: Any) -> Any:
        tool = TOOL()
        context = SimpleNamespace(context=Context(user_id="user-1"))
        return asyncio.run(
            tool.async_call(self.hass, ToolInput(tool.name, arguments), context)
        )

    def found(self, **arguments: Any) -> list[tuple[str, str, str]]:
        result = self.call(**arguments)
        self.assertFalse(result.error, result.data)
        return [
            (row["kind"], row["id"], row["pointer"]) for row in result.data["matches"]
        ]


class SearchTest(ToolCase):
    """The search over each kind, with its filters."""

    def test_entity_across_each_kind(self) -> None:
        result = self.call(entities=["light.example_lamp"])
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            result.data["matches"],
            [
                {
                    "kind": "automation",
                    "id": "1700000000001",
                    "entity_id": "automation.example_lamp_at_dusk",
                    "name": "Example lamp at dusk",
                    "pointer": "/actions/0",
                    "part": "action",
                    "type": "light.turn_on",
                },
                {
                    "kind": "script",
                    "id": "example_routine",
                    "entity_id": "script.example_routine",
                    "name": "Example routine",
                    "pointer": "/sequence/0",
                    "part": "action",
                    "type": "light.turn_off",
                },
                {
                    "kind": "scene",
                    "id": "1700000000002",
                    "entity_id": "scene.example_evening",
                    "name": "Example evening",
                    "pointer": "/entities/light.example_lamp",
                    "part": "entity",
                    "type": None,
                },
            ],
        )
        self.assertEqual(
            (result.data["count"], result.data["limited"], result.data["skipped"]),
            (3, False, []),
        )

    def test_action_finds_the_item_that_calls_it(self) -> None:
        self.assertEqual(
            self.found(actions=["hassio.host_reboot"]),
            [("automation", "1700000000001", "/actions/1")],
        )

    def test_key_with_a_value_finds_each_item_in_a_mode(self) -> None:
        self.assertEqual(
            self.found(key="mode", value="queued"),
            [
                ("automation", "1700000000001", ""),
                ("script", "example_routine", ""),
            ],
        )

    def test_kinds_and_parts_narrow_the_search(self) -> None:
        self.assertEqual(
            self.found(kinds=["script", "scene"], domains=["fan"]),
            [("scene", "1700000000002", "/entities/fan.example_fan")],
        )
        self.assertEqual(
            self.found(parts=["trigger"], text="23:00"),
            [("automation", "1700000000003", "/triggers/0")],
        )

    def test_items_by_entity_id_by_id_and_by_blueprint_path(self) -> None:
        self.assertEqual(
            self.found(items=["automation.example_lamp_at_dusk"], parts=["item"]),
            [("automation", "1700000000001", "")],
        )
        self.assertEqual(
            self.found(items=["1700000000003"], parts=["item"]),
            [("automation", "1700000000003", "")],
        )
        self.assertEqual(
            self.found(items=["automation/example/motion_lamp.yaml"], parts=["input"]),
            [
                (
                    "blueprint",
                    "automation/example/motion_lamp.yaml",
                    "/blueprint/input/motion",
                ),
                (
                    "blueprint",
                    "automation/example/motion_lamp.yaml",
                    "/blueprint/input/lamp",
                ),
            ],
        )

    def test_unknown_item_is_refused(self) -> None:
        result = self.call(items=["automation.no_such_item"])
        self.assertTrue(result.error)
        self.assertIn("automation.no_such_item", result.data["error"])

    def test_blueprint_input_tag_is_text_and_its_yaml_keeps_the_tag(self) -> None:
        result = self.call(kinds=["blueprint"], text="!input lamp", include_config=True)
        self.assertFalse(result.error, result.data)
        (row,) = result.data["matches"]
        self.assertEqual(
            {
                key: row[key]
                for key in ("kind", "id", "domain", "path", "name", "pointer")
            },
            {
                "kind": "blueprint",
                "id": "automation/example/motion_lamp.yaml",
                "domain": "automation",
                "path": "example/motion_lamp.yaml",
                "name": "Example motion lamp",
                "pointer": "/actions/0",
            },
        )
        self.assertIsNone(row["entity_id"])
        self.assertIn("entity_id: !input lamp", row["yaml"])

    def test_include_config_gives_each_part_as_yaml(self) -> None:
        result = self.call(actions=["fan"], include_config=True)
        (row,) = result.data["matches"]
        self.assertEqual(
            row["yaml"],
            "action: fan.turn_off\ntarget:\n  entity_id: fan.example_fan\n",
        )
        plain = self.call(actions=["fan"])
        self.assertNotIn("yaml", plain.data["matches"][0])

    def test_limit_cuts_the_rows_and_says_so(self) -> None:
        result = self.call(parts=["action"], limit=2)
        self.assertEqual(len(result.data["matches"]), 2)
        self.assertEqual(result.data["count"], 5)
        self.assertIs(result.data["limited"], True)

    def test_an_item_without_its_entity_has_no_entity_id(self) -> None:
        (row,) = self.call(items=["1700000000003"], parts=["item"]).data["matches"]
        self.assertIsNone(row["entity_id"])
        self.assertEqual(row["name"], "Example fan at night")


class FaultTest(ToolCase):
    """What a call that the tool refuses, and a file that does not read, give."""

    def test_unknown_kind_part_kind_and_a_value_without_its_key(self) -> None:
        for arguments, text in (
            ({"kinds": ["dashboard"]}, "automation, script, scene, blueprint"),
            ({"parts": ["card"]}, "item, trigger"),
            ({"value": "queued"}, "needs the key"),
        ):
            with self.subTest(arguments=arguments):
                result = self.call(**arguments)
                self.assertTrue(result.error)
                self.assertIn(text, result.data["error"])

    def test_file_that_does_not_parse_is_skipped_with_its_reason(self) -> None:
        (self.folder / "scripts.yaml").write_text("a: [", encoding="utf-8")
        result = self.call(entities=["light.example_lamp"])
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            [row["kind"] for row in result.data["matches"]], ["automation", "scene"]
        )
        (skipped,) = result.data["skipped"]
        self.assertEqual(skipped["kind"], "script")
        self.assertIn("scripts.yaml", skipped["error"])

    def test_blueprint_that_does_not_load_is_skipped_with_its_reason(self) -> None:
        broken = self.blueprint.parent / "broken.yaml"
        broken.write_text("blueprint:\n  name: Example broken\n", encoding="utf-8")
        result = self.call(kinds=["blueprint"])
        self.assertFalse(result.error, result.data)
        (skipped,) = result.data["skipped"]
        self.assertEqual(
            (skipped["kind"], skipped["id"]),
            ("blueprint", "automation/example/broken.yaml"),
        )
        self.assertTrue(skipped["error"])

    def test_no_ui_file_and_no_blueprint_domain_give_no_match(self) -> None:
        for name in ("automations.yaml", "scripts.yaml", "scenes.yaml"):
            (self.folder / name).unlink()
        self.hass.data.pop("blueprint")
        result = self.call()
        self.assertFalse(result.error, result.data)
        self.assertEqual((result.data["matches"], result.data["count"]), ([], 0))


class ToolTest(unittest.TestCase):
    """What the tool says of itself."""

    def test_tool_reads_only_and_takes_only_optional_arguments(self) -> None:
        tool = TOOL()
        self.assertEqual(tool.name, "config_tools__find_config_parts")
        self.assertIs(tool.annotations.read_only, True)
        self.assertIs(tool.annotations.destructive, False)
        markers = {
            marker.key: type(marker).__name__ for marker in tool.parameters.schema
        }
        self.assertEqual(
            markers,
            {
                key: "Optional"
                for key in (
                    "kinds",
                    "items",
                    "parts",
                    "entities",
                    "domains",
                    "actions",
                    "key",
                    "value",
                    "text",
                    "include_config",
                    "limit",
                )
            },
        )
        for text in ("JSON Pointer", "count", "limited"):
            self.assertIn(text, tool.description)


if __name__ == "__main__":
    unittest.main()
