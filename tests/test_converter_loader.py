"""The YAML configuration loader, on a throwaway configuration folder."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import textwrap
import unittest

from support import load

loader = load("converter.loader")
mapping = load("converter.mapping")

SECRET_VALUE = "the-value-that-no-output-may-hold"

FILES = {
    "configuration.yaml": """
        homeassistant:
          packages: !include_dir_named packages
          customize: !include customize.yaml
        automation: !include automations.yaml
        frontend:
          themes: !include_dir_merge_named themes
        group: !include_dir_list lists
        scene: !include_dir_merge_list lists
        rest_command:
          call:
            url: !secret some_url
        template:
          - trigger:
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
                device_class: humidity
                unit_of_measurement: "%"
              - default_entity_id: sensor.bland
                state: ""
            binary_sensor:
              name: One Mapping
              state: "{{ true }}"
          - unique_id: block
            sensor:
              - name: Prefixed
                unique_id: inner
                state: "{{ 1 }}"
        sensor:
          - platform: filter
            name: Temp - Node
            unique_id: temp_node
            entity_id: sensor.temp_raw_node
            filters:
              - filter: outlier
                window_size: 4
                radius: 2.0
          - platform: time_date
            display_options: [time]
        sensor second:
          - platform: statistics
            name: Water Mean
            entity_id: sensor.water_units
            state_characteristic: change
            max_age:
              seconds: 90
        binary_sensor:
          - platform: template
            sensors:
              old_form:
                value_template: "{{ true }}"
    """,
    "customize.yaml": "sensor.x:\n  state_class: measurement\n",
    "automations.yaml": "- id: '1'\n  alias: A\n",
    "secrets.yaml": f"some_url: {SECRET_VALUE}\n",
    "themes/a.yaml": "dark:\n  primary-color: red\n",
    "themes/b.yaml": "light:\n  primary-color: blue\n",
    "lists/one.yaml": "- name: first\n",
    "lists/two.yaml": "- name: second\n- name: third\n",
    "packages/cab.yaml": """
        sensor:
          - platform: history_stats
            name: Bay Recent
            unique_id: bay_recent
            entity_id: binary_sensor.bay
            state: "on"
            type: count
            end: "{{ now() }}"
            duration: "00:30:00"
        template:
          - sensor:
              - name: Problem codes
                unique_id: cab_codes
                icon: mdi:car-wrench
                state: "{{ 1 }}"
    """,
    "packages/.hidden.yaml": "sensor:\n  - platform: filter\n    name: Hidden\n",
    "packages/secrets.yaml": f"sensor: {SECRET_VALUE}\n",
}


class LoaderCase(unittest.TestCase):
    """A test case that makes configuration folders, and removes them at its end."""

    def make(self, extra: dict[str, str] | None = None) -> Path:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        for name, text in {**FILES, **(extra or {})}.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                textwrap.dedent(text).lstrip("\n"), encoding="utf-8", newline="\n"
            )
        return root

    def error(self, extra: dict[str, str]) -> str:
        with self.assertRaises(loader.LoadError) as caught:
            loader.load_config(self.make(extra))
        return str(caught.exception)


class UniqueIdTextTest(LoaderCase):
    """A unique ID that YAML reads as a number is text, as core's cv.string makes it."""

    def test_a_number_unique_id_becomes_text(self) -> None:
        # Finding A11: a number never matched the registry's text.
        config = """
            template:
              - unique_id: 7
                sensor:
                  - name: Seven
                    unique_id: 20240101
                    state: "{{ 1 }}"
              - sensor:
                  - name: Plain
                    unique_id: 42
                    state: "{{ 1 }}"
            sensor:
              - platform: filter
                name: Filtered
                unique_id: 99
                entity_id: sensor.x
                filters:
                  - filter: lowpass
            """
        root = self.make({"configuration.yaml": config})
        ids = {
            found["definition"]["name"]: found["unique_id"]
            for found in loader.entities(loader.load_config(root))
        }
        self.assertEqual(
            (ids["Seven"], ids["Plain"], ids["Filtered"]), ("7-20240101", "42", "99")
        )


