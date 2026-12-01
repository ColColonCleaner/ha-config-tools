"""The mapping from a YAML entity to the steps of its helper form."""

from __future__ import annotations

from typing import Any, ClassVar
import unittest

from support import load

mapping = load("converter.mapping")

ROOMS = (
    "zone_1",
    "zone_2",
    "zone_3",
    "zone_4",
    "zone_5",
    "zone_6",
    "zone_7",
    "zone_8",
    "pantry",
    "zone_9",
    "zone_10",
)
ZERO = {"hours": 0, "minutes": 0, "seconds": 0}


def chain(
    old_id: str, source: str, radius: float, constant: int, window: str
) -> dict[str, Any]:
    """Return a filter sensor with a chain of three filters."""
    return {
        "platform": "filter",
        "name": old_id.replace("_", " ").title(),
        "old_id": "sensor." + old_id,
        "entity_id": source,
        "filters": [
            {"filter": "outlier", "window_size": 4, "radius": radius},
            {"filter": "lowpass", "time_constant": constant},
            {
                "filter": "time_simple_moving_average",
                "window_size": window,
                "precision": 2,
            },
        ],
    }


def chains_of_a_plant() -> list[dict[str, Any]]:
    """Return 36 chains of three filters, of which 6 share their first two stages."""
    out = [
        chain("temp_gap_layers", "sensor.temp_gap_raw_layers", 2.0, 10, "00:05"),
        chain("temp_gap_zones", "sensor.temp_raw_gap_zones", 2.0, 5, "00:05"),
    ]
    for kind, radius in (("temp", 2.0), ("humidity", 4.0)):
        for area in ("node", "top_tier", "lower_tier"):
            source = f"sensor.{kind}_raw_{area}"
            out.append(chain(f"{kind}_{area}", source, radius, 10, "00:05"))
        for area in ("node", "top_tier", "lower_tier"):
            source = f"sensor.{kind}_raw_{area}"
            out.append(chain(f"{kind}_{area}_smooth", source, radius, 10, "01:00"))
        for room in ROOMS:
            constant = 5 if (kind, room) == ("temp", "pantry") else 10
            source = f"sensor.{kind}_raw_{room}"
            out.append(chain(f"{kind}_{room}", source, radius, constant, "00:05"))
    return out


class MappingCase(unittest.TestCase):
    """A test case with a check for a refusal."""

    def assert_refused(
        self, word: str, function: Any, *args: Any, **named: Any
    ) -> None:
        with self.assertRaises(mapping.Refusal) as caught:
            function(*args, **named)
        self.assertIn(word, str(caught.exception))


class DurationTest(MappingCase):
    """The value of a duration field."""

    def test_clock_text_is_hours_and_minutes(self) -> None:
        self.assertEqual(
            mapping.duration("00:05", days=False),
            {"hours": 0, "minutes": 5, "seconds": 0},
        )
        self.assertEqual(
            mapping.duration("01:00", days=False),
            {"hours": 1, "minutes": 0, "seconds": 0},
        )

    def test_clock_text_with_seconds_and_a_day_field(self) -> None:
        self.assertEqual(
            mapping.duration("00:30:00", days=True),
            {"days": 0, "hours": 0, "minutes": 30, "seconds": 0},
        )

    def test_dict_of_days(self) -> None:
        self.assertEqual(mapping.duration({"days": 7}, days=True), {"days": 7, **ZERO})

    def test_24_hours_is_one_day_only_where_the_field_has_days(self) -> None:
        self.assertEqual(mapping.duration("24:00:00", days=True), {"days": 1, **ZERO})
        self.assertEqual(
            mapping.duration("24:00:00", days=False),
            {"hours": 24, "minutes": 0, "seconds": 0},
        )

    def test_90_seconds_become_one_minute_and_30_seconds(self) -> None:
        wanted = {"hours": 0, "minutes": 1, "seconds": 30}
        self.assertEqual(mapping.duration({"seconds": 90}, days=False), wanted)
        self.assertEqual(mapping.duration(90, days=False), wanted)

    def test_each_value_that_is_no_constant_duration_is_refused(self) -> None:
        bad_values: tuple[Any, ...] = (
            "{{ states('input_number.x') }}",
            "5 minutes",
            -1,
            1.5,
            True,
            {"weeks": 1},
            {},
            None,
            {"hours": "1"},
        )
        for bad in bad_values:
            with self.subTest(bad=bad):
                self.assert_refused("duration", mapping.duration, bad, days=False)


