"""The change code of an item, and the search for an item by its ID."""

from __future__ import annotations

import datetime
import unittest

from support import load

items = load("items")


class ChangeCodeTest(unittest.TestCase):
    """The change code is a short code of an item's content."""

    def test_code_has_16_hexadecimal_characters(self) -> None:
        self.assertRegex(items.change_code({"alias": "a"}), r"^[0-9a-f]{16}$")

    def test_same_content_in_another_key_order_has_the_same_code(self) -> None:
        first = {"id": "1", "alias": "a", "triggers": [{"trigger": "time"}]}
        second = {"triggers": [{"trigger": "time"}], "alias": "a", "id": "1"}
        self.assertEqual(items.change_code(first), items.change_code(second))

    def test_changed_value_has_another_code(self) -> None:
        self.assertNotEqual(
            items.change_code({"alias": "a"}), items.change_code({"alias": "b"})
        )

    def test_order_of_a_list_counts(self) -> None:
        self.assertNotEqual(
            items.change_code({"actions": [1, 2]}),
            items.change_code({"actions": [2, 1]}),
        )

    def test_value_that_json_cannot_hold_counts_as_its_text(self) -> None:
        day = datetime.date(2026, 11, 30)
        self.assertEqual(
            items.change_code({"at": day}), items.change_code({"at": "2026-11-30"})
        )

    def test_text_outside_ascii_has_a_code(self) -> None:
        self.assertRegex(items.change_code({"alias": "Küche 20°C"}), r"^[0-9a-f]{16}$")


class AsJsonTest(unittest.TestCase):
    """A value for a tool result holds only what JSON holds."""

    def test_date_becomes_its_text_and_the_rest_stays(self) -> None:
        value = {"at": datetime.date(2026, 11, 30), "n": 1, "list": [True, None]}
        self.assertEqual(
            items.as_json(value), {"at": "2026-11-30", "n": 1, "list": [True, None]}
        )


class FindByIdTest(unittest.TestCase):
    """An item of a list is found by its ID."""

    def test_finds_the_item_with_the_id(self) -> None:
        found = items.find_by_id([{"id": "a", "x": 1}, {"id": "b", "x": 2}], "b")
        self.assertEqual(found, {"id": "b", "x": 2})

    def test_number_as_an_id_is_found_by_its_text(self) -> None:
        self.assertEqual(
            items.find_by_id([{"id": 1700000000000}], "1700000000000"),
            {"id": 1700000000000},
        )

    def test_unknown_id_gives_none(self) -> None:
        self.assertIsNone(items.find_by_id([{"id": "a"}], "b"))

    def test_entry_that_is_no_item_is_passed_over(self) -> None:
        self.assertEqual(
            items.find_by_id(["text", None, {"alias": "no id"}, {"id": "a"}], "a"),
            {"id": "a"},
        )

    def test_first_of_two_items_with_one_id_is_the_result(self) -> None:
        found = items.find_by_id([{"id": "a", "n": 1}, {"id": "a", "n": 2}], "a")
        self.assertEqual(found, {"id": "a", "n": 1})


if __name__ == "__main__":
    unittest.main()
