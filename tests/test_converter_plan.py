"""The plan of a batch, from a throwaway configuration folder and a registry list."""

from __future__ import annotations

from pathlib import Path
import tempfile
import textwrap
from typing import Any
import unittest

from support import load

loader = load("converter.loader")
mapping = load("converter.mapping")
plan = load("converter.plan")

CONFIG = """
    template:
      - triggers:
          - trigger: state
            entity_id: binary_sensor.fence_gate
        binary_sensor:
          - name: Occupancy - Fence Gate
            unique_id: occupancy_fence_gate
            auto_off: "00:00:10"
            state: "{{ true }}"
      - sensor:
          - name: Zero Reading
            unique_id: zero_reading
            state: "{{ 0.0 }}"
          - default_entity_id: sensor.bland
            state: ""
          - unique_id: no_name
            state: "{{ 1 }}"
        cover:
          - name: Hangar Jet Door
            unique_id: hangar_jet_door
            icon: "{{ 'mdi:garage' }}"
            state: "{{ 'open' }}"
    sensor:
      - platform: filter
        name: Temp - Node
        unique_id: temp_node
        entity_id: sensor.temp_raw_node
        filters:
          - {filter: outlier, window_size: 4, radius: 2.0}
          - {filter: lowpass, time_constant: 10}
          - {filter: time_simple_moving_average, window_size: "00:05", precision: 2}
      - platform: filter
        name: Temp - Node Smooth
        unique_id: temp_node_smooth
        entity_id: sensor.temp_raw_node
        filters:
          - {filter: outlier, window_size: 4, radius: 2.0}
          - {filter: lowpass, time_constant: 10}
          - {filter: time_simple_moving_average, window_size: "01:00", precision: 2}
      - platform: history_stats
        name: Bay Recent
        unique_id: bay_recent
        entity_id: binary_sensor.bay
        state: "on"
        type: count
        end: "{{ now() }}"
        duration: "00:30:00"
      - platform: statistics
        name: Water Mean
        unique_id: water_mean
        entity_id: sensor.water_units
        state_characteristic: change
        max_age: {seconds: 90}
"""


def entry(entity_id: str, platform: str, unique_id: str, **more: Any) -> dict[str, Any]:
    """Return a registry entry in the form that the plan takes."""
    return {
        "entity_id": entity_id,
        "platform": platform,
        "unique_id": unique_id,
        "name": None,
        "original_name": None,
        "config_entry_id": None,
        **more,
    }


REGISTRY = [
    entry("sensor.zero_reading", "template", "zero_reading"),
    entry("binary_sensor.occupancy_fence_gate", "template", "occupancy_fence_gate"),
    entry(
        "sensor.no_name_registry", "template", "no_name", original_name="Registry Name"
    ),
    entry("cover.hangar_jet_door", "template", "hangar_jet_door"),
    entry("sensor.temp_node", "filter", "temp_node"),
    entry("sensor.temp_node_smooth", "filter", "temp_node_smooth"),
    entry("sensor.bay_recent", "history_stats", "bay_recent"),
    entry("sensor.water_mean", "statistics", "water_mean"),
    entry("sensor.already_a_helper", "template", "01ABC", config_entry_id="entry-1"),
    entry("sensor.orphan", "filter", "gone"),
    entry("sensor.zero_reading_of_mqtt", "mqtt", "zero_reading"),
]


