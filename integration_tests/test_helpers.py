"""The three tools for the storage helpers, on a test instance of Home Assistant.

A test makes a helper of each of the nine kinds with the tool, and reads the helpers
over the WebSocket API of Home Assistant, as the helpers page of the UI does. A test
deletes each helper that it made.
"""

from __future__ import annotations

from typing import Any, ClassVar
import unittest

from client import Instance, ToolReply, from_environment

LIST = "config_tools__list_helpers"
SAVE = "config_tools__save_helper"
DELETE = "config_tools__delete_helper"
# The ID of each helper of these tests starts with this text.
PREFIX = "config_tools_test_"
ICON = "mdi:test-tube"
RECORDS = "/config_tools/records/"
# For each kind: the fields that its form needs beside the name.
NEEDED: dict[str, dict[str, Any]] = {
    "counter": {},
    "input_boolean": {},
    "input_button": {},
    "input_datetime": {"has_date": True, "has_time": False},
    "input_number": {"min": 0, "max": 10},
    "input_select": {"options": ["first", "second"]},
    "input_text": {},
    "schedule": {},
    "timer": {},
}


def name_of(kind: str) -> str:
    """Return the name of the test helper of a kind. Its ID follows from the name."""
    return f"Config Tools Test {kind}"


def id_of(kind: str) -> str:
    return f"{PREFIX}{kind}"


class HelperTest(unittest.TestCase):
    """Each test runs against the instance that the environment names."""

    instance: ClassVar[Instance]

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()

    def clean(self) -> None:
        for kind in NEEDED:
            for helper in self.instance.storage_helpers(kind):
                if helper["id"].startswith(PREFIX):
                    self.instance.change_storage_helper(kind, "delete", helper["id"])

    def setUp(self) -> None:
        self.clean()
        self.addCleanup(self.clean)

    def call(self, tool: str, **arguments: Any) -> ToolReply:
        return self.instance.call_tool(tool, arguments)

    def apply(self, tool: str, **arguments: Any) -> ToolReply:
        dry = self.call(tool, **arguments)
        self.assertFalse(dry.error, dry.data)
        return self.call(tool, **arguments, change_code=dry.data["change_code"])

    def held(self, kind: str) -> dict[str, Any] | None:
        """Return the test helper of a kind, as Home Assistant lists it, or None."""
        return next(
            (
                helper
                for helper in self.instance.storage_helpers(kind)
                if helper["id"] == id_of(kind)
            ),
            None,
        )

    def test_three_tools_are_in_the_set_and_one_only_reads(self) -> None:
        tools = self.instance.tools()
        self.assertIs(tools[LIST]["annotations"]["readOnlyHint"], True)
        for name in (SAVE, DELETE):
            self.assertIs(tools[name]["annotations"]["readOnlyHint"], False, name)
        self.assertEqual(
            sorted(tools[SAVE]["inputSchema"]["required"]), ["config", "kind"]
        )
        self.assertEqual(
            sorted(tools[DELETE]["inputSchema"]["required"]), ["helper_id", "kind"]
        )

    def test_helper_of_each_kind_from_its_creation_to_its_removal(self) -> None:
        for kind, needed in NEEDED.items():
            with self.subTest(kind=kind):
                config = {"name": name_of(kind), **needed}
                entity_id = f"{kind}.{id_of(kind)}"

                dry = self.call(SAVE, kind=kind, config=config)
                self.assertFalse(dry.error, dry.data)
                self.assertEqual(
                    (dry.data["new_helper"], dry.data["yaml_now"]), (True, None)
                )
                self.assertIn(name_of(kind), dry.data["yaml_after"])
                self.assertIsNone(self.held(kind))

                made = self.call(
                    SAVE, kind=kind, config=config, change_code=dry.data["change_code"]
                )
                self.assertFalse(made.error, made.data)
                self.assertEqual(
                    (made.data["done"], made.data["helper_id"], made.data["entity_id"]),
                    (True, id_of(kind), entity_id),
                )
                self.assertIn(RECORDS, made.data["record"].replace("\\", "/"))
                held = self.held(kind)
                assert held is not None
                self.assertEqual(held["name"], name_of(kind))
                self.assertIsNotNone(self.instance.wait_for_state(entity_id))

                listed = self.call(LIST, kind=kind)
                self.assertFalse(listed.error, listed.data)
                rows = {row["helper_id"]: row for row in listed.data["helpers"]}
                self.assertEqual(rows[id_of(kind)]["entity_id"], entity_id)
                self.assertEqual(rows[id_of(kind)]["config"]["name"], name_of(kind))

                changed = self.apply(
                    SAVE, kind=kind, helper_id=id_of(kind), config={"icon": ICON}
                )
                self.assertFalse(changed.error, changed.data)
                self.assertEqual(changed.data["config"]["icon"], ICON)
                held = self.held(kind)
                assert held is not None
                self.assertEqual((held["icon"], held["name"]), (ICON, name_of(kind)))

                stale = self.call(DELETE, kind=kind, helper_id=id_of(kind))
                self.assertEqual(stale.data["config"]["icon"], ICON)
                # The update command of Home Assistant takes the whole fields.
                fields = {key: value for key, value in held.items() if key != "id"}
                self.instance.change_storage_helper(
                    kind, "update", id_of(kind), **{**fields, "icon": "mdi:numeric-2"}
                )
                refused = self.call(
                    DELETE,
                    kind=kind,
                    helper_id=id_of(kind),
                    change_code=stale.data["change_code"],
                )
                self.assertTrue(refused.error)
                self.assertIn("not the code of this removal", refused.data["error"])
                self.assertIsNotNone(self.held(kind))

                gone = self.apply(DELETE, kind=kind, helper_id=id_of(kind))
                self.assertFalse(gone.error, gone.data)
                self.assertIs(gone.data["done"], True)
                self.assertIsNone(self.held(kind))
                self.assertIsNone(
                    self.instance.wait_for_state(entity_id, present=False)
                )

    def test_field_that_the_form_does_not_have_is_refused_in_the_dry_run(self) -> None:
        reply = self.call(
            SAVE,
            kind="input_boolean",
            config={"name": name_of("input_boolean"), "no_such_field": 1},
        )
        self.assertTrue(reply.error)
        self.assertIn("Home Assistant refuses the fields", reply.data["error"])
        self.assertIsNone(self.held("input_boolean"))

    def test_text_that_is_no_kind_is_refused_with_the_kinds(self) -> None:
        for tool, more in (
            (LIST, {}),
            (SAVE, {"config": {"name": "A"}}),
            (DELETE, {"helper_id": "a"}),
        ):
            reply = self.call(tool, kind="template", **more)
            self.assertTrue(reply.error, tool)
            self.assertIn("no kind of a storage helper", reply.data["error"])

    def test_helper_that_does_not_exist_is_refused(self) -> None:
        for tool, more in ((SAVE, {"config": {"icon": ICON}}), (DELETE, {})):
            reply = self.call(
                tool, kind="counter", helper_id=f"{PREFIX}no_such_helper", **more
            )
            self.assertTrue(reply.error, tool)
            self.assertIn("holds no counter helper", reply.data["error"])


if __name__ == "__main__":
    unittest.main()
