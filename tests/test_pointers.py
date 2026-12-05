"""The path into a document, the three operations, and the outline of a dashboard."""

from __future__ import annotations

import copy
import unittest

from support import load

pointers = load("pointers")

DASHBOARD = {
    "title": "Home",
    "views": [
        {
            "title": "Start",
            "path": "start",
            "cards": [{"type": "entities", "entities": ["sun.sun"]}, {"type": "map"}],
        },
        {
            "title": "Energy",
            "type": "sections",
            "sections": [{"cards": [{"type": "gauge", "entity": "sensor.power"}]}],
            "badges": [{"entity": "sun.sun"}],
        },
    ],
}


def _changed(document, *operations):
    return pointers.changes(document, list(operations))


class TokensTest(unittest.TestCase):
    """A pointer and its tokens, by RFC 6901."""

    def test_empty_pointer_has_no_token(self) -> None:
        self.assertEqual(pointers.tokens(""), [])

    def test_each_slash_starts_a_token(self) -> None:
        self.assertEqual(pointers.tokens("/views/0/cards"), ["views", "0", "cards"])

    def test_single_slash_is_one_empty_token(self) -> None:
        self.assertEqual(pointers.tokens("/"), [""])

    def test_two_escapes_turn_back(self) -> None:
        self.assertEqual(pointers.tokens("/a~1b/m~0n"), ["a/b", "m~n"])

    def test_tilde_zero_one_is_a_tilde_and_a_one(self) -> None:
        # RFC 6901, section 4: ~1 turns back first, so ~01 never becomes a slash.
        self.assertEqual(pointers.tokens("/~01"), ["~1"])

    def test_pointer_with_no_leading_slash_is_refused(self) -> None:
        with self.assertRaisesRegex(pointers.PointerError, "does not start with"):
            pointers.tokens("views/0")

    def test_other_escape_is_refused(self) -> None:
        kind = pointers.PointerError
        for pointer in ("/a~2b", "/a~"):
            with self.subTest(pointer=pointer), self.assertRaisesRegex(kind, "~0"):
                pointers.tokens(pointer)

    def test_pointer_of_steps_escapes_and_turns_back(self) -> None:
        pointer = pointers.pointer_of(["views", 1, "a/b", "m~n"])
        self.assertEqual(pointer, "/views/1/a~1b/m~0n")
        self.assertEqual(pointers.tokens(pointer), ["views", "1", "a/b", "m~n"])


class ResolveTest(unittest.TestCase):
    """The value that a pointer names."""

    def test_empty_pointer_names_the_whole_document(self) -> None:
        self.assertIs(pointers.resolve(DASHBOARD, ""), DASHBOARD)

    def test_pointer_goes_through_objects_and_lists(self) -> None:
        self.assertEqual(
            pointers.resolve(DASHBOARD, "/views/0/cards/1"), {"type": "map"}
        )
        self.assertEqual(
            pointers.resolve(DASHBOARD, "/views/1/sections/0/cards/0/entity"),
            "sensor.power",
        )

    def test_key_that_the_object_does_not_hold_is_refused(self) -> None:
        with self.assertRaisesRegex(pointers.PointerError, "'theme'"):
            pointers.resolve(DASHBOARD, "/views/0/theme")

    def test_index_after_the_last_element_is_refused(self) -> None:
        with self.assertRaisesRegex(pointers.PointerError, "holds 2 element"):
            pointers.resolve(DASHBOARD, "/views/2")

    def test_index_with_a_leading_zero_and_a_word_are_refused(self) -> None:
        kind = pointers.PointerError
        for token in ("01", "first", "-1", "-"):
            with self.subTest(token=token), self.assertRaisesRegex(kind, "an index"):
                pointers.resolve(DASHBOARD, f"/views/{token}")

    def test_step_into_a_text_is_refused(self) -> None:
        with self.assertRaisesRegex(pointers.PointerError, "no object and no list"):
            pointers.resolve(DASHBOARD, "/title/0")


