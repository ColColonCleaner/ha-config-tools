"""The search for parts of automations, scripts, scenes and blueprints."""

from __future__ import annotations

from typing import Any
import unittest

from support import load

config_parts = load("config_parts")
parts = load("parts")

AUTOMATION = {
    "id": "1700000000001",
    "alias": "Example lamp at dusk",
    "mode": "queued",
    "triggers": [
        {"trigger": "state", "entity_id": "binary_sensor.example_door", "to": "on"},
        {"trigger": "time", "at": "21:00:00"},
    ],
    "conditions": [
        {"condition": "state", "entity_id": "sun.sun", "state": "below_horizon"},
        "{{ is_state('input_boolean.example_switch', 'on') }}",
    ],
    "actions": [
        {
            "action": "light.turn_on",
            "target": {"entity_id": "light.example_lamp"},
            "data": {"brightness_pct": 40},
        },
        {
            "choose": [
                {
                    "conditions": [
                        {"condition": "template", "value_template": "{{ true }}"}
                    ],
                    "sequence": [{"action": "hassio.host_reboot"}],
                }
            ],
            "default": [{"delay": 5}],
        },
        {
            "if": [
                {"condition": "state", "entity_id": "fan.example_fan", "state": "on"}
            ],
            "then": [{"service": "fan.turn_off", "entity_id": "fan.example_fan"}],
        },
        {"repeat": {"count": 2, "sequence": [{"wait_template": "{{ false }}"}]}},
    ],
}
SCRIPT = {
    "alias": "Example routine",
    "mode": "single",
    "fields": {"level": {"selector": {"number": {"min": 1, "max": 9}}}},
    "sequence": [
        {"action": "light.turn_off", "target": {"entity_id": "light.example_lamp"}}
    ],
}
SCENE = {
    "id": "1700000000002",
    "name": "Example evening",
    "entities": {
        "light.example_lamp": {"state": "on", "brightness": 90},
        "fan.example_fan": "off",
    },
}
BLUEPRINT = {
    "blueprint": {
        "name": "Example motion lamp",
        "domain": "automation",
        "input": {
            "motion": {"name": "Motion", "selector": {"entity": {}}},
            "timing": {
                "name": "Timing",
                "input": {"wait": {"name": "Wait", "default": [{"delay": 1}]}},
            },
        },
    },
    "triggers": [{"trigger": "state", "entity_id": "!input motion"}],
    "actions": [{"action": "light.turn_on", "target": "!input lamp"}],
}


def pointers(kind: str, config: Any, **given: Any) -> list[str]:
    actions = frozenset(given.pop("actions", ()))
    filters = parts.Filters(**given)
    return [part.pointer for part in config_parts.find(kind, config, filters, actions)]


class WalkTest(unittest.TestCase):
    """Each part of an item, with its kind and its type."""

    def test_automation_parts_in_document_order(self) -> None:
        found = [
            (part.pointer, part.kind, config_parts.part_type(part))
            for part in config_parts.item_parts("automation", AUTOMATION)
        ]
        self.assertEqual(
            found,
            [
                ("", "item", None),
                ("/triggers/0", "trigger", "state"),
                ("/triggers/1", "trigger", "time"),
                ("/conditions/0", "condition", "state"),
                ("/conditions/1", "condition", "template"),
                ("/actions/0", "action", "light.turn_on"),
                ("/actions/1", "action", "choose"),
                ("/actions/1/choose/0", "option", None),
                ("/actions/1/choose/0/conditions/0", "condition", "template"),
                ("/actions/1/choose/0/sequence/0", "action", "hassio.host_reboot"),
                ("/actions/1/default/0", "action", "delay"),
                ("/actions/2", "action", "if"),
                ("/actions/2/if/0", "condition", "state"),
                ("/actions/2/then/0", "action", "fan.turn_off"),
                ("/actions/3", "action", "repeat"),
                ("/actions/3/repeat/sequence/0", "action", "wait_template"),
            ],
        )

    def test_old_keys_with_one_mapping_are_parts_too(self) -> None:
        old = {
            "trigger": {"platform": "time", "at": "06:00:00"},
            "action": {"service": "light.turn_on"},
        }
        found = [
            (part.pointer, part.kind, config_parts.part_type(part))
            for part in config_parts.item_parts("automation", old)
        ]
        self.assertEqual(
            found,
            [
                ("", "item", None),
                ("/trigger", "trigger", "time"),
                ("/action", "action", "light.turn_on"),
            ],
        )

    def test_script_fields_scene_entities_and_blueprint_inputs(self) -> None:
        def kinds(kind: str, config: Any) -> list[tuple[str, str, Any]]:
            return [
                (part.pointer, part.kind, part.name)
                for part in config_parts.item_parts(kind, config)
            ]

        self.assertEqual(
            kinds("script", SCRIPT),
            [
                ("", "item", None),
                ("/fields/level", "field", "level"),
                ("/sequence/0", "action", None),
            ],
        )
        self.assertEqual(
            kinds("scene", SCENE),
            [
                ("", "item", None),
                ("/entities/light.example_lamp", "entity", "light.example_lamp"),
                ("/entities/fan.example_fan", "entity", "fan.example_fan"),
            ],
        )
        self.assertEqual(
            kinds("blueprint", BLUEPRINT),
            [
                ("", "item", None),
                ("/blueprint/input/motion", "input", "motion"),
                ("/blueprint/input/timing", "input", "timing"),
                ("/blueprint/input/timing/input/wait", "input", "wait"),
                ("/triggers/0", "trigger", None),
                ("/actions/0", "action", None),
            ],
        )

    def test_an_input_default_holds_no_part(self) -> None:
        # A default of an action selector is content of its input.
        wait = next(
            part
            for part in config_parts.item_parts("blueprint", BLUEPRINT)
            if part.name == "wait"
        )
        self.assertEqual(
            parts.content(wait, config_parts.LAYOUTS["blueprint"]),
            {"name": "Wait", "default": [{"delay": 1}]},
        )


