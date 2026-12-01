"""The scope and the name of a category."""

from __future__ import annotations

import unittest

from support import load

category_names = load("category_names")


class ScopeTest(unittest.TestCase):
    """The scope of an entity."""

    def test_automation_script_and_scene_have_the_scope_of_their_domain(self) -> None:
        for domain in ("automation", "script", "scene"):
            self.assertEqual(category_names.scope_of(f"{domain}.a", None), domain)
            self.assertEqual(category_names.scope_of(f"{domain}.a", domain), domain)

    def test_each_other_entity_has_the_scope_of_the_helpers(self) -> None:
        for entity_id in ("sensor.a", "input_boolean.b", "timer.c"):
            self.assertEqual(category_names.scope_of(entity_id, None), "helpers")
            self.assertEqual(category_names.scope_of(entity_id, ""), "helpers")

    def test_automation_script_and_scene_refuse_the_scope_of_the_helpers(self) -> None:
        # Finding C7: the UI's helpers page lists none of them, so such a category never
        # shows (frontend src/panels/config/helpers/ha-config-helpers.ts).
        for domain in ("automation", "script", "scene"):
            with self.subTest(domain=domain):
                with self.assertRaises(category_names.NoScope) as caught:
                    category_names.scope_of(f"{domain}.a", "helpers")
                self.assertIn(f"scope {domain}", str(caught.exception))

    def test_scope_that_the_ui_does_not_show_is_refused(self) -> None:
        with self.assertRaises(category_names.NoScope) as caught:
            category_names.scope_of("sensor.a", "sensors")
        self.assertIn("no category scope 'sensors'", str(caught.exception))
        self.assertIn("automation, script, scene, helpers", str(caught.exception))

    def test_scope_of_another_domain_is_refused(self) -> None:
        with self.assertRaises(category_names.NoScope) as caught:
            category_names.scope_of("script.a", "automation")
        self.assertIn("script.a is none", str(caught.exception))


class FindCategoryTest(unittest.TestCase):
    """The category that a name gives."""

    CATEGORIES = (
        {"category_id": "c1", "name": "Heating"},
        {"category_id": "c2", "name": "Water Gauge"},
    )

    def test_name_finds_its_category_in_any_letter_case(self) -> None:
        for name in ("Heating", "heating", " HEATING "):
            found = category_names.find_category(self.CATEGORIES, name)
            assert found is not None
            self.assertEqual(found["category_id"], "c1")

    def test_name_of_no_category_finds_nothing(self) -> None:
        for name in ("Heat", "Water  Gauge", ""):
            self.assertIsNone(category_names.find_category(self.CATEGORIES, name))


class StoredNameTest(unittest.TestCase):
    """A stored name with spaces at its ends matches the name without them (L17)."""

    def test_stored_name_with_a_trailing_space_is_found(self) -> None:
        stored = [{"category_id": "a", "name": "Lights "}]
        self.assertEqual(category_names.find_category(stored, "lights"), stored[0])


if __name__ == "__main__":
    unittest.main()
