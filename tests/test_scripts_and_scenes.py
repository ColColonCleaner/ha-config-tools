"""The read, the save and the delete of a script and of a scene.

The script file is a mapping by the script's object ID. The scene file is a list of items
with an ID, as the automation file is.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tempfile
import unittest

import support
from support import Context, Hass, RegistryEntry, for_kind, load
import yaml

definitions = load("definitions")
scripts = for_kind(definitions, definitions.SCRIPT)
scenes = for_kind(definitions, definitions.SCENE)

SCRIPTS = """\
first:
  alias: First
  sequence: []
morning:
  alias: Morning routine
  description: old text
  sequence: []
  mode: single
last:
  alias: Last
  sequence: []
"""
SCENES = """\
- id: '1700000000001'
  name: First
  entities: {}
- id: movie
  name: Movie night
  entities:
    light.sofa:
      state: 'on'
  icon: mdi:movie
"""
NEW_SCRIPT = {"alias": "Morning routine", "sequence": [{"delay": {"seconds": 1}}]}
NEW_SCENE = {
    "icon": "mdi:movie-open",
    "entities": {"light.sofa": {"state": "off"}},
    "name": "Movie night",
}


class KindTest(unittest.TestCase):
    """Each test has its own configuration folder with a script file and a scene file."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        self.script_file = self.folder / "scripts.yaml"
        self.scene_file = self.folder / "scenes.yaml"
        self.script_file.write_text(SCRIPTS, encoding="utf-8", newline="\n")
        self.scene_file.write_text(SCENES, encoding="utf-8", newline="\n")
        self.hass = Hass(self.folder)
        self.hass.entity_registry.entries = [
            RegistryEntry("script.morning_renamed", "morning", "script"),
            RegistryEntry("scene.movie_night", "movie", "homeassistant"),
            RegistryEntry("scene.of_another_platform", "other", "hue"),
        ]
        self.hass.state_values["script.morning_renamed"] = "off"
        self.context = Context(user_id="user-1")
        support.validated.clear()

    def run_(self, coroutine):
        return asyncio.run(coroutine)

    def refused(self, kind, coroutine) -> str:
        with self.assertRaises(kind.WriteRefused) as raised:
            self.run_(coroutine)
        return str(raised.exception)

    def records(self) -> list[dict]:
        folder = self.folder / "config_tools" / "records"
        if not folder.is_dir():
            return []
        return [
            json.loads(path.read_text(encoding="utf-8"))
            for path in sorted(folder.iterdir())
        ]


