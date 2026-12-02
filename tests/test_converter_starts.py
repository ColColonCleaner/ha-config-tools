"""The rules for which automations a bounce of an entity can start."""

from __future__ import annotations

from typing import Any, ClassVar
import unittest

from support import load

starts = load("converter.starts")

ALL_STATES = ["unavailable", "unknown"]


class EntityIdsTest(unittest.TestCase):
    """The entity IDs that a template or a form value names."""

    def test_template_entity_ids_reads_each_state_function_and_the_states_object(
        self,
    ) -> None:
        node = {
            "state": "{{ states('a.b') }} {{ is_state(\"c.d\", 'on') }}",
            "more": ["{{ states.e.f.state }}", {"x": "{{ state_attr('g.h', 'x') }}"}],
            "plain": "sensor.not_a_template",
        }
        self.assertEqual(starts.template_entity_ids(node), {"a.b", "c.d", "e.f", "g.h"})

    def test_source_entity_ids_adds_each_whole_entity_id_value(self) -> None:
        node = [
            {"next_step_id": "sensor"},
            {
                "entities": ["sensor.a", "sensor.b"],
                "entity_id": "binary_sensor.c",
                "precision": "1.5",
                "name": "Temp. Node",
                "state": "{{ states('d.e') }}",
            },
        ]
        self.assertEqual(
            starts.source_entity_ids(node),
            {"sensor.a", "sensor.b", "binary_sensor.c", "d.e"},
        )

    def test_named_in_takes_a_whole_entity_id_only(self) -> None:
        text = '{"a": "sensor.heat_node_smooth", "b": ["sensor.heat_node"]}'
        self.assertEqual(
            starts.named_in(
                text, ["sensor.heat_node", "sensor.heat", "sensor.heat_node_smooth"]
            ),
            ["sensor.heat_node", "sensor.heat_node_smooth"],
        )

    def test_helpers_reading_keeps_no_text(self) -> None:
        entries = [
            {
                "title": "Gap",
                "text": '{"source": "sensor.a", "key": "hidden"}',
                "entities": ["sensor.gap"],
            },
            {
                "title": "None",
                "text": '{"source": "sensor.ab"}',
                "entities": ["sensor.none"],
            },
        ]
        self.assertEqual(
            starts.helpers_reading(entries, ["sensor.a"]),
            [{"title": "Gap", "reads": ["sensor.a"], "entities": ["sensor.gap"]}],
        )


class StateStepsTest(unittest.TestCase):
    """A State trigger against the two steps of a bounce."""

    CASES: tuple[tuple[str, dict[str, Any], Any, list[str]], ...] = (
        (
            "no from and no to fires at each change",
            {},
            "on",
            ["away", "pending", "back"],
        ),
        (
            "not_from unavailable alone still fires on the way back through unknown",
            {"not_from": ["unavailable"]},
            "on",
            ["away", "back"],
        ),
        ("to unknown fires at the pending step", {"to": "unknown"}, "on", ["pending"]),
        ("to on fires on the way back", {"to": "on"}, "on", ["back"]),
        ("to off does not fire for an entity that is on", {"to": "off"}, "on", []),
        ("from on fires on the way away", {"from": "on"}, "on", ["away"]),
        (
            "from off fires at no step for an entity that is on",
            {"from": "off"},
            "on",
            [],
        ),
        ("a list of values matches each one", {"to": ["off", "on"]}, "on", ["back"]),
        (
            "not_from and not_to for both states fire at no step",
            {"not_from": ALL_STATES, "not_to": ALL_STATES},
            "on",
            [],
        ),
        (
            "not_to alone still fires on the way back",
            {"not_to": ALL_STATES},
            "on",
            ["back"],
        ),
        (
            "to null with from on fires on the way away",
            {"from": "on", "to": None},
            "on",
            ["away"],
        ),
        (
            "an attribute value goes to none and back",
            {"attribute": "level"},
            5,
            ["away", "back"],
        ),
        (
            "an attribute with no value does not change",
            {"attribute": "level"},
            None,
            [],
        ),
        (
            "an attribute compares the value as it is",
            {"attribute": "level", "to": "4"},
            4,
            [],
        ),
    )

    def test_each_case(self) -> None:
        for label, trigger, value, expected in self.CASES:
            with self.subTest(label):
                self.assertEqual(starts.state_steps(trigger, value), expected)


