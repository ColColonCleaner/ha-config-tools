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


class WriteCodeTest(unittest.TestCase):
    """The change code of one write binds the item now and the new content."""

    def test_code_changes_with_the_item_now(self) -> None:
        new = {"id": "a", "alias": "new"}
        self.assertNotEqual(
            items.write_code({"id": "a", "alias": "one"}, new),
            items.write_code({"id": "a", "alias": "two"}, new),
        )

    def test_code_changes_with_the_new_content(self) -> None:
        now = {"id": "a", "alias": "now"}
        self.assertNotEqual(
            items.write_code(now, {"id": "a", "alias": "one"}),
            items.write_code(now, {"id": "a", "alias": "two"}),
        )

    def test_new_item_and_delete_have_different_codes(self) -> None:
        item = {"id": "a"}
        self.assertNotEqual(items.write_code(None, item), items.write_code(item, None))

    def test_same_change_has_the_same_code(self) -> None:
        self.assertEqual(
            items.write_code({"id": "a", "x": 1}, {"id": "a", "x": 2}),
            items.write_code({"x": 1, "id": "a"}, {"x": 2, "id": "a"}),
        )


class NewKeyTest(unittest.TestCase):
    """The ID of a new item."""

    def test_two_keys_differ_and_hold_only_hexadecimal_characters(self) -> None:
        first, second = items.new_key(), items.new_key()
        self.assertNotEqual(first, second)
        self.assertRegex(first, r"^[0-9a-f]{32}$")


class OrderedItemTest(unittest.TestCase):
    """An item for a file has its keys in the editor's order."""

    def test_id_comes_first_then_the_ordered_keys_then_the_rest(self) -> None:
        config = {
            "mode": "single",
            "actions": [],
            "extra": 1,
            "alias": "a",
            "triggers": [],
            "description": "d",
        }
        item = items.ordered_item("k", config, items.AUTOMATION_KEY_ORDER)
        self.assertEqual(
            list(item),
            ["id", "alias", "description", "triggers", "actions", "mode", "extra"],
        )
        self.assertEqual(item["id"], "k")

    def test_id_of_the_configuration_gives_way_to_the_given_id(self) -> None:
        item = items.ordered_item("k", {"id": "other", "alias": "a"}, ("alias",))
        self.assertEqual(item, {"id": "k", "alias": "a"})

    def test_configuration_stays_as_it_was(self) -> None:
        config = {"alias": "a", "id": "other"}
        items.ordered_item("k", config, ("alias",))
        self.assertEqual(config, {"alias": "a", "id": "other"})


class PutAndRemoveTest(unittest.TestCase):
    """An item goes into a list, and leaves it, and each other entry stays."""

    def test_put_replaces_the_item_of_that_id_in_its_place(self) -> None:
        first, last = {"id": "a"}, {"id": "c"}
        before = [first, {"id": "b", "x": 1}, last]
        after = items.put_item(before, "b", {"id": "b", "x": 2})
        self.assertEqual(after, [{"id": "a"}, {"id": "b", "x": 2}, {"id": "c"}])
        self.assertIs(after[0], first)
        self.assertIs(after[2], last)
        self.assertEqual(before[1], {"id": "b", "x": 1})

    def test_put_appends_an_item_with_a_new_id(self) -> None:
        after = items.put_item([{"id": "a"}], "b", {"id": "b"})
        self.assertEqual(after, [{"id": "a"}, {"id": "b"}])

    def test_put_into_an_empty_list(self) -> None:
        self.assertEqual(items.put_item([], "a", {"id": "a"}), [{"id": "a"}])

    def test_put_keeps_an_entry_that_is_no_item(self) -> None:
        after = items.put_item(["text", {"alias": "no id"}], "a", {"id": "a"})
        self.assertEqual(after, ["text", {"alias": "no id"}, {"id": "a"}])

    def test_put_finds_a_number_as_an_id(self) -> None:
        after = items.put_item([{"id": 17}], "17", {"id": "17", "x": 1})
        self.assertEqual(after, [{"id": "17", "x": 1}])

    def test_remove_takes_out_the_item_and_keeps_the_rest(self) -> None:
        before = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
        self.assertEqual(items.remove_item(before, "b"), [{"id": "a"}, {"id": "c"}])
        self.assertEqual(len(before), 3)

    def test_remove_takes_out_only_the_first_of_two_items_with_one_id(self) -> None:
        before = [{"id": "a", "n": 1}, {"id": "a", "n": 2}]
        self.assertEqual(items.remove_item(before, "a"), [{"id": "a", "n": 2}])

    def test_remove_of_an_unknown_id_changes_nothing(self) -> None:
        self.assertEqual(items.remove_item([{"id": "a"}], "b"), [{"id": "a"}])