class TemplateTest(MappingCase):
    """A state-based template entity."""

    def test_sensor_gives_the_menu_step_and_then_the_form(self) -> None:
        zero = {
            "name": "Zero Reading",
            "unique_id": "zero_reading",
            "state": "{{ 0.0 }}",
            "device_class": "humidity",
            "unit_of_measurement": "%",
        }
        proposal = mapping.template_entity("sensor", zero)
        self.assertEqual(
            proposal["steps"],
            [
                {"next_step_id": "sensor"},
                {
                    "name": "Zero Reading",
                    "state": "{{ 0.0 }}",
                    "device_class": "humidity",
                    "unit_of_measurement": "%",
                },
            ],
        )
        self.assertEqual(
            (
                proposal["handler"],
                proposal["name"],
                proposal["lost"],
                proposal["registry"],
                proposal["notes"],
            ),
            ("template", "Zero Reading", [], {}, []),
        )

    def test_availability_goes_into_the_section_additional_options(self) -> None:
        silo = {
            "name": "Silo Level",
            "unique_id": "silo_level",
            "state": "{{ 1 }}",
            "unit_of_measurement": "%",
            "availability": "{{ has_value('sensor.x') }}",
        }
        self.assertEqual(
            mapping.template_entity("sensor", silo)["steps"][1]["additional_options"],
            {"availability": "{{ has_value('sensor.x') }}"},
        )

    def test_water_with_a_volume_unit_stays(self) -> None:
        water = {
            "name": "Water Units",
            "state": "{{ 1 }}",
            "device_class": "water",
            "state_class": "total_increasing",
            "unit_of_measurement": "gal",
        }
        proposal = mapping.template_entity("sensor", water)
        form = proposal["steps"][1]
        self.assertEqual(
            (form["device_class"], form["unit_of_measurement"], form["state_class"]),
            ("water", "gal", "total_increasing"),
        )
        self.assertEqual(proposal["notes"], [])

    def test_water_with_a_flow_unit_becomes_volume_flow_rate_with_a_note(self) -> None:
        for unit, wanted in (("gal/min", "gal/min"), ("gal/hr", "gal/h")):
            with self.subTest(unit=unit):
                flow = {
                    "name": "Flow",
                    "state": "{{ 1 }}",
                    "device_class": "water",
                    "unit_of_measurement": unit,
                }
                proposal = mapping.template_entity("sensor", flow)
                form = proposal["steps"][1]
                self.assertEqual(
                    (form["device_class"], form["unit_of_measurement"]),
                    ("volume_flow_rate", wanted),
                )
                self.assertEqual(len(proposal["notes"]), 1)

    def test_constant_icon_goes_to_the_registry_and_is_no_form_value(self) -> None:
        codes = {"name": "Problem codes", "state": "{{ 1 }}", "icon": "mdi:car-wrench"}
        proposal = mapping.template_entity("sensor", codes)
        self.assertEqual(proposal["registry"], {"icon": "mdi:car-wrench"})
        self.assertNotIn("icon", proposal["steps"][1])
        self.assertEqual(proposal["lost"], [])

    def test_icon_template_is_refused_until_it_is_accepted(self) -> None:
        icon = {
            "name": "X",
            "state": "{{ 1 }}",
            "icon": "{{ 'mdi:a' if is_state('x.y', 'on') else 'mdi:b' }}",
        }
        self.assert_refused("icon template", mapping.template_entity, "sensor", icon)
        accepted = mapping.template_entity("sensor", icon, accept=("icon template",))
        self.assertEqual(accepted["lost"], ["icon template"])

    def test_attributes_are_refused_until_they_are_accepted(self) -> None:
        idle = {
            "name": "Idle Radio Devices",
            "state": "{{ 1 }}",
            "attributes": {"entity_id": "{{ [] }}"},
        }
        self.assert_refused("attributes", mapping.template_entity, "sensor", idle)
        accepted = mapping.template_entity("sensor", idle, accept=("attributes",))
        self.assertEqual(accepted["lost"], ["attributes"])

    def test_given_state_takes_the_place_of_the_state_and_of_auto_off(self) -> None:
        held = {
            "name": "Occupancy - Fence Gate",
            "unique_id": "occupancy_fence_gate",
            "auto_off": "00:00:10",
            "state": "{{ is_state('binary_sensor.door_contact', 'on') }}",
        }
        self.assert_refused("auto_off", mapping.template_entity, "binary_sensor", held)
        given = "{{ is_state('timer.occupancy_fence_gate_hold', 'active') }}"
        proposal = mapping.template_entity("binary_sensor", held, state=given)
        self.assertEqual(
            proposal["steps"],
            [
                {"next_step_id": "binary_sensor"},
                {"name": "Occupancy - Fence Gate", "state": given},
            ],
        )
        self.assertEqual(proposal["lost"], ["auto_off", "trigger"])
        self.assertEqual(held["auto_off"], "00:00:10")

    def test_given_state_of_a_sensor_keeps_its_unit_and_its_classes(self) -> None:
        moved = {
            "name": "Door Last Move",
            "state": "{{ now() }}",
            "device_class": "timestamp",
        }
        given = "{{ states('input_datetime.door_last_move_stored') }}"
        proposal = mapping.template_entity("sensor", moved, state=given)
        self.assertEqual(
            proposal["steps"][1],
            {
                "name": "Door Last Move",
                "state": given,
                "device_class": "timestamp",
            },
        )
        self.assertEqual(proposal["lost"], ["trigger"])

    def test_given_state_that_is_no_template_is_refused(self) -> None:
        moved = {"name": "Door Last Move", "state": "{{ now() }}"}
        for given in ("", "input_datetime.door_last_move_stored"):
            self.assert_refused(
                "holds no template",
                mapping.template_entity,
                "sensor",
                moved,
                state=given,
            )

    def test_entity_with_no_name_takes_the_fallback_name(self) -> None:
        bland = {"default_entity_id": "sensor.bland", "state": "{{ 1 }}"}
        self.assert_refused("no name", mapping.template_entity, "sensor", bland)
        named = mapping.template_entity("sensor", bland, fallback_name="Bland")
        self.assertEqual(named["steps"][1], {"name": "Bland", "state": "{{ 1 }}"})

    def test_template_as_the_name_is_refused(self) -> None:
        self.assert_refused(
            "constant name",
            mapping.template_entity,
            "sensor",
            {"name": "{{ 'x' }}", "state": "{{ 1 }}"},
        )

    def test_sensor_with_no_state_is_refused(self) -> None:
        self.assert_refused(
            "needs state", mapping.template_entity, "sensor", {"name": "X"}
        )

    def test_tag_in_a_value_is_refused(self) -> None:
        self.assert_refused(
            "tag",
            mapping.template_entity,
            "sensor",
            {"name": "X", "state": "<!secret some_template>"},
        )

    def test_platform_with_no_mapping_is_refused(self) -> None:
        self.assert_refused("no mapping", mapping.template_entity, "fan", {"name": "X"})

    def test_binary_sensor_puts_delays_and_availability_into_one_section(self) -> None:
        door = {
            "name": "Hangar Jet Door Open",
            "state": "{{ 1 }}",
            "device_class": "garage_door",
            "delay_on": "00:00:10",
            "delay_off": {"minutes": 5},
            "availability": "{{ true }}",
        }
        self.assertEqual(
            mapping.template_entity("binary_sensor", door)["steps"],
            [
                {"next_step_id": "binary_sensor"},
                {
                    "name": "Hangar Jet Door Open",
                    "state": "{{ 1 }}",
                    "device_class": "garage_door",
                    "additional_options": {
                        "delay_on": {"hours": 0, "minutes": 0, "seconds": 10},
                        "delay_off": {"hours": 0, "minutes": 5, "seconds": 0},
                        "availability": "{{ true }}",
                    },
                },
            ],
        )

    def test_delay_that_is_a_template_is_refused(self) -> None:
        self.assert_refused(
            "constant duration",
            mapping.template_entity,
            "binary_sensor",
            {"name": "X", "state": "{{ 1 }}", "delay_on": "{{ 5 }}"},
        )

    def test_auto_off_has_no_field(self) -> None:
        self.assert_refused(
            "auto_off",
            mapping.template_entity,
            "binary_sensor",
            {
                "name": "Occupancy - Fence Gate",
                "state": "{{ 1 }}",
                "auto_off": "00:00:10",
            },
        )

    def test_delay_on_a_sensor_has_no_field(self) -> None:
        self.assert_refused(
            "delay_on",
            mapping.template_entity,
            "sensor",
            {"name": "X", "state": "{{ 1 }}", "delay_on": "00:00:10"},
        )