class ChangesTest(unittest.TestCase):
    """The operations add, remove and replace, by RFC 6902."""

    def test_replace_sets_the_value_and_reports_both_states(self) -> None:
        new, done = _changed(
            DASHBOARD,
            {"op": "replace", "path": "/views/0/cards/1", "value": {"type": "clock"}},
        )
        self.assertEqual(new["views"][0]["cards"][1], {"type": "clock"})
        self.assertEqual(
            done,
            [
                {
                    "op": "replace",
                    "path": "/views/0/cards/1",
                    "now": {"type": "map"},
                    "new": {"type": "clock"},
                }
            ],
        )

    def test_given_document_stays_as_it_is(self) -> None:
        before = copy.deepcopy(DASHBOARD)
        _changed(DASHBOARD, {"op": "remove", "path": "/views/0"})
        self.assertEqual(DASHBOARD, before)

    def test_add_with_an_index_puts_the_value_before_that_element(self) -> None:
        new, done = _changed(
            DASHBOARD, {"op": "add", "path": "/views/0/cards/1", "value": {"type": "x"}}
        )
        kinds = [card["type"] for card in new["views"][0]["cards"]]
        self.assertEqual(kinds, ["entities", "x", "map"])
        self.assertIsNone(done[0]["now"])

    def test_add_after_the_last_element_by_its_number_and_by_a_hyphen(self) -> None:
        for token in ("2", "-"):
            with self.subTest(token=token):
                new, _done = _changed(
                    DASHBOARD,
                    {
                        "op": "add",
                        "path": f"/views/0/cards/{token}",
                        "value": {"type": "x"},
                    },
                )
                self.assertEqual(new["views"][0]["cards"][2], {"type": "x"})
                self.assertEqual(len(new["views"][0]["cards"]), 3)

    def test_kind_that_is_no_text_is_refused(self) -> None:
        # Finding C6: a list as the kind raised TypeError, because a list has no hash.
        for kind in (["add"], {"a": 1}):
            with (
                self.subTest(kind=kind),
                self.assertRaisesRegex(pointers.PointerError, "has the kind"),
            ):
                _changed(DASHBOARD, {"op": kind, "path": "/title", "value": 1})

    def test_add_two_places_after_the_last_element_is_refused(self) -> None:
        with self.assertRaisesRegex(pointers.PointerError, "Operation 1: .*holds 2"):
            _changed(DASHBOARD, {"op": "add", "path": "/views/0/cards/3", "value": 1})

    def test_add_of_a_new_key_and_of_a_key_that_exists(self) -> None:
        new, done = _changed(
            DASHBOARD,
            {"op": "add", "path": "/views/0/icon", "value": "mdi:home"},
            {"op": "add", "path": "/title", "value": "House"},
        )
        self.assertEqual(new["views"][0]["icon"], "mdi:home")
        self.assertEqual(new["title"], "House")
        self.assertEqual([entry["now"] for entry in done], [None, "Home"])

    def test_remove_takes_an_element_and_a_key_away(self) -> None:
        new, done = _changed(
            DASHBOARD,
            {"op": "remove", "path": "/views/0/cards/0"},
            {"op": "remove", "path": "/views/1/badges"},
        )
        self.assertEqual(new["views"][0]["cards"], [{"type": "map"}])
        self.assertNotIn("badges", new["views"][1])
        self.assertEqual(done[0]["now"]["type"], "entities")
        self.assertIsNone(done[0]["new"])

    def test_remove_and_replace_of_a_key_that_is_not_there_are_refused(self) -> None:
        error, text = pointers.PointerError, "Operation 1: .*'theme'"
        for kind in ("remove", "replace"):
            operation = {"op": kind, "path": "/views/0/theme", "value": 1}
            with self.subTest(kind=kind), self.assertRaisesRegex(error, text):
                _changed(DASHBOARD, operation)

    def test_each_operation_sees_the_result_of_the_one_before(self) -> None:
        new, done = _changed(
            DASHBOARD,
            {"op": "add", "path": "/views/0", "value": {"title": "New"}},
            {"op": "replace", "path": "/views/1/title", "value": "First"},
        )
        self.assertEqual(
            [view["title"] for view in new["views"]], ["New", "First", "Energy"]
        )
        self.assertEqual(done[1]["now"], "Start")

    def test_operation_that_does_not_fit_refuses_the_whole_list(self) -> None:
        before = copy.deepcopy(DASHBOARD)
        with self.assertRaisesRegex(pointers.PointerError, "Operation 2"):
            _changed(
                DASHBOARD,
                {"op": "remove", "path": "/views/0"},
                {"op": "remove", "path": "/views/5"},
            )
        self.assertEqual(DASHBOARD, before)

    def test_whole_document_can_be_set_also_where_none_exists(self) -> None:
        new, done = _changed(None, {"op": "add", "path": "", "value": {"views": []}})
        self.assertEqual(new, {"views": []})
        self.assertIsNone(done[0]["now"])
        new, done = _changed(
            DASHBOARD, {"op": "replace", "path": "", "value": {"views": []}}
        )
        self.assertEqual(new, {"views": []})
        self.assertEqual(done[0]["now"], DASHBOARD)

    def test_replace_of_a_document_that_does_not_exist_is_refused(self) -> None:
        with self.assertRaisesRegex(pointers.PointerError, "needs a document"):
            _changed(None, {"op": "replace", "path": "", "value": {"views": []}})

    def test_remove_of_the_whole_document_leaves_none(self) -> None:
        new, done = _changed(DASHBOARD, {"op": "remove", "path": ""})
        self.assertIsNone(new)
        self.assertEqual(done[0]["now"], DASHBOARD)

    def test_null_as_the_whole_document_is_refused(self) -> None:
        # Removing the root is the one way to delete the stored configuration (L7).
        for kind in ("add", "replace"):
            with (
                self.subTest(kind=kind),
                self.assertRaisesRegex(pointers.PointerError, "cannot be null"),
            ):
                _changed(DASHBOARD, {"op": kind, "path": "", "value": None})

    def test_remove_of_a_document_that_does_not_exist_is_refused(self) -> None:
        with self.assertRaisesRegex(pointers.PointerError, "needs a document"):
            _changed(None, {"op": "remove", "path": ""})

    def test_path_into_a_document_that_does_not_exist_is_refused(self) -> None:
        with self.assertRaisesRegex(pointers.PointerError, "no document exists"):
            _changed(
                DASHBOARD,
                {"op": "remove", "path": ""},
                {"op": "add", "path": "/views", "value": []},
            )

    def test_wrong_operations_are_refused(self) -> None:
        cases = (
            (
                {"op": "test", "path": "/title", "value": "Home"},
                "kinds are add, remove, replace, move, copy",
            ),
            ({"op": "add", "value": 1}, "no path"),
            ({"op": "add", "path": "/title"}, "has no value"),
            ("remove /title", "is no object"),
        )
        error = pointers.PointerError
        for operation, text in cases:
            with self.subTest(operation=operation), self.assertRaisesRegex(error, text):
                _changed(DASHBOARD, operation)

    def test_empty_list_of_operations_is_refused(self) -> None:
        with self.assertRaisesRegex(pointers.PointerError, "is empty"):
            pointers.changes(DASHBOARD, [])

    def test_result_holds_a_copy_of_the_given_value(self) -> None:
        value = {"type": "x", "entities": ["a"]}
        new, done = _changed(
            DASHBOARD, {"op": "add", "path": "/views/0/cards/-", "value": value}
        )
        value["entities"].append("b")
        self.assertEqual(new["views"][0]["cards"][2]["entities"], ["a"])
        self.assertEqual(done[0]["new"]["entities"], ["a"])


