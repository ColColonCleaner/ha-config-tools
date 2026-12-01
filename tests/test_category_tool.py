"""The tool that sets the category of an item, against the stand-in for Home Assistant."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any
import unittest

from support import Context, Hass, RegistryEntry, ToolInput, load

const = load("const")
setting_tools = load("setting_tools")
records = load("records")

MORNING = "automation.morning"
EVENING = "automation.evening"
HELPER = "input_boolean.quiet_mode"


class CategoryCase(unittest.TestCase):
    """A test case with two automations, one helper and one category."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.hass = hass = Hass(self.folder)
        self.lights = hass.category_registry.async_create(
            name="Lights", scope="automation"
        )
        hass.entity_registry.entries = [
            RegistryEntry(
                MORNING,
                "m1",
                "automation",
                categories={"automation": self.lights.category_id, "other": "kept"},
            ),
            RegistryEntry(EVENING, "e1", "automation"),
            RegistryEntry(HELPER, "h1", "input_boolean"),
        ]
        hass.state_values["sensor.with_no_registry_entry"] = "1"

    def call(self, **arguments: Any) -> Any:
        tool = setting_tools.SetCategoryTool()
        context = SimpleNamespace(context=Context(user_id="user-1"))
        return asyncio.run(
            tool.async_call(self.hass, ToolInput(tool.name, arguments), context)
        )

    def held(self, entity_id: str) -> dict[str, str]:
        entry = self.hass.entity_registry.async_get(entity_id)
        assert entry is not None
        return dict(entry.categories)

    def names(self, scope: str) -> list[str]:
        registry = self.hass.category_registry
        return [
            category.name for category in registry.async_list_categories(scope=scope)
        ]

    def record_files(self) -> list[Path]:
        folder = self.folder.joinpath(*records.RECORD_FOLDER)
        return sorted(folder.glob("*.json")) if folder.is_dir() else []

    def apply(self, **arguments: Any) -> Any:
        code = self.call(**arguments).data["change_code"]
        return self.call(**arguments, change_code=code)


class DryRunTest(CategoryCase):
    """A call with no change code."""

    def test_dry_run_shows_the_category_now_and_after_and_changes_nothing(self) -> None:
        result = self.call(entity_id=EVENING, category="lights")
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            {key: result.data[key] for key in list(result.data)[:7]},
            {
                "dry_run": True,
                "entity_id": EVENING,
                "scope": "automation",
                "category_now": None,
                "category_after": "Lights",
                "changes": True,
                "makes_category": False,
            },
        )
        self.assertRegex(result.data["change_code"], r"^[0-9a-f]{16}$")
        self.assertTrue(result.data["next"].startswith(const.SHOW_TEXT))
        self.assertEqual(self.held(EVENING), {})
        self.assertEqual(self.record_files(), [])

    def test_new_name_says_that_the_call_makes_a_category(self) -> None:
        result = self.call(entity_id=HELPER, category=" Guests ")
        self.assertEqual(
            (
                result.data["scope"],
                result.data["category_after"],
                result.data["makes_category"],
            ),
            ("helpers", "Guests", True),
        )
        self.assertEqual(self.names("helpers"), [])

    def test_same_category_is_no_change(self) -> None:
        result = self.call(entity_id=MORNING, category="Lights")
        self.assertEqual(
            (result.data["category_now"], result.data["changes"]), ("Lights", False)
        )

    def test_entity_with_no_registry_entry_is_refused(self) -> None:
        result = self.call(entity_id="sensor.with_no_registry_entry", category="A")
        self.assertTrue(result.error)
        self.assertIn("no entry in the entity registry", result.data["error"])

    def test_scope_of_another_domain_is_refused(self) -> None:
        result = self.call(entity_id=HELPER, category="A", scope="automation")
        self.assertTrue(result.error)
        self.assertIn("is none", result.data["error"])

    def test_entity_that_the_helpers_page_does_not_list_is_refused(self) -> None:
        # Finding C7: a device entity took a category in the scope helpers, which the
        # UI never shows. The helpers page lists the nine helper domains and the
        # entities of a helper integration (frontend ha-config-helpers.ts).
        self.hass.entity_registry.entries.append(
            RegistryEntry("light.kitchen", "k1", "hue")
        )
        self.hass.integration_types["hue"] = "hub"
        for entity_id in ("light.kitchen", "sensor.with_no_integration"):
            if entity_id != "light.kitchen":
                self.hass.entity_registry.entries.append(
                    RegistryEntry(entity_id, "n1", "gone_integration")
                )
            with self.subTest(entity_id=entity_id):
                result = self.call(entity_id=entity_id, category="Lights")
                self.assertTrue(result.error)
                self.assertIn("helpers page", result.data["error"])

    def test_entity_of_a_helper_integration_takes_the_scope_of_the_helpers(
        self,
    ) -> None:
        self.hass.entity_registry.entries.append(
            RegistryEntry("sensor.zero_reading", "z1", "template")
        )
        self.hass.integration_types["template"] = "helper"
        result = self.call(entity_id="sensor.zero_reading", category="Sums")
        self.assertFalse(result.error, result.data)
        self.assertEqual(result.data["scope"], "helpers")

    def test_category_of_a_deleted_id_shows_as_deleted(self) -> None:
        self.hass.category_registry.categories["automation"].clear()
        result = self.call(entity_id=MORNING, category="")
        self.assertIn("a deleted category", result.data["category_now"])