class TemplatePlatformTest(LoaderCase):
    """A template block key that names no template platform gives no entity."""

    def test_use_blueprint_gives_no_row(self) -> None:
        # Finding A15: each key outside the block keys counted as a platform.
        config = """
            template:
              - use_blueprint:
                  path: some/blueprint.yaml
                  input: {}
                sensor:
                  - name: From Blueprint
                    unique_id: from_blueprint
                    state: "{{ 1 }}"
            """
        root = self.make({"configuration.yaml": config})
        found = loader.entities(loader.load_config(root))
        self.assertEqual([f["platform"] for f in found], ["sensor"])


class IncludeTest(LoaderCase):
    """The configuration's YAML tags."""

    def setUp(self) -> None:
        self.config = loader.load_config(self.make())

    def test_tag_that_is_no_include_becomes_a_marker(self) -> None:
        self.assertEqual(
            self.config["rest_command"]["call"]["url"], "<!secret some_url>"
        )

    def test_no_value_of_the_secrets_file_is_in_the_configuration(self) -> None:
        self.assertNotIn(SECRET_VALUE, json.dumps(self.config))

    def test_include_puts_the_content_of_the_file_in_place(self) -> None:
        self.assertEqual(self.config["automation"], [{"id": "1", "alias": "A"}])
        self.assertEqual(
            self.config["homeassistant"]["customize"],
            {"sensor.x": {"state_class": "measurement"}},
        )

    def test_include_dir_named_skips_a_hidden_file_and_the_secrets_file(self) -> None:
        self.assertEqual(sorted(self.config["homeassistant"]["packages"]), ["cab"])

    def test_include_dir_merge_named_merges_the_mappings_of_the_files(self) -> None:
        self.assertEqual(
            self.config["frontend"]["themes"],
            {"dark": {"primary-color": "red"}, "light": {"primary-color": "blue"}},
        )

    def test_include_dir_list_gives_one_item_for_each_file(self) -> None:
        self.assertEqual(
            self.config["group"],
            [[{"name": "first"}], [{"name": "second"}, {"name": "third"}]],
        )

    def test_include_dir_merge_list_joins_the_lists_of_the_files(self) -> None:
        self.assertEqual(
            self.config["scene"],
            [{"name": "first"}, {"name": "second"}, {"name": "third"}],
        )


class FolderIncludeTest(LoaderCase):
    """The include tags of a folder, in the cases that annotatedyaml 1.0.2 decides."""

    def test_include_of_a_missing_folder_gives_no_content(self) -> None:
        config = loader.load_config(
            self.make(
                {
                    "configuration.yaml": """
                        a: !include_dir_named nowhere
                        b: !include_dir_merge_named nowhere
                        c: !include_dir_list nowhere
                        d: !include_dir_merge_list nowhere
                    """
                }
            )
        )
        self.assertEqual(config, {"a": {}, "b": {}, "c": [], "d": []})

    def test_empty_file_is_an_empty_mapping_or_no_item(self) -> None:
        config = loader.load_config(
            self.make(
                {
                    "configuration.yaml": """
                        a: !include empty.yaml
                        b: !include_dir_named some
                        c: !include_dir_list some
                    """,
                    "empty.yaml": "",
                    "some/none.yaml": "",
                    "some/one.yaml": "x: 1\n",
                }
            )
        )
        self.assertEqual(
            config, {"a": {}, "b": {"none": {}, "one": {"x": 1}}, "c": [{"x": 1}]}
        )

    def test_files_of_a_folder_come_before_the_files_of_its_subfolders(self) -> None:
        config = loader.load_config(
            self.make(
                {
                    "configuration.yaml": """
                        a: !include_dir_merge_list deep
                        b: !include_dir_merge_named deep_named
                    """,
                    "deep/z.yaml": "- z\n",
                    "deep/a/b.yaml": "- b\n",
                    "deep/a/.c.yaml": "- hidden file\n",
                    "deep/.d/e.yaml": "- hidden folder\n",
                    "deep_named/z.yaml": "key: folder\n",
                    "deep_named/a/b.yaml": "key: subfolder\n",
                }
            )
        )
        self.assertEqual(config, {"a": ["z", "b"], "b": {"key": "subfolder"}})

    def test_file_with_another_ending_than_yaml_is_no_file_of_the_folder(self) -> None:
        config = loader.load_config(
            self.make(
                {
                    "configuration.yaml": "a: !include_dir_named endings\n",
                    "endings/one.yaml": "x: 1\n",
                    "endings/two.yml": "x: 2\n",
                    "endings/THREE.YAML": "x: 3\n",
                }
            )
        )
        self.assertEqual(config, {"a": {"one": {"x": 1}}})