class LockAndCoverTest(MappingCase):
    """A template lock and a template cover."""

    def test_lock_action_as_a_dict_becomes_a_list_and_a_sequence_stays(self) -> None:
        unlock = [
            {
                "condition": "state",
                "entity_id": "alarm_control_panel.house",
                "state": "disarmed",
            },
            {"action": "lock.unlock", "target": {"entity_id": "lock.fence_gate_lock"}},
        ]
        lock_action = {
            "action": "lock.lock",
            "target": {"entity_id": "lock.fence_gate_lock"},
        }
        lock = {
            "name": "Lock - Fence Gate",
            "unique_id": "fence_gate",
            "state": "{{ is_state('lock.x', 'locked') }}",
            "lock": lock_action,
            "unlock": unlock,
        }
        self.assertEqual(
            mapping.template_entity("lock", lock)["steps"],
            [
                {"next_step_id": "lock"},
                {
                    "name": "Lock - Fence Gate",
                    "state": "{{ is_state('lock.x', 'locked') }}",
                    "lock": [lock_action],
                    "unlock": unlock,
                },
            ],
        )

    def test_lock_with_no_unlock_sequence_is_refused(self) -> None:
        self.assert_refused(
            "unlock", mapping.template_entity, "lock", {"name": "X", "lock": []}
        )

    def test_cover_takes_each_field_and_loses_its_icon_template(self) -> None:
        cover = {
            "name": "Hangar Jet Door",
            "unique_id": "hangar_jet_door",
            "device_class": "garage",
            "state": "{{ 'open' }}",
            "position": "{{ 100 }}",
            "icon": "{{ 'mdi:garage' }}",
            "open_cover": [{"action": "button.press"}],
            "close_cover": [{"action": "button.press"}],
            "stop_cover": [{"action": "cover.stop_cover"}],
        }
        self.assert_refused("icon template", mapping.template_entity, "cover", cover)
        proposal = mapping.template_entity("cover", cover, accept=("icon template",))
        self.assertEqual(
            sorted(proposal["steps"][1]),
            [
                "close_cover",
                "device_class",
                "name",
                "open_cover",
                "position",
                "state",
                "stop_cover",
            ],
        )
        self.assertEqual(proposal["lost"], ["icon template"])
        self.assertEqual(proposal["steps"][0], {"next_step_id": "cover"})

    def test_open_cover_with_no_close_cover_is_refused(self) -> None:
        self.assert_refused(
            "together",
            mapping.template_entity,
            "cover",
            {"name": "X", "open_cover": []},
        )


