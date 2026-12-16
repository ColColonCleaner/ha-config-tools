"""The search for parts of a dashboard configuration: views, sections, cards and badges."""

from __future__ import annotations

import unittest

from support import load

parts = load("parts")

DASHBOARD = {
    "title": "Home",
    "views": [
        {
            "title": "Start",
            "cards": [
                {
                    "type": "entities",
                    "entities": ["light.kitchen", {"entity": "fan.example_fan"}],
                },
                {
                    "type": "vertical-stack",
                    "cards": [
                        {
                            "type": "tile",
                            "entity": "light.porch",
                            "icon_animation": True,
                        },
                        {
                            "type": "conditional",
                            "conditions": [
                                {"entity": "sun.sun", "state": "below_horizon"}
                            ],
                            "card": {
                                "type": "custom:example-card",
                                "entity": "light.yard",
                            },
                        },
                    ],
                },
            ],
        },
        {
            "title": "Energy",
            "type": "sections",
            "sections": [
                {
                    "title": "Power",
                    "cards": [{"type": "gauge", "entity": "sensor.power"}],
                }
            ],
            "badges": ["sun.sun", {"type": "entity", "entity": "sensor.power"}],
        },
    ],
}


def _pointers(found) -> list[str]:
    return [part.pointer for part in found]


class WalkTest(unittest.TestCase):
    """Each part, with its pointer, its kind and its view."""

    def test_each_part_in_document_order(self) -> None:
        found = list(parts.parts(DASHBOARD))
        self.assertEqual(
            [(part.pointer, part.kind) for part in found],
            [
                ("/views/0", "view"),
                ("/views/0/cards/0", "card"),
                ("/views/0/cards/1", "card"),
                ("/views/0/cards/1/cards/0", "card"),
                ("/views/0/cards/1/cards/1", "card"),
                ("/views/0/cards/1/cards/1/card", "card"),
                ("/views/1", "view"),
                ("/views/1/sections/0", "section"),
                ("/views/1/sections/0/cards/0", "card"),
                ("/views/1/badges/0", "badge"),
                ("/views/1/badges/1", "badge"),
            ],
        )

    def test_each_part_knows_its_view(self) -> None:
        found = {
            part.pointer: (part.view, part.view_title)
            for part in parts.parts(DASHBOARD)
        }
        self.assertEqual(found["/views/1/sections/0/cards/0"], (1, "Energy"))

    def test_no_views_gives_no_part(self) -> None:
        self.assertEqual(
            list(parts.parts({"strategy": {"type": "original-states"}})), []
        )
        self.assertEqual(list(parts.parts(None)), [])

    def test_own_content_leaves_out_inner_parts(self) -> None:
        stack = DASHBOARD["views"][0]["cards"][1]
        self.assertEqual(parts.own(stack), {"type": "vertical-stack"})


class FilterTest(unittest.TestCase):
    """Each filter alone, and filters together."""

    def _find(self, views=(), **given) -> list[str]:
        return _pointers(parts.find(DASHBOARD, parts.Filters(**given), views))

    def test_entity_at_any_depth_of_the_part_itself(self) -> None:
        self.assertEqual(
            self._find(entities=frozenset({"fan.example_fan"})), ["/views/0/cards/0"]
        )

    def test_a_stack_does_not_match_for_its_cards(self) -> None:
        self.assertEqual(
            self._find(entities=frozenset({"light.porch"})),
            ["/views/0/cards/1/cards/0"],
        )

    def test_an_entity_in_a_badge_text_and_a_condition(self) -> None:
        self.assertEqual(
            self._find(entities=frozenset({"sun.sun"})),
            ["/views/0/cards/1/cards/1", "/views/1/badges/0"],
        )

    def test_any_of_several_entities(self) -> None:
        self.assertEqual(
            self._find(entities=frozenset({"light.kitchen", "light.yard"})),
            ["/views/0/cards/0", "/views/0/cards/1/cards/1/card"],
        )

    def test_domain(self) -> None:
        self.assertEqual(
            self._find(domains=frozenset({"sensor"})),
            ["/views/1/sections/0/cards/0", "/views/1/badges/1"],
        )

    def test_type(self) -> None:
        self.assertEqual(
            self._find(types=frozenset({"custom:example-card", "gauge"})),
            ["/views/0/cards/1/cards/1/card", "/views/1/sections/0/cards/0"],
        )

    def test_kind(self) -> None:
        self.assertEqual(
            self._find(kinds=frozenset({"section"})), ["/views/1/sections/0"]
        )

    def test_key_with_and_without_a_value(self) -> None:
        self.assertEqual(self._find(key="icon_animation"), ["/views/0/cards/1/cards/0"])
        self.assertEqual(
            self._find(key="icon_animation", has_value=True, value=True),
            ["/views/0/cards/1/cards/0"],
        )
        self.assertEqual(
            self._find(key="icon_animation", has_value=True, value=False), []
        )

    def test_text_without_regard_to_case(self) -> None:
        self.assertEqual(self._find(text="BELOW_HORIZON"), ["/views/0/cards/1/cards/1"])

    def test_filters_combine_with_and(self) -> None:
        self.assertEqual(
            self._find(domains=frozenset({"light"}), types=frozenset({"tile"})),
            ["/views/0/cards/1/cards/0"],
        )

    def test_views_by_pointer_or_title(self) -> None:
        self.assertEqual(
            self._find(views=["/views/1"], kinds=frozenset({"badge"})),
            ["/views/1/badges/0", "/views/1/badges/1"],
        )
        self.assertEqual(
            self._find(views=["energy"], kinds=frozenset({"view"})), ["/views/1"]
        )

    def test_no_filter_matches_each_part(self) -> None:
        self.assertEqual(len(self._find()), 11)


class ValueTest(unittest.TestCase):
    """A value that a caller gives as text."""

    def test_json_value_or_text(self) -> None:
        self.assertIs(parts.value_of("true"), True)
        self.assertEqual(parts.value_of("5"), 5)
        self.assertEqual(parts.value_of("mdi:fan"), "mdi:fan")


if __name__ == "__main__":
    unittest.main()