class KeyedFileTest(unittest.TestCase):
    """An item of a mapping file, such as the script file."""

    def test_find_returns_the_item_under_the_key(self) -> None:
        mapping = {"a": {"alias": "A"}, "b": {"alias": "B"}}
        self.assertEqual(items.find_by_key(mapping, "b"), {"alias": "B"})
        self.assertIsNone(items.find_by_key(mapping, "c"))

    def test_find_passes_over_a_value_that_is_no_item(self) -> None:
        self.assertIsNone(items.find_by_key({"a": "text", "b": None}, "a"))
        self.assertIsNone(items.find_by_key({"a": "text", "b": None}, "b"))

    def test_put_replaces_the_item_whole_and_keeps_its_place(self) -> None:
        before = {"a": {"x": 1}, "b": {"x": 2, "old": True}, "c": {"x": 3}}
        after = items.put_keyed(before, "b", {"x": 9})
        self.assertEqual(list(after), ["a", "b", "c"])
        self.assertEqual(after["b"], {"x": 9})
        self.assertEqual(before["b"], {"x": 2, "old": True})
        self.assertIs(after["a"], before["a"])

    def test_put_adds_a_new_item_as_the_last_one(self) -> None:
        after = items.put_keyed({"a": {}}, "b", {"x": 1})
        self.assertEqual(list(after), ["a", "b"])

    def test_remove_takes_out_the_key_and_keeps_the_rest(self) -> None:
        before = {"a": {}, "b": {}, "c": {}}
        self.assertEqual(list(items.remove_keyed(before, "b")), ["a", "c"])
        self.assertEqual(list(before), ["a", "b", "c"])
        self.assertEqual(items.remove_keyed(before, "z"), before)

    def test_scene_has_the_key_order_of_its_editor(self) -> None:
        item = items.ordered_item(
            "k", {"icon": "i", "entities": {}, "name": "n"}, items.SCENE_KEY_ORDER
        )
        self.assertEqual(list(item), ["id", "name", "entities", "icon"])


class DurationTest(unittest.TestCase):
    """A duration reads as Home Assistant's timer writes it (L9)."""

    def test_duration_of_a_day_has_whole_hours(self) -> None:
        self.assertEqual(
            items.as_json(
                {"a": datetime.timedelta(days=1), "b": datetime.timedelta(seconds=3)}
            ),
            {"a": "24:00:00", "b": "0:00:03"},
        )


class ItemWithNoIdTest(unittest.TestCase):
    """An item with no ID is found by no key (L2)."""

    def test_key_none_does_not_find_an_item_with_no_id(self) -> None:
        listed = [{"alias": "No ID"}, {"id": "None", "alias": "Named None"}]
        self.assertEqual(items.find_by_id(listed, "None"), listed[1])
        self.assertIsNone(items.find_by_id(listed[:1], "None"))

    def test_put_and_remove_with_key_none_leave_an_item_with_no_id(self) -> None:
        # Finding B2: the dry run found no item for "None", and the write replaced the
        # first item with no ID.
        listed = [{"alias": "No ID"}]
        new = {"id": "None", "alias": "New"}
        self.assertEqual(items.put_item(listed, "None", new), [listed[0], new])
        self.assertEqual(items.remove_item(listed, "None"), listed)


if __name__ == "__main__":
    unittest.main()