class HistoryStatsTest(MappingCase):
    """A history_stats sensor."""

    BAY: ClassVar[dict[str, Any]] = {
        "platform": "history_stats",
        "name": "Bay Recent",
        "unique_id": "bay_recent",
        "entity_id": "binary_sensor.bay",
        "state": "on",
        "type": "count",
        "end": "{{ now() }}",
        "duration": "00:30:00",
    }

    def without(self, key: str) -> dict[str, Any]:
        return {name: value for name, value in self.BAY.items() if name != key}

    def test_three_steps(self) -> None:
        self.assertEqual(
            mapping.history_stats(self.BAY)["steps"],
            [
                {
                    "name": "Bay Recent",
                    "entity_id": "binary_sensor.bay",
                    "type": "count",
                },
                {"state": ["on"]},
                {
                    "end": "{{ now() }}",
                    "duration": {"days": 0, "hours": 0, "minutes": 30, "seconds": 0},
                    "state_class": "measurement",
                },
            ],
        )

    def test_a_yaml_state_class_goes_into_the_form(self) -> None:
        # Finding A10: the form takes state_class (history_stats/config_flow.py), and
        # YAML takes measurement, total_increasing or null (history_stats/sensor.py).
        total = dict(self.BAY, state_class="total_increasing")
        self.assertEqual(
            mapping.history_stats(total)["steps"][2]["state_class"], "total_increasing"
        )
        empty = dict(self.BAY, state_class=None)
        self.assertNotIn("state_class", mapping.history_stats(empty)["steps"][2])

    def test_seven_days_and_24_hours_use_the_day_field(self) -> None:
        week = dict(self.BAY, type="time", duration={"days": 7})
        self.assertEqual(
            mapping.history_stats(week)["steps"][2]["duration"], {"days": 7, **ZERO}
        )
        day = dict(self.BAY, duration="24:00:00")
        self.assertEqual(
            mapping.history_stats(day)["steps"][2]["duration"], {"days": 1, **ZERO}
        )

    def test_min_state_duration_goes_into_the_section_of_the_options_step(self) -> None:
        # The form holds it in the section additional_settings (L14).
        proposal = mapping.history_stats(dict(self.BAY, min_state_duration="00:00:20"))
        self.assertEqual(
            proposal["steps"][2]["additional_settings"],
            {"min_state_duration": {**ZERO, "days": 0, "seconds": 20}},
        )
        self.assertEqual(proposal["steps"][2]["end"], "{{ now() }}")

    def test_type_defaults_to_time(self) -> None:
        proposal = mapping.history_stats(self.without("type"))
        self.assertEqual(proposal["steps"][0]["type"], "time")

    def test_three_period_keys_and_one_period_key_are_refused(self) -> None:
        three = dict(self.BAY, start="{{ 0 }}")
        self.assert_refused("two of", mapping.history_stats, three)
        self.assert_refused("two of", mapping.history_stats, self.without("end"))

    def test_state_that_yaml_read_as_a_boolean_is_refused(self) -> None:
        self.assert_refused(
            "quotation", mapping.history_stats, dict(self.BAY, state=True)
        )

    def test_option_with_no_field_is_refused(self) -> None:
        self.assert_refused(
            "no_such_option",
            mapping.history_stats,
            dict(self.BAY, no_such_option="00:01"),
        )

    def test_no_source_entity_is_refused(self) -> None:
        self.assert_refused("source", mapping.history_stats, self.without("entity_id"))


