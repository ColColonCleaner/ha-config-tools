"""Saving and deleting one automation in the UI's file."""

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
automations = for_kind(definitions, definitions.AUTOMATION)
items = load("items")

FILE = """\
- id: first
  alias: First
  triggers: []
  actions: []
- id: evening
  alias: Evening lights
  description: old text
  triggers: []
  actions: []
- id: last
  alias: Last
  triggers: []
  actions: []
"""
NEW = {
    "mode": "single",
    "actions": [],
    "alias": "Evening lights",
    "description": "new text",
    "triggers": [],
}
TOOL = "config_tools__save_automation"


class ChangeTest(unittest.TestCase):
    """Each test has its own configuration folder with three automations."""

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
        self.context = Context(user_id="user-1")
        support.validated.clear()

    def run_(self, coroutine):
        return asyncio.run(coroutine)

    def in_file(self) -> list:
        return yaml.safe_load(self.file.read_text(encoding="utf-8"))

    def records(self) -> list[dict]:
        folder = self.folder / "config_tools" / "records"
        if not folder.is_dir():
            return []
        return [
            json.loads(path.read_text(encoding="utf-8"))
            for path in sorted(folder.iterdir())
        ]

    def refused(self, coroutine) -> str:
        with self.assertRaises(automations.WriteRefused) as raised:
            self.run_(coroutine)
        return str(raised.exception)


class PlanSaveTest(ChangeTest):
    """A dry run of a save changes nothing."""

    def test_plan_for_an_existing_automation_holds_it_now_and_as_it_will_be(
        self,
    ) -> None:
        change = self.run_(automations.async_plan_save(self.hass, "evening", NEW))
        self.assertEqual(change.key, "evening")
        self.assertEqual(change.entity_id, "automation.evening_lights")
        self.assertEqual(change.now["description"], "old text")
        self.assertEqual(
            list(change.new),
            ["id", "alias", "description", "triggers", "actions", "mode"],
        )
        self.assertEqual(change.code, items.write_code(change.now, change.new))

    def test_plan_changes_no_file_and_writes_no_record(self) -> None:
        self.run_(automations.async_plan_save(self.hass, "evening", NEW))
        self.assertEqual(self.file.read_text(encoding="utf-8"), FILE)
        self.assertEqual(self.records(), [])
        self.assertEqual(self.hass.action_calls, [])

    def test_plan_by_the_entity_id_is_the_plan_by_the_id(self) -> None:
        by_id = self.run_(automations.async_plan_save(self.hass, "evening", NEW))
        by_entity = self.run_(
            automations.async_plan_save(self.hass, "automation.evening_lights", NEW)
        )
        self.assertEqual(by_entity, by_id)

    def test_plan_with_no_automation_is_a_new_one_with_a_new_id(self) -> None:
        first = self.run_(automations.async_plan_save(self.hass, None, NEW))
        second = self.run_(automations.async_plan_save(self.hass, None, NEW))
        self.assertIsNone(first.now)
        self.assertIsNone(first.entity_id)
        self.assertRegex(first.key, r"^[0-9a-f]{32}$")
        self.assertEqual(first.new["id"], first.key)
        self.assertNotEqual(first.key, second.key)
        self.assertNotEqual(first.code, second.code)

    def test_home_assistant_validates_the_configuration_with_the_id(self) -> None:
        self.run_(automations.async_plan_save(self.hass, "evening", NEW))
        self.assertEqual(support.validated, [("evening", NEW)])

    def test_configuration_that_home_assistant_refuses_is_refused(self) -> None:
        for kind, text in (
            ("invalid", "extra keys not allowed"),
            ("error", "the stand-in refuses this configuration"),
        ):
            with self.subTest(kind=kind):
                message = self.refused(
                    automations.async_plan_save(
                        self.hass, "evening", {**NEW, support.REFUSED_KEY: kind}
                    )
                )
                self.assertIn("Home Assistant refuses the configuration", message)
                self.assertIn(text, message)

    def test_refusal_names_each_fault_that_home_assistant_finds(self) -> None:
        # Finding B11: core's ValidationErrors holds each fault, and its text gives only
        # the first one, so a config with two faults needed two dry runs.
        message = self.refused(
            automations.async_plan_save(
                self.hass, "evening", {**NEW, support.REFUSED_KEY: "errors"}
            )
        )
        self.assertIn("first fault", message)
        self.assertIn("second fault", message)

    def test_id_in_the_config_that_names_another_item_is_refused(self) -> None:
        # Finding D1: automation__get_config returns the item's id inside config. A save
        # of that config with no item argument made a second automation.
        for name in (None, "first"):
            with self.subTest(name=name):
                message = self.refused(
                    automations.async_plan_save(
                        self.hass, name, {**NEW, "id": "evening"}
                    )
                )
                self.assertIn("'evening'", message)
        self.assertEqual(self.in_file()[1]["description"], "old text")

    def test_id_in_the_config_that_names_the_saved_item_is_accepted(self) -> None:
        change = self.run_(
            automations.async_plan_save(self.hass, "evening", {**NEW, "id": "evening"})
        )
        self.assertEqual(change.key, "evening")
        self.assertEqual(change.new["id"], "evening")

    def test_empty_name_is_refused(self) -> None:
        # Finding B5: an empty text became the ID '', which the UI cannot address.
        for name in ("", "  "):
            with self.subTest(name=name):
                message = self.refused(
                    automations.async_plan_save(self.hass, name, NEW)
                )
                self.assertIn("empty", message)

    def test_item_that_another_source_defines_is_refused(self) -> None:
        # Finding B1: a save by the ID or the entity ID of a package's automation wrote
        # a second item with that ID into the UI's file.
        self.hass.entity_registry.entries.append(
            support.RegistryEntry("automation.from_package", "pkg", "automation")
        )
        self.hass.state_values["automation.from_package"] = "on"
        for name in ("pkg", "automation.from_package"):
            with self.subTest(name=name):
                message = self.refused(
                    automations.async_plan_save(self.hass, name, NEW)
                )
                self.assertIn("outside the UI's file", message)

    def test_restored_entity_of_a_deleted_item_takes_a_new_item(self) -> None:
        # A registry entry whose item is gone keeps a restored state only, so a save
        # with its ID makes the item again.
        self.hass.entity_registry.entries.append(
            support.RegistryEntry("automation.gone", "gone", "automation")
        )
        self.hass.state_values["automation.gone"] = "unavailable"
        self.hass.restored.add("automation.gone")
        change = self.run_(automations.async_plan_save(self.hass, "gone", NEW))
        self.assertIsNone(change.now)

    def test_entity_id_that_the_registry_does_not_hold_is_refused(self) -> None:
        message = self.refused(
            automations.async_plan_save(self.hass, "automation.no_such_entity", NEW)
        )
        self.assertIn("automation.no_such_entity", message)
        self.assertEqual(support.validated, [])


