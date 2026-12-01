"""Finding one automation in the UI automation editor's file, as a save and a delete do.

Each test reads through the delete's dry run, the path that the tools use (finding B10).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
import unittest

from support import Hass, RegistryEntry, for_kind, load

definitions = load("definitions")
automations = for_kind(definitions, definitions.AUTOMATION)

FILE = """\
- id: '1700000000001'
  alias: Morning lights
  triggers:
  - trigger: time
    at: 07:00:00
  actions:
  - action: light.turn_on
    target:
      entity_id: light.kitchen
- id: evening
  alias: Evening lights
  triggers: []
  actions: []
"""


class AutomationTest(unittest.TestCase):
    """Each test has its own configuration folder."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        self.file = self.folder / "automations.yaml"
        self.file.write_text(FILE, encoding="utf-8", newline="\n")
        self.hass = Hass(self.folder)
        self.hass.entity_registry.entries = [
            RegistryEntry("automation.morning_lights", "1700000000001", "automation"),
            RegistryEntry("automation.from_a_blueprint", "other", "another_platform"),
            RegistryEntry("light.kitchen", "abc", "hue"),
        ]

    def plan(self, automation: str):
        return asyncio.run(automations.async_plan_delete(self.hass, automation))

    def refused(self, automation: str) -> str:
        with self.assertRaises(automations.WriteRefused) as raised:
            self.plan(automation)
        return str(raised.exception)

    def test_found_by_its_id_with_its_entity(self) -> None:
        found = self.plan("1700000000001")
        self.assertEqual(found.key, "1700000000001")
        self.assertEqual(found.entity_id, "automation.morning_lights")
        self.assertEqual(found.now["alias"], "Morning lights")
        self.assertEqual(found.now["actions"][0]["action"], "light.turn_on")

    def test_found_by_its_entity_id(self) -> None:
        found = self.plan("automation.morning_lights")
        self.assertEqual(found.key, "1700000000001")
        self.assertEqual(found.now["alias"], "Morning lights")

    def test_item_with_no_entity_has_no_entity_id(self) -> None:
        self.assertIsNone(self.plan("evening").entity_id)

    def test_unknown_id_is_refused(self) -> None:
        self.assertIn("holds no automation 'no-such-id'", self.refused("no-such-id"))

    def test_entity_id_that_the_registry_does_not_hold_is_refused(self) -> None:
        self.assertIn("holds no automation", self.refused("automation.no_such_entity"))

    def test_entity_of_another_platform_is_refused(self) -> None:
        self.assertIn(
            "holds no automation", self.refused("automation.from_a_blueprint")
        )

    def test_folder_with_no_file_holds_no_item(self) -> None:
        self.file.unlink()
        self.assertIn("holds no automation 'evening'", self.refused("evening"))

    def test_empty_file_holds_no_item(self) -> None:
        self.file.write_text("", encoding="utf-8")
        self.assertIn("holds no automation 'evening'", self.refused("evening"))

    def test_file_that_is_no_list_is_refused_with_its_shape(self) -> None:
        self.file.write_text(
            "evening:\n  alias: a mapping\n", encoding="utf-8", newline="\n"
        )
        self.assertIn("holds a dict at its top", self.refused("evening"))

    def test_file_that_does_not_parse_is_refused_with_the_reason(self) -> None:
        # Finding B10: core's load_yaml raises HomeAssistantError, which the tool did
        # not catch, so the MCP server gave a protocol error.
        self.file.write_text("- id: [open\n", encoding="utf-8", newline="\n")
        message = self.refused("evening")
        self.assertIn("automations.yaml does not parse", message)

    def test_file_is_read_through_the_executor(self) -> None:
        self.plan("evening")
        self.assertEqual(self.hass.ran_in_executor, ["_read_content"])

    def test_key_of_an_id_is_the_id_and_needs_no_registry(self) -> None:
        self.assertEqual(automations.item_key(self.hass, "evening"), "evening")


if __name__ == "__main__":
    unittest.main()