class StatisticsTest(MappingCase):
    """A statistics sensor."""

    WATER: ClassVar[dict[str, Any]] = {
        "platform": "statistics",
        "name": "Water Units Over 1 Minute Stat",
        "entity_id": "sensor.water_units",
        "state_characteristic": "change",
        "max_age": {"seconds": 90},
    }

    def test_three_steps_with_the_defaults_of_the_form(self) -> None:
        self.assertEqual(
            mapping.statistics(self.WATER)["steps"],
            [
                {
                    "name": "Water Units Over 1 Minute Stat",
                    "entity_id": "sensor.water_units",
                },
                {"state_characteristic": "change"},
                {
                    "keep_last_sample": False,
                    "percentile": 50,
                    "precision": 2,
                    "max_age": {"hours": 0, "minutes": 1, "seconds": 30},
                },
            ],
        )

    def test_no_maximum_age_and_no_sampling_size_is_refused(self) -> None:
        no_age = {k: v for k, v in self.WATER.items() if k != "max_age"}
        self.assert_refused(
            "maximum age or a sampling size", mapping.statistics, no_age
        )

    def test_keep_last_sample_with_no_maximum_age_is_refused(self) -> None:
        definition = {
            "name": "X",
            "entity_id": "sensor.x",
            "state_characteristic": "mean",
            "sampling_size": 20,
            "keep_last_sample": True,
        }
        self.assert_refused("keep_last_sample", mapping.statistics, definition)

    def test_sampling_size_alone_passes(self) -> None:
        definition = {
            "name": "X",
            "entity_id": "sensor.x",
            "state_characteristic": "mean",
            "sampling_size": 20,
        }
        self.assertEqual(
            mapping.statistics(definition)["steps"][2],
            {
                "keep_last_sample": False,
                "percentile": 50,
                "precision": 2,
                "sampling_size": 20,
            },
        )


