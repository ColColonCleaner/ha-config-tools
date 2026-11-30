"""The kinds of a storage helper, and the commands for them."""

from __future__ import annotations

import unittest

from support import load

helper_kinds = load("helper_kinds")


class KindTest(unittest.TestCase):
    """The nine kinds."""

    def test_nine_kinds_are_kinds_and_each_other_text_is_refused(self) -> None:
        self.assertEqual(len(helper_kinds.KINDS), 9)
        for kind in helper_kinds.KINDS:
            self.assertEqual(helper_kinds.check_kind(kind), kind)
        for text in ("template", "", "Input_Boolean", "input_boolean/list"):
            with self.assertRaises(helper_kinds.NoKind) as caught:
                helper_kinds.check_kind(text)
            self.assertIn("counter, input_boolean", str(caught.exception))


class CommandTest(unittest.TestCase):
    """The commands of a kind."""

    def test_list_command_holds_only_its_type(self) -> None:
        self.assertEqual(helper_kinds.command("timer", "list"), {"type": "timer/list"})

    def test_create_command_holds_the_fields(self) -> None:
        self.assertEqual(
            helper_kinds.command("counter", "create", None, {"name": "A", "step": 2}),
            {"type": "counter/create", "name": "A", "step": 2},
        )

    def test_update_and_delete_name_the_helper_with_the_key_of_the_kind(self) -> None:
        self.assertEqual(
            helper_kinds.command("input_text", "update", "a", {"name": "A"}),
            {"type": "input_text/update", "input_text_id": "a", "name": "A"},
        )
        self.assertEqual(
            helper_kinds.command("schedule", "delete", "week"),
            {"type": "schedule/delete", "schedule_id": "week"},
        )

    def test_command_of_no_kind_is_refused(self) -> None:
        with self.assertRaises(helper_kinds.NoKind):
            helper_kinds.command("template", "list")

    def test_reserved_keys_are_the_keys_of_a_command(self) -> None:
        self.assertEqual(
            helper_kinds.reserved_keys("timer"), ("id", "type", "timer_id")
        )


class FieldsTest(unittest.TestCase):
    """The fields of a helper."""

    ITEMS = (
        {"id": "a", "name": "A", "icon": "mdi:a"},
        {"id": "b", "name": "B"},
    )

    def test_find_helper_goes_by_the_id(self) -> None:
        self.assertIs(helper_kinds.find_helper(self.ITEMS, "b"), self.ITEMS[1])
        self.assertIsNone(helper_kinds.find_helper(self.ITEMS, "B"))

    def test_fields_of_an_item_hold_no_key_of_a_command(self) -> None:
        self.assertEqual(
            helper_kinds.fields_of(
                {"id": 1, "type": "timer/update", "timer_id": "a", "name": "A"}, "timer"
            ),
            {"name": "A"},
        )

    def test_merge_keeps_each_other_field_and_drops_a_field_of_none(self) -> None:
        now = {"name": "A", "icon": "mdi:a", "min": 0}
        self.assertEqual(
            helper_kinds.merged(now, {"min": 5, "max": 9}),
            {"name": "A", "icon": "mdi:a", "min": 5, "max": 9},
        )
        self.assertEqual(
            helper_kinds.merged(now, {"icon": None}), {"name": "A", "min": 0}
        )
        self.assertEqual(now, {"name": "A", "icon": "mdi:a", "min": 0})
        self.assertEqual(
            helper_kinds.merged({}, {"name": "B", "x": None}), {"name": "B"}
        )


if __name__ == "__main__":
    unittest.main()