class SaveTest(ChangeTest):
    """A save with the change code of its dry run."""

    def save(self, automation: str, config: dict, code: str):
        return self.run_(
            automations.async_save(
                self.hass, automation, config, code, tool=TOOL, context=self.context
            )
        )

    def test_cancelled_call_still_ends_the_reload_after_the_write(self) -> None:
        # Finding B7: the MCP request's 60s limit or a client that leaves cancelled the
        # call during the reload, and the file held a change that no reload loaded.
        change = self.run_(automations.async_plan_save(self.hass, "evening", NEW))
        self.hass.entity_registry.entries.clear()

        async def scenario():
            self.hass.reload_gate = asyncio.Event()
            call = asyncio.ensure_future(
                automations.async_save(
                    self.hass,
                    "evening",
                    NEW,
                    change.code,
                    tool=TOOL,
                    context=self.context,
                )
            )
            while not self.hass.action_calls:
                await asyncio.sleep(0)
            call.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await call
            self.hass.reload_gate.set()
            return await self.hass.tasks[-1]

        applied = self.run_(scenario())
        self.assertEqual(self.in_file()[1], change.new)
        self.assertEqual(applied.entity_id, "automation.evening")
        self.assertEqual(self.hass.task_names, ["config_tools save automation evening"])

    def test_save_replaces_the_item_in_its_place_and_keeps_the_others(self) -> None:
        change = self.run_(automations.async_plan_save(self.hass, "evening", NEW))
        applied = self.save("evening", NEW, change.code)
        in_file = self.in_file()
        self.assertEqual([item["id"] for item in in_file], ["first", "evening", "last"])
        self.assertEqual(in_file[1], change.new)
        self.assertEqual(
            list(in_file[1]),
            ["id", "alias", "description", "triggers", "actions", "mode"],
        )
        self.assertEqual(
            in_file[0], {"id": "first", "alias": "First", "triggers": [], "actions": []}
        )
        self.assertEqual(applied.after, change.new)
        self.assertEqual(applied.entity_id, "automation.evening_lights")
        self.assertEqual(applied.state, "on")

    def test_save_keeps_a_record_of_the_item_before_and_after(self) -> None:
        change = self.run_(automations.async_plan_save(self.hass, "evening", NEW))
        applied = self.save("evening", NEW, change.code)
        (record,) = self.records()
        self.assertEqual(record["before"]["description"], "old text")
        self.assertEqual(record["after"]["description"], "new text")
        self.assertEqual(
            (record["tool"], record["user_id"], record["kind"], record["id"]),
            (TOOL, "user-1", "automation", "evening"),
        )
        self.assertTrue(Path(applied.record_path).is_file())
        self.assertEqual(Path(applied.record_path).parent.name, "records")

    def test_record_is_on_the_disk_before_the_file_changes(self) -> None:
        change = self.run_(automations.async_plan_save(self.hass, "evening", NEW))
        self.save("evening", NEW, change.code)
        order = self.hass.ran_in_executor
        self.assertLess(order.index("write_record"), order.index("_write_if_unchanged"))

    def test_save_makes_home_assistant_load_the_one_automation_again(self) -> None:
        change = self.run_(automations.async_plan_save(self.hass, "evening", NEW))
        self.save("evening", NEW, change.code)
        self.assertEqual(
            self.hass.action_calls,
            [("automation", "reload", {"id": "evening"}, True, self.context)],
        )

    def test_new_automation_is_the_last_item_and_gets_an_entity(self) -> None:
        change = self.run_(automations.async_plan_save(self.hass, None, NEW))
        applied = self.save(change.key, NEW, change.code)
        in_file = self.in_file()
        self.assertEqual(
            [item["id"] for item in in_file], ["first", "evening", "last", change.key]
        )
        self.assertEqual(applied.entity_id, f"automation.{change.key}")
        self.assertEqual(applied.state, "on")
        self.assertIsNone(self.records()[0]["before"])

    def test_wrong_code_changes_nothing(self) -> None:
        message = self.refused(
            automations.async_save(
                self.hass, "evening", NEW, "0" * 16, tool=TOOL, context=self.context
            )
        )
        self.assertIn("Make a new dry run", message)
        self.assertEqual(self.file.read_text(encoding="utf-8"), FILE)
        self.assertEqual(self.records(), [])
        self.assertEqual(self.hass.action_calls, [])

    def test_code_of_a_dry_run_is_refused_after_the_automation_changed(self) -> None:
        change = self.run_(automations.async_plan_save(self.hass, "evening", NEW))
        changed = FILE.replace("old text", "a text that the UI saved meanwhile")
        self.file.write_text(changed, encoding="utf-8", newline="\n")
        self.refused(
            automations.async_save(
                self.hass, "evening", NEW, change.code, tool=TOOL, context=self.context
            )
        )
        self.assertEqual(self.file.read_text(encoding="utf-8"), changed)
        self.assertEqual(self.records(), [])

    def test_code_of_a_dry_run_is_refused_for_another_content(self) -> None:
        change = self.run_(automations.async_plan_save(self.hass, "evening", NEW))
        other = {**NEW, "description": "not the dry run's text"}
        self.refused(
            automations.async_save(
                self.hass,
                "evening",
                other,
                change.code,
                tool=TOOL,
                context=self.context,
            )
        )
        self.assertEqual(self.file.read_text(encoding="utf-8"), FILE)

    def test_code_is_refused_for_a_second_save(self) -> None:
        change = self.run_(automations.async_plan_save(self.hass, "evening", NEW))
        self.save("evening", NEW, change.code)
        self.refused(
            automations.async_save(
                self.hass, "evening", NEW, change.code, tool=TOOL, context=self.context
            )
        )
        self.assertEqual(len(self.records()), 1)

    def test_refused_configuration_changes_nothing_also_with_a_code(self) -> None:
        self.refused(
            automations.async_save(
                self.hass,
                "evening",
                {**NEW, support.REFUSED_KEY: "invalid"},
                "0" * 16,
                tool=TOOL,
                context=self.context,
            )
        )
        self.assertEqual(self.file.read_text(encoding="utf-8"), FILE)

    def test_save_with_no_context_keeps_no_user_in_the_record(self) -> None:
        change = self.run_(automations.async_plan_save(self.hass, "evening", NEW))
        self.run_(
            automations.async_save(
                self.hass, "evening", NEW, change.code, tool=TOOL, context=None
            )
        )
        self.assertIsNone(self.records()[0]["user_id"])

    def test_each_save_uses_the_one_lock_of_the_integration(self) -> None:
        # Finding B10: the lock must be held while the record and the file are
        # written, not only exist after the call.
        change = self.run_(automations.async_plan_save(self.hass, "evening", NEW))
        held: list[bool] = []
        for name in ("write_record", "_write_if_unchanged"):
            self.hass.after_executor[name] = lambda: held.append(
                self.hass.data["config_tools"]["automation_lock"].locked()
            )
        self.save("evening", NEW, change.code)
        lock = self.hass.data["config_tools"]["automation_lock"]
        self.assertIsInstance(lock, asyncio.Lock)
        self.assertEqual(held, [True, True])
        self.assertFalse(lock.locked())