class FilterStepTest(MappingCase):
    """One filter of a filter sensor."""

    def test_outlier_takes_its_window_its_radius_and_no_rounding(
        self,
    ) -> None:
        # Core's OutlierFilter rounds nothing when the YAML gives no precision, and
        # the form always rounds, so the helper takes 10 decimals (finding A4).
        self.assertEqual(
            mapping.filter_step({"filter": "outlier", "window_size": 4, "radius": 2.0}),
            ("outlier", {"window_size": 4, "radius": 2.0, "precision": 10}),
        )

    def test_throttle_with_no_precision_takes_no_rounding(self) -> None:
        self.assertEqual(
            mapping.filter_step({"filter": "throttle", "window_size": 3}),
            ("throttle", {"window_size": 3, "precision": 10}),
        )

    def test_a_given_precision_stays(self) -> None:
        self.assertEqual(
            mapping.filter_step({"filter": "range", "upper_bound": 9, "precision": 1}),
            ("range", {"upper_bound": 9, "precision": 1}),
        )

    def test_range_coerces_a_text_bound_as_yaml_does(self) -> None:
        self.assertEqual(
            mapping.filter_step({"filter": "range", "upper_bound": "5"}),
            ("range", {"upper_bound": 5.0, "precision": 10}),
        )

    def test_range_refuses_a_bound_that_is_no_number(self) -> None:
        with self.assertRaises(mapping.Refusal) as caught:
            mapping.filter_step({"filter": "range", "upper_bound": "high"})
        self.assertIn("no number", str(caught.exception))

    def test_range_takes_a_bound_below_0(self) -> None:
        # The range form's bounds have no minimum in core 2026.12.0b3 (finding A6).
        self.assertEqual(
            mapping.filter_step({"filter": "range", "lower_bound": -20}),
            ("range", {"lower_bound": -20, "precision": 10}),
        )

    def test_lowpass_takes_the_default_window_of_1(self) -> None:
        self.assertEqual(
            mapping.filter_step({"filter": "lowpass", "time_constant": 10}),
            ("lowpass", {"window_size": 1, "time_constant": 10, "precision": 2}),
        )

    def test_moving_average_takes_a_duration_and_the_type_last(self) -> None:
        spec = {
            "filter": "time_simple_moving_average",
            "window_size": "00:05",
            "precision": 2,
        }
        self.assertEqual(
            mapping.filter_step(spec),
            (
                "time_simple_moving_average",
                {
                    "window_size": {"hours": 0, "minutes": 5, "seconds": 0},
                    "type": "last",
                    "precision": 2,
                },
            ),
        )

    def test_range_takes_both_bounds(self) -> None:
        spec = {"filter": "range", "lower_bound": 400000, "upper_bound": 500000}
        self.assertEqual(
            mapping.filter_step(spec),
            (
                "range",
                {"lower_bound": 400000, "upper_bound": 500000, "precision": 10},
            ),
        )

    def test_filters_that_the_form_does_not_take_are_refused(self) -> None:
        cases: tuple[tuple[str, dict[str, Any]], ...] = (
            ("no form", {"filter": "kalman"}),
            ("radius", {"filter": "lowpass", "time_constant": 10, "radius": 2.0}),
            (
                "last",
                {
                    "filter": "time_simple_moving_average",
                    "window_size": "00:05",
                    "type": "first",
                },
            ),
            ("count of states", {"filter": "outlier", "window_size": "00:05"}),
        )
        for word, spec in cases:
            with self.subTest(spec=spec):
                self.assert_refused(word, mapping.filter_step, spec)


