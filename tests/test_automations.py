"""The read of one automation from the file of the UI's automation editor."""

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
        (self.folder / "automations.yaml").write_text(
            FILE, encoding="utf-8", newline="\n"
        )
        self.hass = Hass(self.folder)
        self.hass.entity_registry.entries = [
            RegistryEntry("automation.morning_lights", "1700000000001", "automation"),
            RegistryEntry("automation.from_a_blueprint", "other", "another_platform"),
            RegistryEntry("light.kitchen", "abc", "hue"),
        ]

    def get(self, automation: str):
        return asyncio.run(automations.async_get(self.hass, automation))

    def test_found_by_its_id_with_its_entity(self) -> None:
        found = self.get("1700000000001")
        self.assertEqual(found.key, "1700000000001")
        self.assertEqual(found.entity_id, "automation.morning_lights")
        self.assertEqual(found.config["alias"], "Morning lights")
        self.assertEqual(found.config["actions"][0]["action"], "light.turn_on")

    def test_found_by_its_entity_id(self) -> None:
        found = self.get("automation.morning_lights")
        self.assertEqual(found.key, "1700000000001")
        self.assertEqual(found.config["alias"], "Morning lights")

    def test_yaml_text_holds_the_item(self) -> None:
        found = self.get("evening")
        self.assertIn("alias: Evening lights", found.yaml)
        self.assertIn("id: evening", found.yaml)
        self.assertNotIn("Morning lights", found.yaml)

    def test_item_with_no_entity_has_no_entity_id(self) -> None:
        self.assertIsNone(self.get("evening").entity_id)

    def test_unknown_id_gives_none(self) -> None:
        self.assertIsNone(self.get("no-such-id"))

    def test_entity_id_that_the_registry_does_not_hold_gives_none(self) -> None:
        self.assertIsNone(self.get("automation.no_such_entity"))

    def test_entity_of_another_platform_gives_none(self) -> None:
        self.assertIsNone(self.get("automation.from_a_blueprint"))

    def test_folder_with_no_file_gives_none(self) -> None:
        (self.folder / "automations.yaml").unlink()
        self.assertIsNone(self.get("evening"))

    def test_file_that_is_no_list_gives_none(self) -> None:
        (self.folder / "automations.yaml").write_text(
            "evening:\n  alias: a mapping\n", encoding="utf-8", newline="\n"
        )
        self.assertIsNone(self.get("evening"))

    def test_empty_file_gives_none(self) -> None:
        (self.folder / "automations.yaml").write_text("", encoding="utf-8")
        self.assertIsNone(self.get("evening"))

    def test_file_is_read_through_the_executor(self) -> None:
        self.get("evening")
        self.assertEqual(self.hass.ran_in_executor, ["_read_content"])

    def test_key_of_an_id_is_the_id_and_needs_no_registry(self) -> None:
        self.assertEqual(automations.item_key(self.hass, "evening"), "evening")


if __name__ == "__main__":
    unittest.main()
