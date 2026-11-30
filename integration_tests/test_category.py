"""The tool that sets the category of an item, on a test instance of Home Assistant.

Each test makes a template sensor helper, and reads the entity registry and the
category registry over the WebSocket API of Home Assistant, as the pages of the UI do.
A test deletes the helper and each category that it made.
"""

from __future__ import annotations

from typing import Any, ClassVar
import unittest

from client import Instance, ToolReply, from_environment

TOOL = "config_tools__set_category"
TITLE = "Config Tools Test Category Item"
ENTITY = "sensor.config_tools_test_category_item"
SCOPE = "helpers"
# Each category of these tests has a name that starts with this text.
NAME = "Config Tools Test"
FIRST = f"{NAME} First"
SECOND = f"{NAME} Second"
NO_ENTRY = "sensor.config_tools_test_no_registry_entry"


class CategoryTest(unittest.TestCase):
    """Each test runs against the instance that the environment names."""

    instance: ClassVar[Instance]

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()

    def clean(self) -> None:
        for entry in self.instance.entries("template"):
            if entry["title"] == TITLE:
                self.instance.delete_entry(entry["entry_id"])
        for category in self.instance.categories(SCOPE):
            if category["name"].startswith(NAME):
                self.instance.delete_category(SCOPE, category["category_id"])
        self.instance.delete_state(NO_ENTRY)

    def setUp(self) -> None:
        self.clean()
        self.addCleanup(self.clean)
        self.instance.make_template_sensor(TITLE, "{{ 4 }}")
        self.instance.wait_for_state(ENTITY)

    def call(self, category: str, **more: Any) -> ToolReply:
        arguments = {"entity_id": ENTITY, "category": category}
        return self.instance.call_tool(TOOL, {**arguments, **more})

    def apply(self, category: str) -> ToolReply:
        code = self.call(category).data["change_code"]
        return self.call(category, change_code=code)

    def names(self) -> dict[str, str]:
        """Return the test categories of the scope: the name of each, by its ID."""
        return {
            category["category_id"]: category["name"]
            for category in self.instance.categories(SCOPE)
            if category["name"].startswith(NAME)
        }

    def held(self) -> str | None:
        """Return the ID of the category that the test entity holds in the scope."""
        held: str | None = self.instance.registry_entry(ENTITY)["categories"].get(SCOPE)
        return held

    def test_tool_is_in_the_set_with_its_two_necessary_arguments(self) -> None:
        tool = self.instance.tools()[TOOL]
        self.assertIs(tool["annotations"]["readOnlyHint"], False)
        self.assertEqual(
            sorted(tool["inputSchema"]["required"]), ["category", "entity_id"]
        )

    def test_dry_run_of_a_new_name_makes_nothing(self) -> None:
        reply = self.call(FIRST)
        self.assertFalse(reply.error, reply.data)
        self.assertEqual(
            (
                reply.data["scope"],
                reply.data["category_now"],
                reply.data["category_after"],
                reply.data["changes"],
                reply.data["makes_category"],
            ),
            (SCOPE, None, FIRST, True, True),
        )
        self.assertEqual(self.names(), {})
        self.assertIsNone(self.held())

    def test_change_makes_the_category_sets_it_and_takes_it_away_again(self) -> None:
        reply = self.apply(FIRST)
        self.assertFalse(reply.error, reply.data)
        self.assertEqual(
            (reply.data["done"], reply.data["category"], reply.data["made_category"]),
            (True, FIRST, True),
        )
        ((category_id, name),) = self.names().items()
        self.assertEqual(name, FIRST)
        self.assertEqual(self.held(), category_id)

        same = self.call(FIRST.upper())
        self.assertEqual(
            (
                same.data["category_after"],
                same.data["changes"],
                same.data["makes_category"],
            ),
            (FIRST, False, False),
        )

        reply = self.apply("")
        self.assertEqual(
            (reply.data["done"], reply.data["category_before"], reply.data["category"]),
            (True, FIRST, None),
        )
        self.assertIsNone(self.held())
        self.assertEqual(self.names(), {category_id: FIRST})

    def test_change_sets_a_category_that_exists(self) -> None:
        category_id = self.instance.make_category(SCOPE, SECOND)
        reply = self.apply(SECOND)
        self.assertEqual(
            (reply.data["done"], reply.data["made_category"]), (True, False)
        )
        self.assertEqual(self.held(), category_id)
        self.assertEqual(self.names(), {category_id: SECOND})

    def test_category_that_changed_after_the_dry_run_stops_the_change(self) -> None:
        code = self.call(FIRST).data["change_code"]
        category_id = self.instance.make_category(SCOPE, SECOND)
        self.instance.update_registry(ENTITY, categories={SCOPE: category_id})
        reply = self.call(FIRST, change_code=code)
        self.assertTrue(reply.error)
        self.assertIn("not the code of this change", reply.data["error"])
        self.assertEqual(self.held(), category_id)
        self.assertEqual(self.names(), {category_id: SECOND})

    def test_entity_with_no_registry_entry_is_refused(self) -> None:
        self.instance.set_state(NO_ENTRY, "1")
        reply = self.instance.call_tool(
            TOOL, {"entity_id": NO_ENTRY, "category": FIRST}
        )
        self.assertTrue(reply.error)
        self.assertIn("no entry in the entity registry", reply.data["error"])

    def test_scope_of_another_domain_is_refused(self) -> None:
        reply = self.call(FIRST, scope="automation")
        self.assertTrue(reply.error)
        self.assertIn("is none", reply.data["error"])


if __name__ == "__main__":
    unittest.main()