class CascadeTest(MappingCase):
    """The filter helpers for a list of filter sensors."""

    GAUGE: ClassVar[dict[str, Any]] = {
        "name": "Filtered Water Units",
        "old_id": "sensor.filtered_water_units",
        "entity_id": "sensor.watergauge_value",
        "filters": [
            {"filter": "range", "lower_bound": 400000, "upper_bound": 500000},
            {"filter": "outlier", "window_size": 5, "radius": 50.0},
        ],
    }
    SINGLE: ClassVar[dict[str, Any]] = {
        "name": "Cab battery voltage 30 minute average",
        "old_id": "sensor.cab_battery_voltage_avg30",
        "entity_id": "sensor.cab_battery_voltage",
        "filters": [
            {
                "filter": "time_simple_moving_average",
                "window_size": "00:30",
                "precision": 2,
            }
        ],
    }

    def setUp(self) -> None:
        self.chains = chains_of_a_plant()
        self.stages = mapping.cascade(self.chains)
        self.by_key = {stage["key"]: stage for stage in self.stages}

    def test_36_chains_of_three_filters_give_96_helpers(self) -> None:
        stages = self.stages
        self.assertEqual(
            (
                len(self.chains),
                len(stages),
                sum(stage["filter"] == "outlier" for stage in stages),
                sum(stage["filter"] == "lowpass" for stage in stages),
                len([stage for stage in stages if "old_id" in stage]),
            ),
            (36, 96, 30, 30, 36),
        )

    def test_each_stage_comes_after_the_stage_that_it_reads(self) -> None:
        order = {stage["key"]: index for index, stage in enumerate(self.stages)}
        for stage in self.stages:
            if "parent" in stage:
                self.assertLess(order[stage["parent"]], order[stage["key"]])

    def test_each_stage_has_a_source_or_a_parent_and_never_both(self) -> None:
        for stage in self.stages:
            self.assertNotEqual("source" in stage, "parent" in stage, stage["name"])

    def test_smooth_sensor_reads_the_lowpass_stage_of_its_partner(self) -> None:
        home = self.by_key["last:sensor.temp_node"]
        smooth = self.by_key["last:sensor.temp_node_smooth"]
        lowpass = self.by_key[home["parent"]]
        outlier = self.by_key[lowpass["parent"]]
        self.assertEqual(smooth["parent"], home["parent"])
        self.assertEqual(
            (lowpass["name"], outlier["name"], outlier["source"]),
            ("Temp Node - lowpass", "Temp Node - outlier", "sensor.temp_raw_node"),
        )

    def test_last_stage_keeps_the_name_the_old_id_and_its_own_window(self) -> None:
        home = self.by_key["last:sensor.temp_node"]
        smooth = self.by_key["last:sensor.temp_node_smooth"]
        self.assertEqual(
            (smooth["name"], smooth["old_id"]),
            ("Temp Node Smooth", "sensor.temp_node_smooth"),
        )
        self.assertEqual(
            smooth["values"]["window_size"], {"hours": 1, "minutes": 0, "seconds": 0}
        )
        self.assertEqual(
            home["values"]["window_size"], {"hours": 0, "minutes": 5, "seconds": 0}
        )

    def test_one_chain_keeps_its_own_time_constant(self) -> None:
        pantry = self.by_key["last:sensor.temp_pantry"]
        self.assertEqual(self.by_key[pantry["parent"]]["values"]["time_constant"], 5)

    def test_chain_of_two_gives_2_helpers_and_the_second_is_the_last_stage(
        self,
    ) -> None:
        two = mapping.cascade([self.GAUGE])
        self.assertEqual(
            [
                (
                    stage["name"],
                    stage["filter"],
                    stage.get("source"),
                    stage.get("old_id"),
                )
                for stage in two
            ],
            [
                (
                    "Filtered Water Units - range",
                    "range",
                    "sensor.watergauge_value",
                    None,
                ),
                (
                    "Filtered Water Units",
                    "outlier",
                    None,
                    "sensor.filtered_water_units",
                ),
            ],
        )

    def test_sensor_with_one_filter_gives_1_helper_on_its_source(self) -> None:
        one = mapping.cascade([self.SINGLE])
        self.assertEqual(
            (len(one), one[0]["source"], one[0]["old_id"]),
            (1, "sensor.cab_battery_voltage", "sensor.cab_battery_voltage_avg30"),
        )

    def test_proposal_of_a_stage_is_the_user_form_and_the_form_of_the_filter(
        self,
    ) -> None:
        one = mapping.cascade([self.SINGLE])
        proposal = mapping.filter_proposal(one[0], "sensor.cab_battery_voltage")
        self.assertEqual(
            proposal["steps"],
            [
                {
                    "name": "Cab battery voltage 30 minute average",
                    "entity_id": "sensor.cab_battery_voltage",
                    "filter": "time_simple_moving_average",
                },
                {
                    "window_size": {"hours": 0, "minutes": 30, "seconds": 0},
                    "type": "last",
                    "precision": 2,
                },
            ],
        )

    def test_two_stages_with_the_same_filter_get_different_names(self) -> None:
        twice = dict(
            self.GAUGE,
            filters=[
                {"filter": "outlier"},
                {"filter": "outlier"},
                {"filter": "lowpass"},
            ],
        )
        self.assertEqual(
            [stage["name"] for stage in mapping.cascade([twice])],
            [
                "Filtered Water Units - outlier",
                "Filtered Water Units - outlier 2",
                "Filtered Water Units",
            ],
        )

    def test_sensors_that_do_not_fit_are_refused(self) -> None:
        self.assert_refused(
            "no filter", mapping.cascade, [dict(self.GAUGE, filters=[])]
        )
        self.assert_refused("entity ID", mapping.cascade, [self.GAUGE, self.GAUGE])
        self.assert_refused(
            "tag", mapping.cascade, [dict(self.GAUGE, entity_id="<!secret x>")]
        )