class EntitiesTest(LoaderCase):
    """The YAML entities that the converter knows."""

    def setUp(self) -> None:
        self.found = loader.entities(loader.load_config(self.make()))

    def test_each_entity_is_found_in_the_order_of_the_files(self) -> None:
        self.assertEqual(
            [(e["kind"], e["platform"], e["unique_id"]) for e in self.found],
            [
                ("template", "binary_sensor", "occupancy_fence_gate"),
                ("template", "sensor", "zero_reading"),
                ("template", "sensor", None),
                ("template", "binary_sensor", None),
                ("template", "sensor", "block-inner"),
                ("filter", "sensor", "temp_node"),
                ("statistics", "sensor", None),
                ("legacy_template", "binary_sensor", None),
                ("history_stats", "sensor", "bay_recent"),
                ("template", "sensor", "cab_codes"),
            ],
        )

    def test_block_with_a_trigger_marks_its_entities_and_keeps_the_trigger(
        self,
    ) -> None:
        first, second = self.found[0], self.found[1]
        self.assertIs(first["trigger_based"], True)
        self.assertEqual(sorted(first["block"]), ["trigger"])
        self.assertIs(second["trigger_based"], False)
        self.assertEqual(second["block"], {})

    def test_each_definition_keeps_its_file_and_its_line(self) -> None:
        places = [
            (self.found[index]["file"], self.found[index]["line"])
            for index in (0, 1, 5, 8)
        ]
        self.assertEqual(
            places,
            [
                ("configuration.yaml", 17),
                ("configuration.yaml", 22),
                ("configuration.yaml", 38),
                ("packages/cab.yaml", 2),
            ],
        )

    def test_definition_of_the_loader_maps_to_the_steps_of_its_form(self) -> None:
        zero = mapping.template_entity("sensor", self.found[1]["definition"])
        self.assertEqual(
            zero["steps"][1],
            {
                "name": "Zero Reading",
                "state": "{{ 0.0 }}",
                "device_class": "humidity",
                "unit_of_measurement": "%",
            },
        )

    def test_definition_of_the_loader_goes_into_a_json_record(self) -> None:
        stored = json.loads(json.dumps(self.found[1]["definition"]))
        self.assertEqual(stored["unique_id"], "zero_reading")

    def test_filter_sensor_of_the_loader_gives_one_stage(self) -> None:
        definition = self.found[5]["definition"]
        stages = mapping.cascade(
            [
                {
                    "name": definition["name"],
                    "entity_id": definition["entity_id"],
                    "filters": definition["filters"],
                    "old_id": "sensor.temp_node",
                }
            ]
        )
        self.assertEqual(
            [(stage["name"], stage["filter"], stage["source"]) for stage in stages],
            [("Temp - Node", "outlier", "sensor.temp_raw_node")],
        )