class PlanTest(unittest.TestCase):
    """One item for each entity ID of a batch."""

    found: list[dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / "configuration.yaml").write_text(
            textwrap.dedent(CONFIG).lstrip("\n"), encoding="utf-8", newline="\n"
        )
        cls.found = loader.entities(loader.load_config(root))

    def one(self, entity_id: str, **named: Any) -> dict[str, Any]:
        item: dict[str, Any] = plan.plan_batch(
            [entity_id], self.found, REGISTRY, **named
        )[0]
        return item

    def fault(self, entity_ids: list[str]) -> str:
        with self.assertRaises(mapping.Refusal) as caught:
            plan.plan_batch(entity_ids, self.found, REGISTRY)
        return str(caught.exception)

    def test_template_sensor_is_ready_with_the_place_of_its_definition(self) -> None:
        zero = self.one("sensor.zero_reading")
        self.assertEqual(
            (
                zero["status"],
                zero["reason"],
                zero["kind"],
                zero["file"],
                zero["line"],
                zero["unique_id"],
                zero["registered"],
            ),
            ("ready", None, "template", "configuration.yaml", 11, "zero_reading", True),
        )
        self.assertEqual([p["handler"] for p in zero["proposals"]], ["template"])
        self.assertEqual(zero["proposals"][0]["steps"][0], {"next_step_id": "sensor"})

    def test_item_keeps_the_yaml_definition_for_the_record(self) -> None:
        zero = self.one("sensor.zero_reading")
        self.assertEqual(
            dict(zero["definition"]),
            {"name": "Zero Reading", "unique_id": "zero_reading", "state": "{{ 0.0 }}"},
        )

    def test_entry_of_another_platform_with_the_same_unique_id_is_no_match(
        self,
    ) -> None:
        self.assertEqual(self.one("sensor.zero_reading_of_mqtt")["status"], "refused")

    def test_listing_holds_each_yaml_entity_with_its_entity_id_and_its_place(
        self,
    ) -> None:
        rows = plan.listing(self.found, REGISTRY)
        self.assertEqual(len(rows), len(self.found))
        by_unique = {row["unique_id"]: row for row in rows if row["unique_id"]}
        self.assertEqual(
            by_unique["occupancy_fence_gate"],
            {
                "entity_id": "binary_sensor.occupancy_fence_gate",
                "kind": "template",
                "platform": "binary_sensor",
                "name": "Occupancy - Fence Gate",
                "unique_id": "occupancy_fence_gate",
                "defined_at": "configuration.yaml:6",
                "has_trigger": True,
            },
        )
        zero = by_unique["zero_reading"]
        self.assertEqual(
            (zero["entity_id"], zero["has_trigger"], zero["defined_at"]),
            ("sensor.zero_reading", False, "configuration.yaml:11"),
        )

    def test_listing_of_an_entity_with_no_registry_entry_has_its_default_id(
        self,
    ) -> None:
        rows = plan.listing(self.found, REGISTRY)
        bland = next(row for row in rows if row["unique_id"] is None)
        self.assertEqual(bland["entity_id"], "sensor.bland")
        self.assertIsNone(bland["name"])

    def test_listing_takes_no_entry_of_another_platform(self) -> None:
        registry = [entry("sensor.of_mqtt", "mqtt", "zero_reading")]
        rows = plan.listing(self.found, registry)
        zero = next(row for row in rows if row["unique_id"] == "zero_reading")
        self.assertIsNone(zero["entity_id"])

    def test_trigger_based_entity_is_refused_with_the_reason(self) -> None:
        door = self.one("binary_sensor.occupancy_fence_gate")
        self.assertEqual((door["status"], door["proposals"]), ("refused", []))
        self.assertIn("trigger-based", door["reason"])
        self.assertIn("state_templates", door["reason"])

    def test_trigger_based_entity_with_a_given_state_is_ready(self) -> None:
        given = "{{ is_state('timer.occupancy_fence_gate_hold', 'active') }}"
        door = self.one(
            "binary_sensor.occupancy_fence_gate",
            states={"binary_sensor.occupancy_fence_gate": given},
        )
        self.assertEqual((door["status"], door["reason"]), ("ready", None))
        (proposal,) = door["proposals"]
        self.assertEqual(
            proposal["steps"][1], {"name": "Occupancy - Fence Gate", "state": given}
        )
        self.assertEqual(proposal["lost"], ["auto_off", "trigger"])
        self.assertEqual(door["definition"]["auto_off"], "00:00:10")

    def test_given_state_for_an_entity_with_no_trigger_is_refused(self) -> None:
        zero = self.one(
            "sensor.zero_reading", states={"sensor.zero_reading": "{{ 1 }}"}
        )
        self.assertEqual(zero["status"], "refused")
        self.assertIn("has no trigger", zero["reason"])

    def test_given_state_of_another_entity_changes_nothing(self) -> None:
        zero = self.one("sensor.zero_reading", states={"sensor.other": "{{ 1 }}"})
        self.assertEqual(zero["status"], "ready")

    def test_entity_with_no_name_in_yaml_takes_the_name_of_its_registry_entry(
        self,
    ) -> None:
        named = self.one("sensor.no_name_registry")
        self.assertEqual(
            (named["status"], named["proposals"][0]["name"]), ("ready", "Registry Name")
        )

    def test_loss_is_refused_until_the_caller_accepts_it_for_that_entity(self) -> None:
        cover = self.one("cover.hangar_jet_door")
        self.assertEqual(cover["status"], "refused")
        self.assertIn("icon template", cover["reason"])
        other = self.one(
            "cover.hangar_jet_door", accept={"cover.other": ["icon template"]}
        )
        self.assertEqual(other["status"], "refused")
        accepted = self.one(
            "cover.hangar_jet_door",
            accept={"cover.hangar_jet_door": ["icon template"]},
        )
        self.assertEqual(
            (accepted["status"], accepted["proposals"][0]["lost"]),
            ("ready", ["icon template"]),
        )

    def test_entity_with_no_registry_entry_is_found_by_its_default_entity_id(
        self,
    ) -> None:
        bland = self.one("sensor.bland")
        self.assertEqual(
            (bland["status"], bland["registered"], bland["kind"]),
            ("refused", False, "template"),
        )
        self.assertIn("no name", bland["reason"])

    def test_history_stats_sensor_and_statistics_sensor_are_ready(self) -> None:
        items = plan.plan_batch(
            ["sensor.bay_recent", "sensor.water_mean"], self.found, REGISTRY
        )
        self.assertEqual(
            [(item["status"], item["proposals"][0]["handler"]) for item in items],
            [("ready", "history_stats"), ("ready", "statistics")],
        )

    def test_filter_sensor_gets_one_proposal_for_each_stage(self) -> None:
        home = self.one("sensor.temp_node")
        self.assertEqual(
            [
                (
                    proposal["name"],
                    proposal["stage"]["filter"],
                    proposal["stage"].get("source"),
                    proposal["stage"].get("old_id"),
                )
                for proposal in home["proposals"]
            ],
            [
                ("Temp - Node - outlier", "outlier", "sensor.temp_raw_node", None),
                ("Temp - Node - lowpass", "lowpass", None, None),
                ("Temp - Node", "time_simple_moving_average", None, "sensor.temp_node"),
            ],
        )

    def test_smooth_sensor_alone_has_the_first_two_stages_of_its_partner(self) -> None:
        home = self.one("sensor.temp_node")
        smooth = self.one("sensor.temp_node_smooth")
        self.assertEqual(
            [proposal["stage"]["key"] for proposal in smooth["proposals"][:2]],
            [proposal["stage"]["key"] for proposal in home["proposals"][:2]],
        )
        self.assertEqual(
            [proposal["name"] for proposal in smooth["proposals"]],
            ["Temp - Node - outlier", "Temp - Node - lowpass", "Temp - Node Smooth"],
        )

    def test_entity_of_a_config_entry_is_refused(self) -> None:
        helper = self.one("sensor.already_a_helper")
        self.assertEqual(helper["status"], "refused")
        self.assertIn("config entry", helper["reason"])

    def test_entity_id_that_nothing_knows_is_refused(self) -> None:
        nowhere = self.one("sensor.nowhere")
        self.assertEqual(nowhere["status"], "refused")
        self.assertIn("no YAML file", nowhere["reason"])

    def test_registry_entry_of_a_filter_with_no_yaml_definition_is_refused(
        self,
    ) -> None:
        self.assertEqual(self.one("sensor.orphan")["status"], "refused")

    def test_batch_that_is_empty_or_too_large_is_a_fault(self) -> None:
        self.assertIn("1 to 10", self.fault([]))
        self.assertIn("1 to 10", self.fault([f"sensor.x{i}" for i in range(11)]))

    def test_batch_that_names_an_entity_two_times_is_a_fault(self) -> None:
        self.assertIn(
            "two times", self.fault(["sensor.zero_reading", "sensor.zero_reading"])
        )

    def test_items_of_a_plan_go_into_the_batch_code(self) -> None:
        entity_ids = ["sensor.temp_node", "sensor.zero_reading"]
        items = plan.plan_batch(entity_ids, self.found, REGISTRY)
        self.assertEqual(len(mapping.batch_code(entity_ids, items, "boot")), 8)


if __name__ == "__main__":
    unittest.main()