class ApplyTest(CategoryCase):
    """A call with a change code."""

    def test_change_sets_a_category_that_exists_after_the_record(self) -> None:
        result = self.apply(entity_id=EVENING, category="Lights")
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            (
                result.data["done"],
                result.data["category_before"],
                result.data["category"],
                result.data["made_category"],
            ),
            (True, None, "Lights", False),
        )
        self.assertEqual(self.held(EVENING), {"automation": self.lights.category_id})
        self.assertEqual(self.names("automation"), ["Lights"])
        (path,) = self.record_files()
        kept = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(
            (kept["tool"], kept["user_id"], kept["kind"], kept["id"]),
            ("config_tools__set_category", "user-1", "category", EVENING),
        )
        self.assertEqual(kept["before"], {"scope": "automation", "category": None})
        self.assertEqual(kept["after"], {"scope": "automation", "category": "Lights"})

    def test_change_makes_a_category_of_a_new_name_in_the_scope(self) -> None:
        result = self.apply(entity_id=HELPER, category="Guests")
        self.assertIs(result.data["made_category"], True)
        self.assertEqual(self.names("helpers"), ["Guests"])
        self.assertEqual(self.names("automation"), ["Lights"])
        made = self.hass.category_registry.async_list_categories(scope="helpers")[0]
        self.assertEqual(self.held(HELPER), {"helpers": made.category_id})

    def test_empty_name_takes_the_entity_out_and_keeps_each_other_scope(self) -> None:
        result = self.apply(entity_id=MORNING, category="")
        self.assertEqual(
            (
                result.data["done"],
                result.data["category_before"],
                result.data["category"],
            ),
            (True, "Lights", None),
        )
        self.assertEqual(self.held(MORNING), {"other": "kept"})
        self.assertEqual(self.names("automation"), ["Lights"])

    def test_code_of_another_name_changes_nothing(self) -> None:
        code = self.call(entity_id=EVENING, category="Lights").data["change_code"]
        result = self.call(entity_id=EVENING, category="Other", change_code=code)
        self.assertTrue(result.error)
        self.assertIn("not the code of this change", result.data["error"])
        self.assertEqual(self.held(EVENING), {})
        self.assertEqual(self.names("automation"), ["Lights"])
        self.assertEqual(self.record_files(), [])

    def test_category_that_changed_after_the_dry_run_stops_the_change(self) -> None:
        code = self.call(entity_id=EVENING, category="Lights").data["change_code"]
        self.hass.entity_registry.async_update_entity(
            EVENING, categories={"automation": "another"}
        )
        result = self.call(entity_id=EVENING, category="Lights", change_code=code)
        self.assertTrue(result.error)
        self.assertEqual(self.held(EVENING), {"automation": "another"})

    def test_entity_removed_during_the_record_write_changes_nothing(self) -> None:
        # Finding C1: an assert raised AssertionError, after the call made a new
        # category.
        code = self.call(entity_id=HELPER, category="Quiet").data["change_code"]
        self.hass.after_executor["write_record"] = lambda: (
            self.hass.entity_registry.async_remove(HELPER)
        )
        result = self.call(entity_id=HELPER, category="Quiet", change_code=code)
        self.assertTrue(result.error)
        self.assertIn("changed while", result.data["error"])
        self.assertNotIn("Quiet", self.names("helpers"))
        self.assertEqual(self.record_files(), [])

    def test_category_set_in_the_ui_during_the_record_write_stays(self) -> None:
        code = self.call(entity_id=EVENING, category="Lights").data["change_code"]
        self.hass.after_executor["write_record"] = lambda: (
            self.hass.entity_registry.async_update_entity(
                EVENING, categories={"automation": "set-in-the-ui"}
            )
        )
        result = self.call(entity_id=EVENING, category="Lights", change_code=code)
        self.assertTrue(result.error)
        self.assertIn("changed while", result.data["error"])
        self.assertEqual(self.held(EVENING), {"automation": "set-in-the-ui"})
        self.assertEqual(self.record_files(), [])

    def test_entry_that_keeps_its_category_is_an_error(self) -> None:
        code = self.call(entity_id=EVENING, category="Lights").data["change_code"]
        self.hass.entity_registry.keeps.add(EVENING)
        result = self.call(entity_id=EVENING, category="Lights", change_code=code)
        self.assertTrue(result.error)
        self.assertIs(result.data["done"], False)
        self.assertIn("another category", result.data["error"])


class ToolTest(unittest.TestCase):
    """What the tool says of itself."""

    def test_tool_needs_the_entity_and_the_category(self) -> None:
        tool = setting_tools.setting_tools()[1]
        self.assertEqual(tool.name, "config_tools__set_category")
        self.assertIs(tool.annotations.read_only, False)
        keys = {marker.key: type(marker).__name__ for marker in tool.parameters.schema}
        self.assertEqual(
            keys,
            {
                "entity_id": "Required",
                "category": "Required",
                "scope": "Optional",
                "change_code": "Optional",
            },
        )


if __name__ == "__main__":
    unittest.main()