class NumericStepsTest(unittest.TestCase):
    """A numeric_state trigger against the two steps of a bounce."""

    CASES: tuple[tuple[str, dict[str, Any], Any, list[str] | None], ...] = (
        ("a value inside the range fires on the way back", {"below": 5}, "1", ["back"]),
        ("a value outside the range fires at no step", {"above": 5}, "1", []),
        ("both limits hold the value", {"above": 0, "below": 5}, "2.5", ["back"]),
        ("a limit is not inside the range", {"above": 2.5}, "2.5", []),
        ("a value that is no number fires at no step", {"below": 5}, "on", []),
        ("an unavailable value fires at no step", {"below": 5}, "unavailable", []),
        (
            "a limit from another entity cannot tell",
            {"below": "sensor.limit"},
            "1",
            None,
        ),
        (
            "a value template cannot tell",
            {"below": 5, "value_template": "{{ 1 }}"},
            "1",
            None,
        ),
        ("an attribute cannot tell", {"below": 5, "attribute": "level"}, "1", None),
    )

    def test_each_case(self) -> None:
        for label, trigger, value, expected in self.CASES:
            with self.subTest(label):
                self.assertEqual(starts.numeric_steps(trigger, value), expected)


class StartsTest(unittest.TestCase):
    """The rows for a list of automations and the bounced entities."""

    BOUNCED: ClassVar[dict[str, dict[str, Any]]] = {
        "sensor.a": {
            "value": "1",
            "attributes": {"level": 4},
            "registry_id": "reg-a",
            "cause": "convert",
        },
        "lock.door": {
            "value": "locked",
            "attributes": {},
            "registry_id": None,
            "cause": "reload: template",
        },
    }

    def rows(self, *automations: dict[str, Any]) -> list[tuple[Any, ...]]:
        return [
            (row["automation"], row["entity"], row["trigger"], row["fires_at"])
            for row in starts.starts(list(automations), self.BOUNCED)
        ]

    @staticmethod
    def automation(
        triggers: Any, on: bool = True, key: str = "triggers"
    ) -> dict[str, Any]:
        return {
            "entity_id": "automation.x",
            "alias": "X",
            "on": on,
            "config": {key: triggers},
        }

    def test_an_automation_that_is_off_starts_nothing(self) -> None:
        self.assertEqual(
            self.rows(
                self.automation(
                    [{"trigger": "state", "entity_id": "sensor.a"}], on=False
                )
            ),
            [],
        )

    def test_a_purpose_specific_trigger_starts_nothing(self) -> None:
        trigger = {"trigger": "lock.locked", "target": {"entity_id": "lock.door"}}
        self.assertEqual(self.rows(self.automation([trigger])), [])

    def test_the_old_keys_and_one_trigger_as_a_mapping(self) -> None:
        trigger = {
            "platform": "state",
            "entity_id": ["sensor.a", "sensor.other"],
            "to": "1",
        }
        self.assertEqual(
            self.rows(self.automation(trigger, key="trigger")),
            [("automation.x", "sensor.a", "state", ["back"])],
        )

    def test_an_attribute_trigger_reads_the_attribute(self) -> None:
        trigger = {
            "trigger": "state",
            "entity_id": "sensor.a",
            "attribute": "level",
            "to": 4,
        }
        self.assertEqual(
            self.rows(self.automation([trigger])),
            [("automation.x", "sensor.a", "state", ["back"])],
        )

    def test_a_device_trigger_by_registry_id_and_another_kind_by_name_read_unknown(
        self,
    ) -> None:
        triggers = [
            {"trigger": "device", "entity_id": "reg-a", "type": "value"},
            {"trigger": "device", "entity_id": "reg-other", "type": "value"},
            {
                "trigger": "event",
                "event_type": "x",
                "event_data": {"entity_id": "lock.door"},
            },
        ]
        self.assertEqual(
            self.rows(self.automation(triggers)),
            [
                ("automation.x", "sensor.a", "device", ["check"]),
                ("automation.x", "lock.door", "event", ["check"]),
            ],
        )

    def test_a_row_carries_the_alias_and_the_cause(self) -> None:
        row = starts.starts(
            [
                self.automation(
                    [{"trigger": "numeric_state", "entity_id": "sensor.a", "below": 5}]
                )
            ],
            self.BOUNCED,
        )[0]
        self.assertEqual(
            (row["alias"], row["cause"], row["fires_at"]), ("X", "convert", ["back"])
        )


if __name__ == "__main__":
    unittest.main()