class DeleteTest(ChangeTest):
    """A delete with the change code of its dry run."""

    def test_plan_holds_the_item_and_no_new_content(self) -> None:
        change = self.run_(automations.async_plan_delete(self.hass, "evening"))
        self.assertEqual(change.now["alias"], "Evening lights")
        self.assertIsNone(change.new)
        self.assertEqual(change.code, items.write_code(change.now, None))
        self.assertEqual(self.file.read_text(encoding="utf-8"), FILE)

    def test_plan_for_an_unknown_automation_is_refused(self) -> None:
        for asked in ("no-such-id", "automation.no_such_entity"):
            with self.subTest(asked=asked):
                message = self.refused(automations.async_plan_delete(self.hass, asked))
                self.assertIn(asked, message)

    def test_delete_takes_the_item_out_and_keeps_the_others(self) -> None:
        change = self.run_(automations.async_plan_delete(self.hass, "evening"))
        applied = self.run_(
            automations.async_delete(
                self.hass,
                "automation.evening_lights",
                change.code,
                tool="config_tools__delete_automation",
                context=self.context,
            )
        )
        self.assertEqual([item["id"] for item in self.in_file()], ["first", "last"])
        self.assertIsNone(applied.after)
        self.assertIsNone(applied.entity_id)
        self.assertIsNone(applied.state)

    def test_delete_takes_the_entity_out_of_the_registry_and_reloads_nothing(
        self,
    ) -> None:
        change = self.run_(automations.async_plan_delete(self.hass, "evening"))
        self.run_(
            automations.async_delete(
                self.hass, "evening", change.code, tool="t", context=self.context
            )
        )
        self.assertEqual(self.hass.entity_registry.entries, [])
        self.assertEqual(self.hass.action_calls, [])

    def test_delete_keeps_a_record_with_the_item_and_no_content_after(self) -> None:
        change = self.run_(automations.async_plan_delete(self.hass, "evening"))
        self.run_(
            automations.async_delete(
                self.hass, "evening", change.code, tool="t", context=self.context
            )
        )
        (record,) = self.records()
        self.assertEqual(record["before"]["alias"], "Evening lights")
        self.assertIsNone(record["after"])

    def test_wrong_code_deletes_nothing(self) -> None:
        self.refused(
            automations.async_delete(
                self.hass, "evening", "0" * 16, tool="t", context=self.context
            )
        )
        self.assertEqual(self.file.read_text(encoding="utf-8"), FILE)
        self.assertEqual(self.records(), [])
        self.assertEqual(len(self.hass.entity_registry.entries), 1)

    def test_code_of_a_save_does_not_delete(self) -> None:
        change = self.run_(automations.async_plan_save(self.hass, "evening", NEW))
        self.refused(
            automations.async_delete(
                self.hass, "evening", change.code, tool="t", context=self.context
            )
        )
        self.assertEqual(self.file.read_text(encoding="utf-8"), FILE)


if __name__ == "__main__":
    unittest.main()