class FilterTest(unittest.TestCase):
    """Each filter on items, alone and together."""

    def test_entity_names_the_part_that_holds_it(self) -> None:
        self.assertEqual(
            pointers("automation", AUTOMATION, entities=frozenset({"fan.example_fan"})),
            ["/actions/2/if/0", "/actions/2/then/0"],
        )

    def test_entity_of_a_scene_is_its_key(self) -> None:
        self.assertEqual(
            pointers("scene", SCENE, entities=frozenset({"fan.example_fan"})),
            ["/entities/fan.example_fan"],
        )

    def test_action_by_its_name_or_its_domain(self) -> None:
        self.assertEqual(
            pointers("automation", AUTOMATION, actions=["hassio.host_reboot"]),
            ["/actions/1/choose/0/sequence/0"],
        )
        self.assertEqual(
            pointers("automation", AUTOMATION, actions=["fan", "light.turn_on"]),
            ["/actions/0", "/actions/2/then/0"],
        )

    def test_key_with_a_value_finds_the_item_itself(self) -> None:
        self.assertEqual(
            pointers(
                "automation", AUTOMATION, key="mode", has_value=True, value="queued"
            ),
            [""],
        )
        self.assertEqual(
            pointers(
                "automation", AUTOMATION, key="mode", has_value=True, value="single"
            ),
            [],
        )

    def test_text_and_part_kind_combine_with_and(self) -> None:
        self.assertEqual(
            pointers("automation", AUTOMATION, text="EXAMPLE_SWITCH"),
            ["/conditions/1"],
        )
        self.assertEqual(
            pointers(
                "automation",
                AUTOMATION,
                domains=frozenset({"light"}),
                kinds=frozenset({"action"}),
            ),
            ["/actions/0"],
        )

    def test_blueprint_input_text(self) -> None:
        self.assertEqual(
            pointers("blueprint", BLUEPRINT, text="!input motion"),
            ["/triggers/0"],
        )
        self.assertEqual(
            pointers("blueprint", BLUEPRINT, kinds=frozenset({"input"}), text="wait"),
            ["/blueprint/input/timing/input/wait"],
        )

    def test_no_filter_matches_each_part(self) -> None:
        self.assertEqual(len(pointers("automation", AUTOMATION)), 16)


class ActionWantedTest(unittest.TestCase):
    """The action filter on its own."""

    def test_a_text_with_no_dot_names_a_domain(self) -> None:
        self.assertTrue(
            config_parts.action_named("hassio.host_reboot", frozenset({"hassio"}))
        )
        self.assertFalse(
            config_parts.action_named("hassio.host_reboot", frozenset({"has"}))
        )
        self.assertFalse(
            config_parts.action_named("light.turn_on", frozenset({"light.turn_off"}))
        )


if __name__ == "__main__":
    unittest.main()