class LoadErrorTest(LoaderCase):
    """A configuration that the loader cannot read."""

    def test_include_of_the_secrets_file_stops_the_load(self) -> None:
        text = self.error({"configuration.yaml": "a: !include secrets.yaml\n"})
        self.assertIn("never opens secrets.yaml", text)

    def test_include_of_a_missing_file_names_the_file(self) -> None:
        text = self.error({"configuration.yaml": "a: !include missing.yaml\n"})
        self.assertIn("missing.yaml", text)

    def test_include_of_a_file_outside_the_configuration_folder_stops_the_load(
        self,
    ) -> None:
        text = self.error({"configuration.yaml": "a: !include ../x.yaml\n"})
        self.assertIn("outside the configuration folder", text)

    def test_include_tag_with_no_argument_names_the_tag_and_its_place(self) -> None:
        for tag in loader.INCLUDES:
            with self.subTest(tag=tag):
                text = self.error({"configuration.yaml": f"x: 1\na: {tag}\n"})
                self.assertEqual(
                    text, f"configuration.yaml line 2: the tag {tag} needs an argument"
                )

    def test_file_that_is_no_yaml_names_the_file(self) -> None:
        self.assertIn("customize.yaml", self.error({"customize.yaml": "a: [1, 2\n"}))

    def test_configuration_that_is_a_list_stops_the_load(self) -> None:
        self.assertIn("no mapping", self.error({"configuration.yaml": "- a\n"}))


class DefinitionsTest(LoaderCase):
    """Each YAML-only definition by its kind, as the workspace's YAML check counts them."""

    def counts(self, extra: dict[str, str] | None = None) -> dict[str, int]:
        found = loader.definitions(loader.load_config(self.make(extra)))
        counted: dict[str, int] = {}
        for row in found:
            counted[row["kind"]] = counted.get(row["kind"], 0) + 1
        return counted

    def test_each_kind_of_the_fixture(self) -> None:
        # The automation of automations.yaml is the UI's, and a group that a list
        # include gives holds no mapping, so neither counts.
        self.assertEqual(
            self.counts(),
            {
                "binary_sensor/template": 1,
                "customize": 1,
                "scene": 3,
                "sensor/filter": 1,
                "sensor/history_stats": 1,
                "sensor/statistics": 1,
                "sensor/time_date": 1,
                "template-trigger/binary_sensor": 1,
                "template/binary_sensor": 1,
                "template/sensor": 4,
            },
        )

    def test_mqtt_helpers_scripts_automations_and_zones_in_a_package(self) -> None:
        package = """
            mqtt:
              - sensor:
                  - name: One
                    state_topic: a/one
                  - name: Two
                    state_topic: a/two
                binary_sensor:
                  name: Three
                  state_topic: a/three
            automation:
              - alias: In a package
                triggers: []
                actions: []
            automation second: !include ../automations.yaml
            script:
              morning:
                sequence: []
            input_boolean:
              example_toggle:
                name: Example toggle
              away: null
            zone:
              - name: Work
                latitude: 1
                longitude: 2
        """
        counted = self.counts({"packages/more.yaml": package})
        self.assertEqual(counted["mqtt/sensor"], 2)
        self.assertEqual(counted["mqtt/binary_sensor"], 1)
        self.assertEqual(counted["automation"], 1)
        self.assertEqual(counted["script"], 1)
        self.assertEqual(counted["input_boolean"], 2)
        self.assertEqual(counted["zone"], 1)

    def test_a_ui_file_holds_no_yaml_only_definition(self) -> None:
        extra = {
            "scripts.yaml": "evening:\n  sequence: []\n",
            "scenes.yaml": "- name: UI scene\n  entities: {}\n",
            "packages/ui.yaml": (
                "script: !include ../scripts.yaml\nscene: !include ../scenes.yaml\n"
            ),
        }
        counted = self.counts(extra)
        self.assertNotIn("script", counted)
        self.assertEqual(counted["scene"], 3)

    def test_each_row_has_its_kind_name_file_and_line(self) -> None:
        rows = loader.definitions(loader.load_config(self.make()))
        filter_row = next(row for row in rows if row["kind"] == "sensor/filter")
        self.assertEqual(
            filter_row,
            {
                "kind": "sensor/filter",
                "name": "Temp - Node",
                "file": "configuration.yaml",
                "line": 38,
            },
        )
        customize = next(row for row in rows if row["kind"] == "customize")
        self.assertEqual(
            (customize["name"], customize["file"]), ("sensor.x", "customize.yaml")
        )
        self.assertNotIn(SECRET_VALUE, json.dumps(rows))


if __name__ == "__main__":
    unittest.main()