class BatchCodeTest(unittest.TestCase):
    """The code of a dry run."""

    def setUp(self) -> None:
        self.proposal = mapping.template_entity(
            "sensor", {"name": "X", "state": "{{ 1 }}"}
        )
        self.code = mapping.batch_code(
            ["sensor.b", "sensor.a"], [self.proposal], "boot-1"
        )

    def test_code_has_8_hexadecimal_characters(self) -> None:
        self.assertRegex(self.code, r"^[0-9a-f]{8}$")

    def test_order_of_the_entity_ids_does_not_change_the_code(self) -> None:
        again = mapping.batch_code(["sensor.a", "sensor.b"], [self.proposal], "boot-1")
        self.assertEqual(again, self.code)

    def test_new_start_of_home_assistant_changes_the_code(self) -> None:
        other = mapping.batch_code(["sensor.a", "sensor.b"], [self.proposal], "boot-2")
        self.assertNotEqual(other, self.code)

    def test_changed_proposal_changes_the_code(self) -> None:
        changed = mapping.template_entity("sensor", {"name": "X", "state": "{{ 2 }}"})
        other = mapping.batch_code(["sensor.a", "sensor.b"], [changed], "boot-1")
        self.assertNotEqual(other, self.code)


if __name__ == "__main__":
    unittest.main()
