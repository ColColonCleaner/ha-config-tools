"""The search for parts of a dashboard configuration: views, sections, cards and badges."""

from __future__ import annotations

from typing import Any, ClassVar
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


class LayoutTest(unittest.TestCase):
    """The search over a layout other than a dashboard's, as the item search uses it."""

    LAYOUT = parts.Layout(
        lists={"steps": "step"},
        ones={"step": "step"},
        keyed={"members": "member"},
        within={"member": parts.Layout(keyed={"members": "member"})},
    )
    CONFIG: ClassVar[dict[str, Any]] = {
        "mode": "queued",
        "steps": [
            {"call": "light.turn_on", "target": {"entity_id": "light.example_lamp"}},
            {"wait": 5, "step": {"call": "fan.turn_off"}},
        ],
        "members": {
            "light.example_lamp": {"state": "on"},
            "group_one": {"members": {"fan.example_fan": "off"}, "steps": [1]},
        },
    }

    def walk(self) -> list[Any]:
        return list(parts.walk(self.CONFIG, self.LAYOUT, "item"))

    def test_walk_names_each_part_with_its_kind_and_its_key(self) -> None:
        self.assertEqual(
            [(part.pointer, part.kind, part.name) for part in self.walk()],
            [
                ("", "item", None),
                ("/steps/0", "step", None),
                ("/steps/1", "step", None),
                ("/steps/1/step", "step", None),
                ("/members/light.example_lamp", "member", "light.example_lamp"),
                ("/members/group_one", "member", "group_one"),
                (
                    "/members/group_one/members/fan.example_fan",
                    "member",
                    "fan.example_fan",
                ),
            ],
        )

    def test_layout_within_a_kind_holds_only_its_own_part_keys(self) -> None:
        # Inside a member, a list "steps" is content, not parts.
        group = next(part for part in self.walk() if part.name == "group_one")
        self.assertEqual(parts.content(group, self.LAYOUT), {"steps": [1]})

    def test_own_content_of_the_item_leaves_out_each_part(self) -> None:
        (item,) = [part for part in self.walk() if part.kind == "item"]
        self.assertEqual(parts.content(item, self.LAYOUT), {"mode": "queued"})

    def test_a_part_key_matches_the_entity_filter_and_the_text(self) -> None:
        filters = parts.Filters(entities=frozenset({"fan.example_fan"}))
        found = [
            part.pointer
            for part in self.walk()
            if parts.matches(part, filters, self.LAYOUT)
        ]
        self.assertEqual(found, ["/members/group_one/members/fan.example_fan"])
        text = parts.Filters(text="EXAMPLE_LAMP")
        self.assertEqual(
            [
                part.pointer
                for part in self.walk()
                if parts.matches(part, text, self.LAYOUT)
            ],
            ["/steps/0", "/members/light.example_lamp"],
        )

    def test_key_value_and_domain_on_the_own_content(self) -> None:
        mode = parts.Filters(key="mode", has_value=True, value="queued")
        self.assertEqual(
            [p.pointer for p in self.walk() if parts.matches(p, mode, self.LAYOUT)],
            [""],
        )
        domain = parts.Filters(domains=frozenset({"fan"}))
        self.assertEqual(
            [p.pointer for p in self.walk() if parts.matches(p, domain, self.LAYOUT)],
            ["/steps/1/step", "/members/group_one/members/fan.example_fan"],
        )

    def test_pairs_gives_each_key_and_value_at_any_depth(self) -> None:
        self.assertEqual(
            list(parts.pairs({"a": {"b": 1}, "c": [{"d": 2}]})),
            [("a", {"b": 1}), ("b", 1), ("c", [{"d": 2}]), ("d", 2)],
        )


class ValueTest(unittest.TestCase):
    """A value that a caller gives as text."""

    def test_json_value_or_text(self) -> None:
        self.assertIs(parts.value_of("true"), True)
        self.assertEqual(parts.value_of("5"), 5)
        self.assertEqual(parts.value_of("mdi:fan"), "mdi:fan")


if __name__ == "__main__":
    unittest.main()