class MoveCopyTest(unittest.TestCase):
    """The operations move and copy, by RFC 6902 sections 4.4 and 4.5."""

    def test_move_takes_a_card_out_of_one_list_and_into_another(self) -> None:
        new, done = _changed(
            DASHBOARD,
            {
                "op": "move",
                "from": "/views/0/cards/0",
                "path": "/views/1/sections/0/cards/-",
            },
        )
        self.assertEqual(new["views"][0]["cards"], [{"type": "map"}])
        kinds = [card["type"] for card in new["views"][1]["sections"][0]["cards"]]
        self.assertEqual(kinds, ["gauge", "entities"])
        self.assertEqual(
            done,
            [
                {
                    "op": "move",
                    "from": "/views/0/cards/0",
                    "path": "/views/1/sections/0/cards/-",
                    "now": None,
                    "new": {"type": "entities", "entities": ["sun.sun"]},
                }
            ],
        )

    def test_move_in_one_list_counts_the_path_after_the_removal(self) -> None:
        # RFC 6902 section 4.4: a remove at from, then an add at the path.
        new, _done = _changed(
            DASHBOARD,
            {"op": "move", "from": "/views/0/cards/0", "path": "/views/0/cards/1"},
        )
        kinds = [card["type"] for card in new["views"][0]["cards"]]
        self.assertEqual(kinds, ["map", "entities"])

    def test_move_of_a_key_sets_the_key_and_removes_the_old_one(self) -> None:
        new, done = _changed(
            DASHBOARD,
            {"op": "move", "from": "/views/1/badges", "path": "/views/0/badges"},
        )
        self.assertEqual(new["views"][0]["badges"], [{"entity": "sun.sun"}])
        self.assertNotIn("badges", new["views"][1])
        self.assertIsNone(done[0]["now"])

    def test_move_to_its_own_path_changes_nothing(self) -> None:
        new, _done = _changed(
            DASHBOARD, {"op": "move", "from": "/views/0", "path": "/views/0"}
        )
        self.assertEqual(new, DASHBOARD)

    def test_move_into_its_own_part_is_refused(self) -> None:
        with self.assertRaisesRegex(
            pointers.PointerError, "Operation 1: .*its own part"
        ):
            _changed(
                DASHBOARD,
                {"op": "move", "from": "/views/0", "path": "/views/0/cards/0"},
            )

    def test_copy_keeps_the_source_and_holds_its_own_value(self) -> None:
        new, done = _changed(
            DASHBOARD,
            {
                "op": "copy",
                "from": "/views/0/cards/0",
                "path": "/views/1/sections/0/cards/0",
            },
        )
        self.assertEqual(len(new["views"][0]["cards"]), 2)
        copied = new["views"][1]["sections"][0]["cards"][0]
        self.assertEqual(copied, {"type": "entities", "entities": ["sun.sun"]})
        copied["entities"].append("sensor.x")
        self.assertEqual(new["views"][0]["cards"][0]["entities"], ["sun.sun"])
        self.assertEqual(done[0]["from"], "/views/0/cards/0")

    def test_each_move_sees_the_result_of_the_one_before(self) -> None:
        new, _done = _changed(
            DASHBOARD,
            {"op": "add", "path": "/views/0/sections", "value": [{"cards": []}]},
            {
                "op": "move",
                "from": "/views/0/cards/0",
                "path": "/views/0/sections/0/cards/-",
            },
            {
                "op": "move",
                "from": "/views/0/cards/0",
                "path": "/views/0/sections/0/cards/-",
            },
            {"op": "remove", "path": "/views/0/cards"},
        )
        kinds = [card["type"] for card in new["views"][0]["sections"][0]["cards"]]
        self.assertEqual(kinds, ["entities", "map"])
        self.assertNotIn("cards", new["views"][0])

    def test_wrong_from_is_refused(self) -> None:
        cases = (
            ({"op": "move", "path": "/a"}, "has no from that is a text"),
            ({"op": "copy", "path": "/a", "from": 3}, "has no from that is a text"),
            ({"op": "move", "path": "/a", "from": "views"}, "no JSON Pointer"),
            (
                {"op": "copy", "path": "/a", "from": "/views/7"},
                "Operation 1: .*holds 2",
            ),
        )
        error = pointers.PointerError
        for operation, text in cases:
            with self.subTest(operation=operation), self.assertRaisesRegex(error, text):
                _changed(DASHBOARD, operation)

    def test_move_in_a_document_that_does_not_exist_is_refused(self) -> None:
        with self.assertRaisesRegex(pointers.PointerError, "no document exists"):
            _changed(None, {"op": "move", "from": "/views", "path": ""})


class OutlineTest(unittest.TestCase):
    """The short description of a dashboard."""

    def test_outline_names_the_keys_and_each_view_with_its_counts(self) -> None:
        self.assertEqual(
            pointers.outline(DASHBOARD),
            {
                "keys": ["title", "views"],
                "views": [
                    {
                        "pointer": "/views/0",
                        "title": "Start",
                        "path": "start",
                        "sections": 0,
                        "cards": 2,
                        "badges": 0,
                    },
                    {
                        "pointer": "/views/1",
                        "title": "Energy",
                        "type": "sections",
                        "sections": 1,
                        "cards": 0,
                        "badges": 1,
                    },
                ],
            },
        )

    def test_dashboard_of_a_strategy_has_no_view(self) -> None:
        self.assertEqual(
            pointers.outline({"strategy": {"type": "map"}}),
            {"keys": ["strategy"], "views": []},
        )

    def test_value_that_is_no_object_has_an_empty_outline(self) -> None:
        self.assertEqual(pointers.outline(None), {"keys": [], "views": []})


if __name__ == "__main__":
    unittest.main()