class ScriptTest(KindTest):
    """A script in the script file."""

    def in_file(self) -> dict:
        return yaml.safe_load(self.script_file.read_text(encoding="utf-8"))

    def test_found_by_its_object_id_and_by_its_entity_id(self) -> None:
        by_key = self.run_(scripts.async_plan_delete(self.hass, "morning"))
        by_entity = self.run_(
            scripts.async_plan_delete(self.hass, "script.morning_renamed")
        )
        self.assertEqual(by_key, by_entity)
        self.assertEqual(by_key.key, "morning")
        self.assertEqual(by_key.entity_id, "script.morning_renamed")
        self.assertEqual(by_key.now["alias"], "Morning routine")
        self.assertNotIn("id", by_key.now)

    def test_unknown_script_is_refused(self) -> None:
        for name in ("no_such_script", "script.no_entity"):
            with self.subTest(name=name):
                with self.assertRaises(scripts.WriteRefused) as raised:
                    self.run_(scripts.async_plan_delete(self.hass, name))
                self.assertIn("holds no script", str(raised.exception))

    def test_file_that_is_no_mapping_is_refused_with_its_shape(self) -> None:
        self.script_file.write_text("- a list\n", encoding="utf-8", newline="\n")
        with self.assertRaises(scripts.WriteRefused) as raised:
            self.run_(scripts.async_plan_delete(self.hass, "morning"))
        self.assertIn("holds a list at its top", str(raised.exception))

    def test_plan_holds_the_configuration_whole_with_no_id(self) -> None:
        change = self.run_(scripts.async_plan_save(self.hass, "morning", NEW_SCRIPT))
        self.assertEqual(change.key, "morning")
        self.assertEqual(change.new, NEW_SCRIPT)
        self.assertEqual(change.now["description"], "old text")
        self.assertEqual(support.validated, [("morning", NEW_SCRIPT)])

    def test_new_script_needs_its_object_id(self) -> None:
        message = self.refused(
            scripts, scripts.async_plan_save(self.hass, None, NEW_SCRIPT)
        )
        self.assertIn("needs its object ID", message)

    def test_object_id_that_is_no_slug_is_refused(self) -> None:
        message = self.refused(
            scripts, scripts.async_plan_save(self.hass, "Bad Key", NEW_SCRIPT)
        )
        self.assertIn("Home Assistant refuses the configuration", message)
        self.assertIn("invalid slug", message)
        self.assertEqual(support.validated, [])

    def test_save_replaces_the_script_whole_in_its_place(self) -> None:
        change = self.run_(scripts.async_plan_save(self.hass, "morning", NEW_SCRIPT))
        applied = self.run_(
            scripts.async_save(
                self.hass,
                "script.morning_renamed",
                NEW_SCRIPT,
                change.code,
                tool="config_tools__save_script",
                context=self.context,
            )
        )
        in_file = self.in_file()
        self.assertEqual(list(in_file), ["first", "morning", "last"])
        self.assertEqual(in_file["morning"], NEW_SCRIPT)
        self.assertNotIn("description", in_file["morning"])
        self.assertEqual(in_file["first"], {"alias": "First", "sequence": []})
        self.assertEqual(applied.after, NEW_SCRIPT)
        self.assertEqual(applied.entity_id, "script.morning_renamed")
        self.assertEqual(applied.state, "off")

    def test_save_makes_home_assistant_load_the_scripts_again(self) -> None:
        change = self.run_(scripts.async_plan_save(self.hass, "morning", NEW_SCRIPT))
        self.run_(
            scripts.async_save(
                self.hass,
                "morning",
                NEW_SCRIPT,
                change.code,
                tool="t",
                context=self.context,
            )
        )
        self.assertEqual(
            self.hass.action_calls, [("script", "reload", {}, True, self.context)]
        )

    def test_new_script_is_the_last_one_and_gets_an_entity(self) -> None:
        change = self.run_(scripts.async_plan_save(self.hass, "evening", NEW_SCRIPT))
        self.assertIsNone(change.now)
        applied = self.run_(
            scripts.async_save(
                self.hass, "evening", NEW_SCRIPT, change.code, tool="t", context=None
            )
        )
        self.assertEqual(list(self.in_file()), ["first", "morning", "last", "evening"])
        self.assertEqual(applied.entity_id, "script.evening")
        (record,) = self.records()
        self.assertEqual((record["kind"], record["id"]), ("script", "evening"))
        self.assertIsNone(record["before"])

    def test_wrong_code_changes_nothing(self) -> None:
        self.refused(
            scripts,
            scripts.async_save(
                self.hass, "morning", NEW_SCRIPT, "0" * 16, tool="t", context=None
            ),
        )
        self.assertEqual(self.script_file.read_text(encoding="utf-8"), SCRIPTS)
        self.assertEqual(self.records(), [])

    def test_delete_takes_the_script_and_its_entity_away(self) -> None:
        change = self.run_(scripts.async_plan_delete(self.hass, "morning"))
        applied = self.run_(
            scripts.async_delete(
                self.hass, "morning", change.code, tool="t", context=self.context
            )
        )
        self.assertEqual(list(self.in_file()), ["first", "last"])
        self.assertIsNone(applied.after)
        self.assertIsNone(self.hass.entity_registry.async_get("script.morning_renamed"))
        self.assertEqual(self.hass.action_calls, [])
        self.assertEqual(self.records()[0]["before"]["alias"], "Morning routine")

    def test_delete_of_an_unknown_script_is_refused(self) -> None:
        message = self.refused(scripts, scripts.async_plan_delete(self.hass, "nope"))
        self.assertIn("holds no script 'nope'", message)


class SceneTest(KindTest):
    """A scene in the scene file."""

    def in_file(self) -> list:
        return yaml.safe_load(self.scene_file.read_text(encoding="utf-8"))

    def test_found_by_its_id_and_by_its_entity_id(self) -> None:
        by_key = self.run_(scenes.async_plan_delete(self.hass, "movie"))
        by_entity = self.run_(scenes.async_plan_delete(self.hass, "scene.movie_night"))
        self.assertEqual(by_key, by_entity)
        self.assertEqual(by_key.entity_id, "scene.movie_night")
        self.assertEqual(by_key.now["name"], "Movie night")

    def test_entity_of_another_platform_is_no_scene_in_the_file(self) -> None:
        with self.assertRaises(scenes.WriteRefused) as raised:
            self.run_(scenes.async_plan_delete(self.hass, "scene.of_another_platform"))
        self.assertIn("holds no scene", str(raised.exception))

    def test_plan_puts_the_id_first_then_the_name_and_the_entities(self) -> None:
        change = self.run_(scenes.async_plan_save(self.hass, "movie", NEW_SCENE))
        self.assertEqual(list(change.new), ["id", "name", "entities", "icon"])
        self.assertEqual(change.new["id"], "movie")
        self.assertEqual(change.now["icon"], "mdi:movie")

    def test_home_assistant_validates_the_scene_with_no_key(self) -> None:
        self.run_(scenes.async_plan_save(self.hass, "movie", NEW_SCENE))
        self.assertEqual(support.validated, [(None, NEW_SCENE)])

    def test_scene_that_home_assistant_refuses_is_refused(self) -> None:
        message = self.refused(
            scenes,
            scenes.async_plan_save(
                self.hass, "movie", {**NEW_SCENE, support.REFUSED_KEY: "invalid"}
            ),
        )
        self.assertIn("Home Assistant refuses the configuration", message)

    def test_plan_with_no_scene_is_a_new_one_with_a_new_id(self) -> None:
        change = self.run_(scenes.async_plan_save(self.hass, None, NEW_SCENE))
        self.assertIsNone(change.now)
        self.assertRegex(change.key, r"^[0-9a-f]{32}$")

    def test_save_replaces_the_scene_in_its_place_and_reloads_the_scenes(self) -> None:
        change = self.run_(scenes.async_plan_save(self.hass, "movie", NEW_SCENE))
        applied = self.run_(
            scenes.async_save(
                self.hass,
                "scene.movie_night",
                NEW_SCENE,
                change.code,
                tool="config_tools__save_scene",
                context=self.context,
            )
        )
        in_file = self.in_file()
        self.assertEqual([item["id"] for item in in_file], ["1700000000001", "movie"])
        self.assertEqual(in_file[1], change.new)
        self.assertEqual(applied.entity_id, "scene.movie_night")
        self.assertEqual(
            self.hass.action_calls, [("scene", "reload", {}, True, self.context)]
        )
        (record,) = self.records()
        self.assertEqual((record["kind"], record["id"]), ("scene", "movie"))

    def test_new_scene_gets_an_entity_of_the_platform_homeassistant(self) -> None:
        change = self.run_(scenes.async_plan_save(self.hass, None, NEW_SCENE))
        applied = self.run_(
            scenes.async_save(
                self.hass, change.key, NEW_SCENE, change.code, tool="t", context=None
            )
        )
        self.assertEqual(applied.entity_id, f"scene.{change.key}")
        entry = self.hass.entity_registry.async_get(applied.entity_id)
        self.assertEqual(entry.platform, "homeassistant")

    def test_delete_takes_the_scene_and_its_entity_away(self) -> None:
        change = self.run_(scenes.async_plan_delete(self.hass, "scene.movie_night"))
        self.run_(
            scenes.async_delete(
                self.hass, "movie", change.code, tool="t", context=self.context
            )
        )
        self.assertEqual([item["id"] for item in self.in_file()], ["1700000000001"])
        self.assertIsNone(self.hass.entity_registry.async_get("scene.movie_night"))
        self.assertIsNotNone(
            self.hass.entity_registry.async_get("scene.of_another_platform")
        )

    def test_script_file_stays_when_a_scene_changes(self) -> None:
        change = self.run_(scenes.async_plan_save(self.hass, "movie", NEW_SCENE))
        self.run_(
            scenes.async_save(
                self.hass, "movie", NEW_SCENE, change.code, tool="t", context=None
            )
        )
        self.assertEqual(self.script_file.read_text(encoding="utf-8"), SCRIPTS)


class KindsTest(unittest.TestCase):
    """What the three kinds are."""

    def test_each_kind_has_its_file_its_shape_and_its_platform(self) -> None:
        self.assertEqual(
            [
                (kind.domain, kind.path, kind.keyed, kind.platform, kind.reload_one)
                for kind in (
                    definitions.AUTOMATION,
                    definitions.SCRIPT,
                    definitions.SCENE,
                )
            ],
            [
                ("automation", "automations.yaml", False, "automation", True),
                ("script", "scripts.yaml", True, "script", False),
                ("scene", "scenes.yaml", False, "homeassistant", False),
            ],
        )

    def test_each_kind_has_a_lock_of_its_own(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            hass = Hass(Path(folder))
            locks = {
                id(definitions._lock(hass, kind))
                for kind in (
                    definitions.AUTOMATION,
                    definitions.SCRIPT,
                    definitions.SCENE,
                )
            }
            self.assertEqual(len(locks), 3)
            self.assertIs(
                definitions._lock(hass, definitions.SCRIPT),
                definitions._lock(hass, definitions.SCRIPT),
            )


if __name__ == "__main__":
    unittest.main()
