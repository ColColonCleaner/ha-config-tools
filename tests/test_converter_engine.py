"""The converter's engine, against a stand-in for Home Assistant.

`Fake` holds a registry, the states, the config entries and the YAML entities of now,
all in memory. Each test runs the real engine against it, with the real loader, plan,
mapping and storage, in a throwaway configuration folder.
"""

from __future__ import annotations

import asyncio
import copy
from pathlib import Path
import re
import tempfile
import textwrap
from typing import Any
import unittest

from support import load

loader = load("converter.loader")
mapping = load("converter.mapping")
storage = load("converter.storage")
engine = load("converter.engine")

CONFIG = """
    template:
      - sensor:
          - name: Zero Reading
            unique_id: zero_reading
            state: "{{ 0.0 }}"
            device_class: humidity
            unit_of_measurement: "%"
          - name: Water Units Per Minute
            unique_id: water_per_minute
            state: "{{ 1 }}"
            device_class: water
            unit_of_measurement: gal/min
          - name: Problem codes
            unique_id: codes
            icon: mdi:car-wrench
            state: "{{ 1 }}"
          - name: Water Units Per Hour
            unique_id: water_per_hour
            state: "{{ 1 }}"
            device_class: water
            unit_of_measurement: gal/hr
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
"""
BLAND: dict[str, Any] = {
    "name": None,
    "original_name": None,
    "config_entry_id": None,
    "icon": None,
    "area_id": None,
    "labels": [],
    "aliases": [],
    "device_class": None,
    "hidden_by": None,
    "disabled_by": None,
    "categories": {},
    "options": {},
}
RESTORED: dict[str, Any] = {"state": "unavailable", "attributes": {"restored": True}}
REGISTERED: tuple[tuple[str, str, str, dict[str, Any]], ...] = (
    (
        "sensor.zero_num",
        "template",
        "zero_reading",
        {
            "name": "My Zero",
            "icon": "mdi:percent",
            "area_id": "kitchen",
            "labels": ["a"],
            "options": {"sensor": {"display_precision": 1}},
        },
    ),
    ("sensor.water_units_per_minute", "template", "water_per_minute", {}),
    ("sensor.problem_codes", "template", "codes", {}),
    ("sensor.water_units_per_hour", "template", "water_per_hour", {}),
    ("sensor.temp_node", "filter", "temp_node", {}),
    ("sensor.temp_node_smooth", "filter", "temp_node_smooth", {}),
)


def slug(domain: str, name: str) -> str:
    """Return the entity ID that a name gives."""
    return f"{domain}." + re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


class Fake:
    """Home Assistant in memory, with each call in the form `engine.Api`."""

    boot = "boot-1"

    def __init__(self, config_dir: Path) -> None:
        self.version = mapping.TESTED_VERSION
        self.config_dir = config_dir
        (config_dir / "configuration.yaml").write_text(
            textwrap.dedent(CONFIG).lstrip("\n"), encoding="utf-8", newline="\n"
        )
        self.found = loader.entities(loader.load_config(config_dir))
        self.memory: dict[Any, Any] = {}
        self.entries: dict[str, dict[str, Any]] = {}
        self.states: dict[str, dict[str, Any]] = {}
        # Entry ID to entity ID.
        self.helpers: dict[str, str] = {}
        self.log: list[tuple[Any, ...]] = []
        # Helper name to the faults of its form.
        self.faults: dict[str, list[str]] = {}
        # Helper names whose flow makes no entry.
        self.broken: set[str] = set()
        # Helper name to the attributes of its state.
        self.attributes: dict[str, dict[str, Any]] = {}
        # Helper name to the registry options that its integration writes itself.
        self.own_options: dict[str, dict[str, Any]] = {}
        # The option domains that a settings write leaves out.
        self.lost_options: set[str] = set()
        # The entity IDs whose state does not follow the entity's display unit.
        self.fixed_units: set[str] = set()
        # Helper names whose entity comes after the wait of flow_create.
        self.late: set[str] = set()
        # Entry ID to the entity ID of a late entry, until `arrive`.
        self.pending: dict[str, str] = {}
        # Helper names whose entity shows no state.
        self.no_state: set[str] = set()
        # Helper name to the state that its new helper shows. A filter helper shows
        # unknown by default, until its source changes.
        self.shown_states: dict[str, str] = {}
        # The config entries that exist, and the state that each one's entity shows when
        # its entry loads.
        self.made_entries: set[str] = set()
        self.made_states: dict[str, dict[str, Any]] = {}
        self.made_names: dict[str, str] = {}
        # True makes each move of a registry entry fail.
        self.refuse_move = False
        # True gives a moved registry entry a new registry ID.
        self.move_new_id = False
        # The automations and the config entry texts that the dry run reads.
        self.automation_list: list[dict[str, Any]] = []
        self.entry_text_list: list[dict[str, Any]] = []
        for entity_id, platform, unique_id, more in REGISTERED:
            self.entries[entity_id] = {
                **copy.deepcopy(BLAND),
                "id": f"id-{entity_id}",
                "entity_id": entity_id,
                "platform": platform,
                "unique_id": unique_id,
                **copy.deepcopy(more),
            }
        self.states["sensor.zero_num"] = {
            "state": "0.0",
            "attributes": {"unit_of_measurement": "%", "device_class": "humidity"},
        }
        self.states["sensor.water_units_per_minute"] = {
            "state": "1",
            "attributes": {"unit_of_measurement": "gal/min", "device_class": "water"},
        }
        self.states["sensor.water_units_per_hour"] = {
            "state": "1",
            "attributes": {"unit_of_measurement": "gal/hr", "device_class": "water"},
        }

    def unload(self, *entity_ids: str) -> None:
        """Do what happens between a dry run and a convert.

        The definition leaves the YAML file, and the reload leaves a restored state.
        """
        for entity_id in entity_ids:
            unique_id = self.entries[entity_id]["unique_id"]
            self.found = [e for e in self.found if e["unique_id"] != unique_id]
            self.states[entity_id] = copy.deepcopy(RESTORED)

    async def load_entities(self) -> list[dict[str, Any]]:
        self.loads = getattr(self, "loads", 0) + 1
        return self.found

    async def load_definitions(self) -> list[dict[str, Any]]:
        return copy.deepcopy(getattr(self, "definitions_found", []))

    def registry_entries(self) -> list[dict[str, Any]]:
        return [copy.deepcopy(entry) for entry in self.entries.values()]

    def registry_entry(self, entity_id: str) -> dict[str, Any] | None:
        return copy.deepcopy(self.entries.get(entity_id))

    def state(self, entity_id: str) -> dict[str, Any] | None:
        return copy.deepcopy(self.states.get(entity_id))

    def automations(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self.automation_list)

    def entry_texts(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self.entry_text_list)

    async def statistics_meta(self, entity_id: str) -> dict[str, Any] | None:
        return {"unit": "%"} if entity_id == "sensor.zero_num" else None

    slug_id = staticmethod(slug)

    async def flow_check(self, handler: str, steps: list[dict[str, Any]]) -> list[str]:
        self.log.append(("check", handler, steps))
        form = steps[1] if handler == "template" else steps[0]
        return self.faults.get(form["name"], [])

    async def flow_create(
        self, handler: str, steps: list[dict[str, Any]]
    ) -> dict[str, Any]:
        form = steps[1] if handler == "template" else steps[0]
        if form["name"] in self.broken:
            raise engine.ApiError("the flow ended with abort: already_configured")
        entry_id = f"entry-{len(self.helpers) + len(self.log) + 1}"
        entity_id = slug("sensor", form["name"])
        if entity_id in self.entries or entity_id in self.states:
            entity_id += "_2"
        self.entries[entity_id] = {
            **copy.deepcopy(BLAND),
            "id": f"id-{entry_id}",
            "entity_id": entity_id,
            "platform": handler,
            "unique_id": entry_id,
            "config_entry_id": entry_id,
            "options": copy.deepcopy(self.own_options.get(form["name"], {})),
        }
        self.helpers[entry_id] = entity_id
        attributes = self.attributes.get(
            form["name"], {key: form[key] for key in engine.ATTRIBUTES if key in form}
        )
        no_state = handler == "filter" or form["name"] in self.no_state
        self.states[entity_id] = {
            "state": self.shown_states.get(
                form["name"], "unknown" if no_state else "1"
            ),
            "attributes": attributes,
        }
        self.made_entries.add(entry_id)
        self.made_states[entry_id] = copy.deepcopy(self.states[entity_id])
        self.made_names[entry_id] = form["name"]
        self.log.append(("create", handler, form["name"], form.get("entity_id")))
        if form["name"] in self.late:
            self.pending[entry_id] = self.helpers.pop(entry_id)
            raise engine.EntryWithoutEntity(entry_id)
        return {"entry_id": entry_id, "entity_id": entity_id}

    def arrive(self, entry_id: str) -> None:
        """Give a late entry its entity."""
        self.helpers[entry_id] = self.pending.pop(entry_id)

    def entry_entity(self, entry_id: str) -> str | None:
        return self.helpers.get(entry_id)

    def has_entry(self, entry_id: str) -> bool:
        return entry_id in self.made_entries

    async def remove_entry(self, entry_id: str) -> None:
        if entry_id not in self.made_entries:
            # Core raises UnknownEntry, which the real Api turns into an ApiError.
            raise engine.ApiError(f"Config entry {entry_id} not found.")
        self.made_entries.discard(entry_id)
        self.pending.pop(entry_id, None)
        entity_id = self.helpers.pop(entry_id, None)
        if entity_id is not None:
            self.entries.pop(entity_id)
            self.states.pop(entity_id, None)
        self.log.append(("remove_entry", entity_id))

    def remove_entity(self, entity_id: str) -> None:
        """Remove a registry entry. Its config entry stays, as in core."""
        self.entries.pop(entity_id)
        self.states.pop(entity_id, None)
        for entry_id, held in list(self.helpers.items()):
            if held == entity_id:
                del self.helpers[entry_id]
        self.log.append(("remove_entity", entity_id))

    def move_entity(
        self, entity_id: str, platform: str, entry_id: str, unique_id: str
    ) -> None:
        if self.refuse_move:
            raise engine.ApiError(f"{entity_id} cannot move")
        state = self.states.get(entity_id)
        if state is not None and state["attributes"].get("restored") is not True:
            # Core raises ValueError, which the real Api turns into an ApiError.
            raise engine.ApiError(f"{entity_id} is loaded")
        for other in self.entries.values():
            if other["entity_id"] != entity_id and (
                other["platform"],
                other["unique_id"],
            ) == (platform, unique_id):
                raise engine.ApiError(f"{other['entity_id']} holds {unique_id}")
        self.entries[entity_id].update(
            platform=platform, unique_id=unique_id, config_entry_id=entry_id
        )
        if self.move_new_id:
            self.entries[entity_id]["id"] = f"new-{entity_id}"
        self.helpers[entry_id] = entity_id
        self.log.append(("move", entity_id, entry_id))

    async def reload_entry(self, entry_id: str) -> None:
        """Load the entity of an entry again, as core does for a known registry entry.

        A sensor writes the options for the domain `sensor` at each add
        (`_update_suggested_precision`), and `sensor.private` only for a new registry
        entry (`get_initial_entity_options`), in core 2026.11.3.
        """
        if entry_id not in self.made_entries:
            raise engine.ApiError(f"Config entry {entry_id} not found.")
        entity_id = self.helpers.get(entry_id)
        # Core adds no entity for a disabled registry entry (helpers/entity_platform.py).
        if entity_id is not None and not self.entries[entity_id].get("disabled_by"):
            self.states[entity_id] = copy.deepcopy(self.made_states[entry_id])
            own = self.own_options.get(self.made_names[entry_id], {}).get("sensor")
            if own:
                options = self.entries[entity_id]["options"]
                options["sensor"] = {**options.get("sensor", {}), **own}
        self.log.append(("reload", entry_id))

    def rename_entity(self, entity_id: str, new_id: str) -> None:
        if new_id in self.entries or new_id in self.states:
            raise engine.ApiError(f"{new_id} is in use")
        self.entries[new_id] = {**self.entries.pop(entity_id), "entity_id": new_id}
        self.states[new_id] = self.states.pop(entity_id)
        self.helpers[self.entries[new_id]["config_entry_id"]] = new_id
        self.log.append(("rename", entity_id, new_id))

    def apply_settings(self, entity_id: str, settings: dict[str, Any]) -> None:
        """Write the settings as Home Assistant does.

        The options for a named domain replace the options for that domain, and each
        other domain in the entry stays. A sensor's state shows the display unit in
        its options.
        """
        settings = copy.deepcopy(settings)
        options = settings.pop("options", None) or {}
        entry = self.entries[entity_id]
        entry.update(settings)
        written = {
            domain: values
            for domain, values in options.items()
            if domain not in self.lost_options
        }
        entry["options"] = {**entry["options"], **written}
        # A loaded sensor writes its suggested precision again after each update of its
        # registry entry (`async_registry_entry_updated` in core 2026.11.3).
        name = self.made_names.get(entry.get("config_entry_id") or "")
        own = self.own_options.get(name or "", {}).get("sensor")
        if own and "sensor" in written:
            entry["options"]["sensor"] = {**entry["options"]["sensor"], **own}
        unit = written.get("sensor", {}).get(engine.UNIT)
        if unit and entity_id in self.states and entity_id not in self.fixed_units:
            self.states[entity_id]["attributes"][engine.UNIT] = unit

    def read_settings(self, entity_id: str) -> dict[str, Any]:
        return {key: self.entries[entity_id].get(key) for key in engine.SETTINGS}

    async def sleep(self, seconds: float) -> None:
        self.log.append(("sleep", seconds))

    async def io(self, function: Any, *arguments: Any) -> Any:
        return function(*arguments)

    def made(self) -> list[tuple[Any, ...]]:
        return [entry[1:] for entry in self.log if entry[0] == "create"]


class EngineCase(unittest.TestCase):
    """A test case with a stand-in for Home Assistant in a throwaway folder."""

    def fake(self) -> Fake:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Fake(Path(folder.name))

    def setUp(self) -> None:
        self.api = self.fake()

    def dry(self, *entity_ids: str) -> str:
        document = asyncio.run(engine.dry_run(self.api, list(entity_ids)))
        batch: str = document["batch"]
        return batch

    def stop(self, coroutine: Any) -> str:
        with self.assertRaises(engine.Stop) as caught:
            asyncio.run(coroutine)
        return str(caught.exception)


class DryRunTest(EngineCase):
    """The dry run of a batch."""

    IDS = ("sensor.zero_num", "sensor.temp_node_smooth")

    def setUp(self) -> None:
        super().setUp()
        self.document = asyncio.run(engine.dry_run(self.api, list(self.IDS)))
        self.zero, self.smooth = self.document["items"]

    def test_dry_run_makes_nothing_and_changes_no_entry_and_no_state(self) -> None:
        self.assertEqual(self.api.made(), [])
        self.assertEqual(sorted(self.api.entries), sorted(self.fake().entries))
        self.assertEqual(len(self.api.states), 3)

    def test_dry_run_keeps_its_proposal_and_remembers_the_code(self) -> None:
        batch = self.document["batch"]
        stored = storage.read_json(storage.proposal_path(self.api.config_dir, batch))
        self.assertEqual(stored, self.document)
        self.assertEqual(len(batch), 8)
        self.assertEqual(self.api.memory[("dry", frozenset(self.IDS))], batch)

    def test_item_keeps_what_the_record_needs(self) -> None:
        zero = self.zero
        self.assertEqual(
            (
                zero["state"]["state"],
                zero["registry"]["name"],
                zero["statistics"],
                zero["definition"]["unique_id"],
            ),
            ("0.0", "My Zero", {"unit": "%"}, "zero_reading"),
        )

    def test_dry_run_gives_the_entity_id_of_the_name_and_says_when_it_differs(
        self,
    ) -> None:
        self.assertEqual(
            (self.zero["new_id"], self.zero["rename"]), ("sensor.zero_reading", True)
        )
        self.assertEqual(
            (self.smooth["new_id"], self.smooth["rename"]),
            ("sensor.temp_node_smooth", False),
        )

    def test_each_form_is_checked_and_a_later_stage_on_the_source_of_the_chain(
        self,
    ) -> None:
        checks = [entry for entry in self.api.log if entry[0] == "check"]
        self.assertEqual(
            [(handler, steps[0].get("entity_id")) for _, handler, steps in checks],
            [
                ("template", None),
                ("filter", "sensor.temp_raw_node"),
                ("filter", "sensor.temp_raw_node"),
                ("filter", "sensor.temp_raw_node"),
            ],
        )

    def test_summary_holds_no_definition_and_no_state(self) -> None:
        row = engine.summary(self.document)["entities"][0]
        self.assertEqual(
            sorted(row),
            [
                "defined_at",
                "entity_id",
                "entity_id_from_name",
                "helpers",
                "kind",
                "lost",
                "needs_rename",
                "notes",
                "reason",
                "sources_without_entity",
                "status",
            ],
        )
        self.assertEqual(row["helpers"], ["template: Zero Reading"])
        self.assertEqual(row["defined_at"], "configuration.yaml:3")

    def test_form_that_refuses_a_value_makes_the_item_refused(self) -> None:
        self.api.faults["Zero Reading"] = ["unit_of_measurement: not a valid unit"]
        document = asyncio.run(engine.dry_run(self.api, ["sensor.zero_num"]))
        refused = document["items"][0]
        self.assertEqual(refused["status"], "refused")
        self.assertIn("not a valid unit", refused["reason"])

    def test_summary_of_a_refused_item_names_no_helper(self) -> None:
        self.api.faults["Zero Reading"] = ["unit_of_measurement: not a valid unit"]
        document = asyncio.run(engine.dry_run(self.api, ["sensor.zero_num"]))
        self.assertEqual(len(document["items"][0]["proposals"]), 1)
        row = engine.summary(document)["entities"][0]
        self.assertEqual(
            (row["status"], row["helpers"], row["lost"], row["notes"]),
            ("refused", [], [], []),
        )

    def test_accepted_loss_reaches_the_plan(self) -> None:
        self.api.found[0]["definition"]["icon"] = "{{ 'mdi:a' }}"
        refused = asyncio.run(engine.dry_run(self.api, ["sensor.zero_num"]))
        self.assertEqual(refused["items"][0]["status"], "refused")
        accepted = asyncio.run(
            engine.dry_run(
                self.api,
                ["sensor.zero_num"],
                {"sensor.zero_num": ["icon template"]},
            )
        )
        self.assertEqual(accepted["items"][0]["status"], "ready")
        self.assertEqual(
            engine.summary(accepted)["entities"][0]["lost"], ["icon template"]
        )


class StartsAndSourcesTest(EngineCase):
    """The dry run names what a bounce can start and each source with no entity."""

    IDS = ("sensor.zero_num", "sensor.temp_node_smooth")

    @staticmethod
    def automation(
        name: str, trigger: dict[str, Any], on: bool = True
    ) -> dict[str, Any]:
        return {
            "entity_id": f"automation.{name}",
            "alias": name.title(),
            "on": on,
            "config": {"triggers": [trigger]},
        }

    def test_each_automation_that_the_bounce_can_start_is_named_with_its_cause(
        self,
    ) -> None:
        api = self.api
        api.states["sensor.gap"] = {"state": "3", "attributes": {}}
        api.entry_text_list = [
            {
                "title": "Gap",
                "text": '{"options": {"state": "sensor.zero_num", "key": "hidden-value"}}',
                "entities": ["sensor.gap"],
            },
            {
                "title": "Other",
                "text": '{"options": {"state": "sensor.zero_numbers"}}',
                "entities": ["sensor.other"],
            },
        ]
        api.automation_list = [
            self.automation(
                "any", {"trigger": "state", "entity_id": "sensor.zero_num"}
            ),
            self.automation(
                "off", {"trigger": "state", "entity_id": "sensor.zero_num"}, False
            ),
            self.automation(
                "purpose", {"trigger": "sensor.changed", "entity_id": "sensor.zero_num"}
            ),
            self.automation(
                "guarded",
                {
                    "trigger": "state",
                    "entity_id": "sensor.zero_num",
                    "not_from": ["unavailable", "unknown"],
                    "not_to": ["unavailable", "unknown"],
                },
            ),
            self.automation(
                "low",
                {
                    "trigger": "numeric_state",
                    "entity_id": "sensor.water_units_per_minute",
                    "below": 5,
                },
            ),
            self.automation(
                "high",
                {
                    "trigger": "numeric_state",
                    "entity_id": "sensor.water_units_per_minute",
                    "above": 5,
                },
            ),
            self.automation(
                "helper", {"platform": "state", "entity_id": "sensor.gap", "to": "3"}
            ),
            self.automation(
                "device",
                {
                    "trigger": "device",
                    "entity_id": "id-sensor.zero_num",
                    "type": "value",
                },
            ),
            self.automation(
                "node",
                {
                    "trigger": "template",
                    "value_template": "{{ states('sensor.temp_node') | float > 1 }}",
                },
            ),
        ]
        document = asyncio.run(engine.dry_run(api, list(self.IDS)))
        rows = [
            (row["automation"], row["entity"], row["cause"], row["fires_at"])
            for row in document["automations_that_can_start"]
        ]
        self.assertEqual(
            rows,
            [
                (
                    "automation.any",
                    "sensor.zero_num",
                    "convert",
                    ["away", "pending", "back"],
                ),
                (
                    "automation.low",
                    "sensor.water_units_per_minute",
                    "reload: template",
                    ["back"],
                ),
                (
                    "automation.helper",
                    "sensor.gap",
                    "helper Gap reads sensor.zero_num",
                    ["back"],
                ),
                ("automation.device", "sensor.zero_num", "convert", ["check"]),
                ("automation.node", "sensor.temp_node", "reload: filter", ["check"]),
            ],
        )
        summary = engine.summary(document)
        self.assertEqual(
            summary["automations_that_can_start"],
            document["automations_that_can_start"],
        )
        # A config entry's stored text can hold a secret, so no output holds any of it.
        self.assertNotIn("hidden-value", str(document))

    def test_each_source_with_no_entity_is_named(self) -> None:
        api = self.api
        api.found[0]["definition"]["state"] = (
            "{{ states('sensor.gone') | float(0) + states('sensor.water_units_per_hour') | float(0) }}"
        )
        api.states["sensor.gone"] = copy.deepcopy(RESTORED)
        document = asyncio.run(engine.dry_run(api, list(self.IDS)))
        zero, smooth = document["items"]
        self.assertEqual(zero["sources_without_entity"], ["sensor.gone"])
        # The first stage of a cascade reads the chain's source, which shows no state here.
        self.assertEqual(smooth["sources_without_entity"], ["sensor.temp_raw_node"])
        row = engine.summary(document)["entities"][0]
        self.assertEqual(row["sources_without_entity"], ["sensor.gone"])

    def test_a_dry_run_and_each_step_write_debug_records(self) -> None:
        api, ids = self.api, ["sensor.zero_num"]
        with self.assertLogs(engine._LOGGER, level="DEBUG") as logs:
            batch = self.dry(*ids)
            api.unload(*ids)
            asyncio.run(engine.convert(api, ids, batch))
        text = "\n".join(logs.output)
        self.assertIn(
            f"Dry run {batch}: sensor.zero_num ready, 0 automation trigger(s)", text
        )
        for step in engine.STEPS[2:]:
            self.assertIn(f"Convert sensor.zero_num: step {step} starts", text)
            self.assertIn(f"Convert sensor.zero_num: step {step} ok", text)

    def test_a_stop_writes_a_debug_record(self) -> None:
        api, ids = self.api, ["sensor.zero_num"]
        batch = self.dry(*ids)
        api.unload(*ids)
        api.refuse_move = True
        with self.assertLogs(engine._LOGGER, level="DEBUG") as logs:
            self.stop(engine.convert(api, ids, batch))
        self.assertIn(
            "Convert sensor.zero_num: step move stops: Home Assistant refused the call",
            "\n".join(logs.output),
        )

    def test_the_record_keeps_the_registry_id_and_a_move_that_changes_it_stops(
        self,
    ) -> None:
        api, ids = self.api, ["sensor.zero_num"]
        batch = self.dry(*ids)
        path = storage.record_path(api.config_dir, batch, "sensor.zero_num")
        api.unload(*ids)
        api.move_new_id = True
        text = self.stop(engine.convert(api, ids, batch))
        self.assertIn("Step move", text)
        self.assertIn("registry ID", text)
        self.assertEqual(
            storage.read_json(path)["registry"]["id"], "id-sensor.zero_num"
        )


class BatchCodeTest(EngineCase):
    """The checks of a batch code, before a convert changes anything."""

    IDS = ("sensor.zero_num",)

    def convert(self, batch: str | None, entity_ids: Any = None) -> str:
        ids = list(self.IDS if entity_ids is None else entity_ids)
        return self.stop(engine.convert(self.api, ids, batch))

    def test_each_wrong_code_stops_and_none_changes_home_assistant(self) -> None:
        api = self.api
        first = self.dry(*self.IDS)
        self.assertIn("needs the batch code", self.convert(None))
        self.assertIn("no dry run", self.convert("00000000"))
        self.assertIn("other entities", self.convert(first, ["sensor.temp_node"]))

        api.states["sensor.zero_num"]["state"] = "1.0"
        second = self.dry(*self.IDS)
        self.assertNotEqual(first, second)
        self.assertIn("newest dry run", self.convert(first))

        api.memory.clear()
        self.assertIn("newest dry run", self.convert(second))

        api.memory[("dry", frozenset(self.IDS))] = second
        api.version = "2000.1.0"
        self.assertIn("tested with", self.convert(second))
        api.version = mapping.TESTED_VERSION

        api.memory["running"] = True
        self.assertIn("in progress", self.convert(second))
        api.memory["running"] = False

        api.faults["Zero Reading"] = ["a fault"]
        self.assertIn("Remove each one from", self.convert(self.dry(*self.IDS)))

        self.assertEqual(api.made(), [])
        self.assertIn("sensor.zero_num", api.entries)


class ConvertTest(EngineCase):
    """The steps of a convert, with a stop and a continuation."""

    def test_one_entity_from_the_first_stop_to_the_last_step(self) -> None:
        api, ids = self.api, ["sensor.zero_num"]
        batch = self.dry(*ids)
        path = storage.record_path(api.config_dir, batch, "sensor.zero_num")

        text = self.stop(engine.convert(api, ids, batch))
        self.assertIn("still defines the entity at line 3", text)
        self.assertIn("Step precheck", text)
        self.assertEqual(api.made(), [])
        self.assertIn("sensor.zero_num", api.entries)
        self.assertFalse(path.exists())

        api.found = [e for e in api.found if e["unique_id"] != "zero_reading"]
        self.assertIn("still has a state", self.stop(engine.convert(api, ids, batch)))
        self.assertFalse(path.exists())

        api.states["sensor.zero_num"] = copy.deepcopy(RESTORED)
        api.attributes["Zero Reading"] = {
            "unit_of_measurement": "°C",
            "device_class": "humidity",
        }
        api.fixed_units.add("sensor.zero_num")
        text = self.stop(engine.convert(api, ids, batch))
        record = storage.read_json(path)
        self.assertIn("Step check", text)
        self.assertIn("unit_of_measurement", text)
        self.assertIn(str(path), text)
        self.assertEqual(record["failed"]["step"], "check")
        self.assertEqual(
            [record["steps"].get(step) for step in engine.STEPS],
            ["ok", "ok", "ok", "ok", "ok", None],
        )
        # The old registry entry stays until the helper exists, and then moves to it
        # (finding H3). The helper's own new entry goes, and no rename happens.
        entry_id = record["made"]["0"]["entry_id"]
        self.assertEqual(
            [
                e
                for e in api.log
                if e[0] in ("remove_entity", "create", "rename", "move", "reload")
            ],
            [
                ("create", "template", "Zero Reading", None),
                ("remove_entity", "sensor.zero_reading"),
                ("move", "sensor.zero_num", entry_id),
                ("reload", entry_id),
            ],
        )
        self.assertEqual(
            (
                api.entries["sensor.zero_num"]["platform"],
                api.entries["sensor.zero_num"]["unique_id"],
                api.entries["sensor.zero_num"]["config_entry_id"],
            ),
            ("template", entry_id, entry_id),
        )
        self.assertEqual(
            {
                key: api.entries["sensor.zero_num"][key]
                for key in ("name", "icon", "area_id", "labels", "options")
            },
            {
                "name": "My Zero",
                "icon": "mdi:percent",
                "area_id": "kitchen",
                "labels": ["a"],
                "options": {"sensor": {"display_precision": 1}},
            },
        )
        self.assertEqual(
            (
                record["yaml"]["definition"]["state"],
                record["yaml"]["file"],
                record["yaml"]["block"],
                record["registry"]["unique_id"],
                record["state"]["state"],
                record["statistics"],
            ),
            (
                "{{ 0.0 }}",
                "configuration.yaml",
                {},
                "zero_reading",
                "0.0",
                {"unit": "%"},
            ),
        )

        api.states["sensor.zero_num"]["attributes"]["unit_of_measurement"] = "%"
        result = asyncio.run(engine.convert(api, ids, batch))["converted"][0]
        self.assertEqual(result["steps"], dict.fromkeys(engine.STEPS, "ok"))
        self.assertEqual(result["helpers"], ["sensor.zero_num"])
        self.assertEqual(len(api.made()), 1)
        self.assertNotIn("failed", storage.read_json(path))

    def test_moved_entry_keeps_its_options_and_takes_the_helpers_load_options(
        self,
    ) -> None:
        # The old registry entry is no new entry to core, so the helper's options of a
        # first registration stay out, and the options that it writes at each add come in.
        api, ids = self.api, ["sensor.zero_num"]
        api.own_options["Zero Reading"] = {
            "sensor.private": {"suggested_unit_of_measurement": "%"},
            "sensor": {"suggested_display_precision": 2},
        }
        batch = self.dry(*ids)
        api.unload(*ids)
        result = asyncio.run(engine.convert(api, ids, batch))["converted"][0]
        self.assertEqual(result["steps"], dict.fromkeys(engine.STEPS, "ok"))
        self.assertEqual(
            api.entries["sensor.zero_num"]["options"],
            {"sensor": {"display_precision": 1, "suggested_display_precision": 2}},
        )

    def test_unit_that_home_assistant_converts_gets_the_display_unit_of_the_yaml_entity(
        self,
    ) -> None:
        api, ids = self.api, ["sensor.water_units_per_minute"]
        name = "Water Units Per Minute"
        api.attributes[name] = {
            "unit_of_measurement": "L/min",
            "device_class": "volume_flow_rate",
        }
        api.own_options[name] = {"sensor": {"suggested_display_precision": 2}}
        batch = self.dry(*ids)
        api.unload(*ids)
        result = asyncio.run(engine.convert(api, ids, batch))["converted"][0]
        self.assertEqual(result["steps"], dict.fromkeys(engine.STEPS, "ok"))
        self.assertEqual(
            api.entries[ids[0]]["options"],
            {
                "sensor": {
                    "suggested_display_precision": 2,
                    "unit_of_measurement": "gal/min",
                }
            },
        )
        self.assertEqual(
            api.states[ids[0]]["attributes"]["unit_of_measurement"], "gal/min"
        )
        (warning,) = result["warnings"]
        self.assertIn("showed the helper in L/min", warning)
        self.assertIn("the display unit gal/min", warning)

    def test_a_unit_that_the_plan_changes_is_the_unit_to_check(self) -> None:
        # Finding A7: the form takes gal/h for the YAML unit gal/hr, and core takes no
        # display unit gal/hr (fixed_units here), so a check against gal/hr failed.
        api, ids = self.api, ["sensor.water_units_per_hour"]
        api.fixed_units.add(ids[0])
        batch = self.dry(*ids)
        api.unload(*ids)
        result = asyncio.run(engine.convert(api, ids, batch))["converted"][0]
        self.assertEqual(result["steps"], dict.fromkeys(engine.STEPS, "ok"))
        self.assertEqual(
            api.states[ids[0]]["attributes"]["unit_of_measurement"], "gal/h"
        )

    def test_a_rename_after_the_dry_run_survives_the_convert(self) -> None:
        # Finding A12: the settings step wrote the dry run's registry snapshot back.
        api, ids = self.api, ["sensor.zero_num"]
        batch = self.dry(*ids)
        api.entries[ids[0]]["name"] = "Renamed After Plan"
        api.unload(*ids)
        result = asyncio.run(engine.convert(api, ids, batch))["converted"][0]
        self.assertEqual(result["steps"], dict.fromkeys(engine.STEPS, "ok"))
        self.assertEqual(api.entries[ids[0]]["name"], "Renamed After Plan")

    def test_a_helper_that_shows_no_unit_yet_gets_no_display_unit(self) -> None:
        # Finding A14: a state with no unit yet got an override that stayed after the
        # unit came by itself. The check stops, and a later call compares again.
        api, ids = self.api, ["sensor.water_units_per_minute"]
        name = "Water Units Per Minute"
        api.attributes[name] = {"device_class": "volume_flow_rate"}
        api.own_options[name] = {"sensor": {"suggested_display_precision": 2}}
        batch = self.dry(*ids)
        api.unload(*ids)
        text = self.stop(engine.convert(api, ids, batch))
        self.assertIn("Step check", text)
        self.assertIn("unit_of_measurement is None", text)
        self.assertEqual(
            api.entries[ids[0]]["options"],
            {"sensor": {"suggested_display_precision": 2}},
        )

    def test_unit_that_does_not_follow_the_display_unit_stops_the_entity(self) -> None:
        api, ids = self.api, ["sensor.water_units_per_minute"]
        name = "Water Units Per Minute"
        api.attributes[name] = {
            "unit_of_measurement": "L/min",
            "device_class": "volume_flow_rate",
        }
        api.own_options[name] = {"sensor": {"suggested_display_precision": 2}}
        api.fixed_units.add(ids[0])
        batch = self.dry(*ids)
        api.unload(*ids)
        text = self.stop(engine.convert(api, ids, batch))
        self.assertIn("Step check", text)
        self.assertIn(
            "unit_of_measurement is 'L/min', and the YAML entity had 'gal/min'", text
        )
        self.assertEqual(
            api.entries[ids[0]]["options"],
            {"sensor": {"suggested_display_precision": 2}},
        )

    def test_unit_that_the_yaml_entity_showed_is_the_unit_to_keep(self) -> None:
        # The YAML entity showed another unit than its definition holds, as a sensor
        # does whose unit Home Assistant converts. The helper shows the same unit.
        api, ids = self.api, ["sensor.zero_num"]
        api.states["sensor.zero_num"]["attributes"]["unit_of_measurement"] = "shown"
        api.attributes["Zero Reading"] = {
            "unit_of_measurement": "shown",
            "device_class": "humidity",
        }
        batch = self.dry(*ids)
        api.unload(*ids)
        result = asyncio.run(engine.convert(api, ids, batch))["converted"][0]
        self.assertEqual(result["steps"], dict.fromkeys(engine.STEPS, "ok"))
        self.assertEqual(result["warnings"], [])
        self.assertEqual(
            api.entries["sensor.zero_num"]["options"],
            {"sensor": {"display_precision": 1}},
        )

    def test_attribute_that_the_yaml_entity_did_not_show_is_a_warning_and_no_stop(
        self,
    ) -> None:
        # A sensor that takes its unit and its classes from its source can show none
        # of them when the plan runs, such as directly after its start.
        api, ids = self.api, ["sensor.zero_num"]
        api.attributes["Zero Reading"] = {
            "unit_of_measurement": "%",
            "device_class": "humidity",
            "state_class": "measurement",
        }
        batch = self.dry(*ids)
        api.unload(*ids)
        result = asyncio.run(engine.convert(api, ids, batch))["converted"][0]
        self.assertEqual(result["steps"], dict.fromkeys(engine.STEPS, "ok"))
        self.assertEqual(
            result["warnings"],
            [
                (
                    "the YAML entity showed no state_class at the plan, and the "
                    "helper has 'measurement'. The two are not compared"
                )
            ],
        )

    def test_option_domain_that_does_not_read_back_stops_the_entity(self) -> None:
        api, ids = self.api, ["sensor.zero_num"]
        api.lost_options.add("sensor")
        # The moved entry holds the old options already, so the helper's load changes
        # one, and the lost write leaves it changed.
        api.own_options["Zero Reading"] = {"sensor": {"display_precision": 3}}
        batch = self.dry(*ids)
        api.unload(*ids)
        text = self.stop(engine.convert(api, ids, batch))
        self.assertIn("Step settings", text)
        self.assertIn("these settings do not read back equal: options", text)

    def test_each_plan_has_its_own_batch_code(self) -> None:
        # Two plans for one entity with the same state in one Home Assistant run.
        # With one code for both, converting the second plan would find the first
        # plan's records.
        first = self.dry("sensor.zero_num")
        second = self.dry("sensor.zero_num")
        self.assertNotEqual(first, second)
        text = self.stop(engine.convert(self.api, ["sensor.zero_num"], first))
        self.assertIn("newest dry run", text)

    def test_entity_that_is_a_yaml_entity_again_converts_a_second_time(self) -> None:
        api, ids = self.api, ["sensor.zero_num"]
        batch = self.dry(*ids)
        api.unload(*ids)
        first = asyncio.run(engine.convert(api, ids, batch))["converted"][0]
        self.assertEqual(len(api.made()), 1)

        # The helper leaves, and the YAML definition comes back as it was.
        (entry_id,) = api.helpers
        asyncio.run(api.remove_entry(entry_id))
        fresh = self.fake()
        api.found = fresh.found
        api.entries[ids[0]] = fresh.entries[ids[0]]
        api.states[ids[0]] = fresh.states[ids[0]]

        again = self.dry(*ids)
        self.assertNotEqual(again, batch)
        api.unload(*ids)
        second = asyncio.run(engine.convert(api, ids, again))["converted"][0]
        self.assertEqual(len(api.made()), 2)
        self.assertEqual(second["steps"], dict.fromkeys(engine.STEPS, "ok"))
        self.assertNotEqual(second["record"], first["record"])
        self.assertIsNotNone(api.entries[ids[0]]["config_entry_id"])

    def test_record_of_a_converted_entity_whose_helper_is_gone_stops(self) -> None:
        api, ids = self.api, ["sensor.zero_num"]
        batch = self.dry(*ids)
        api.unload(*ids)
        asyncio.run(engine.convert(api, ids, batch))
        (entry_id,) = api.helpers
        asyncio.run(api.remove_entry(entry_id))
        text = self.stop(engine.convert(api, ids, batch))
        self.assertIn("its helper is not there", text)
        self.assertIn("Make a new plan", text)
        self.assertEqual(len(api.made()), 1)

    def test_stop_between_the_removal_and_the_move_continues_at_the_next_run(
        self,
    ) -> None:
        api, ids = self.api, ["sensor.zero_num"]
        batch = self.dry(*ids)
        api.unload(*ids)
        api.refuse_move = True
        text = self.stop(engine.convert(api, ids, batch))
        self.assertIn("Step move", text)
        # The helper's own new entry is gone, and the old one is as it was.
        self.assertNotIn("sensor.zero_reading", api.entries)
        entry = api.entries["sensor.zero_num"]
        self.assertEqual(
            (entry["platform"], entry["config_entry_id"]), ("template", None)
        )

        api.refuse_move = False
        result = asyncio.run(engine.convert(api, ids, batch))["converted"][0]
        self.assertEqual(result["steps"], dict.fromkeys(engine.STEPS, "ok"))
        self.assertEqual(result["helpers"], ["sensor.zero_num"])
        self.assertEqual(len(api.made()), 1)
        self.assertEqual(api.state("sensor.zero_num")["state"], "1")

    def test_old_registry_entry_that_changed_after_the_record_stops_the_move(
        self,
    ) -> None:
        api, ids = self.api, ["sensor.zero_num"]
        batch = self.dry(*ids)
        api.unload(*ids)
        api.entries["sensor.zero_num"]["platform"] = "other"
        text = self.stop(engine.convert(api, ids, batch))
        self.assertIn("Step move", text)
        self.assertIn("changed after the record", text)
        self.assertNotIn("move", [e[0] for e in api.log])
        self.assertEqual(api.entries["sensor.zero_num"]["unique_id"], "zero_reading")

    def test_flow_that_makes_no_entry_stops_the_batch_at_that_entity(self) -> None:
        api = self.api
        ids = ["sensor.water_units_per_minute", "sensor.problem_codes"]
        batch = self.dry(*ids)
        api.unload(*ids)
        api.broken.add("Problem codes")

        text = self.stop(engine.convert(api, ids, batch))
        self.assertIn("Entity sensor.problem_codes", text)
        self.assertIn("Step make", text)
        self.assertIn("already_configured", text)
        self.assertEqual(api.made(), [("template", "Water Units Per Minute", None)])
        # The old registry entry stays as it was, so a stop in the flow loses nothing
        # (finding H3).
        entry = api.entries["sensor.problem_codes"]
        self.assertEqual(
            (entry["platform"], entry["unique_id"], entry["config_entry_id"]),
            ("template", "codes", None),
        )

        api.broken.clear()
        results = asyncio.run(engine.convert(api, ids, batch))["converted"]
        self.assertEqual([r["steps"]["check"] for r in results], ["ok", "ok"])
        self.assertEqual(
            [name for _, name, _ in api.made()],
            ["Water Units Per Minute", "Problem codes"],
        )
        self.assertEqual(
            api.states["sensor.water_units_per_minute"]["attributes"],
            {"device_class": "volume_flow_rate", "unit_of_measurement": "gal/min"},
        )
        self.assertEqual(api.entries["sensor.problem_codes"]["icon"], "mdi:car-wrench")
        self.assertEqual(
            results[1]["warnings"],
            ["the dry run saw no state, so the unit and the classes are not compared"],
        )


class CascadeTest(EngineCase):
    """The proof of a filter cascade, and its convert."""

    def test_a_filter_sensor_with_a_unit_converts(self) -> None:
        # A unit with no flow unit, and a form with no unit field, made the check
        # raise KeyError. The copy from the main instance showed it (T0305 A117).
        api = self.api
        api.states["sensor.temp_node"] = {
            "state": "21.5",
            "attributes": {"unit_of_measurement": "°C"},
        }
        api.attributes["Temp - Node"] = {"unit_of_measurement": "°C"}
        api.shown_states["Temp - Node"] = "21.5"
        batch = self.dry("sensor.temp_node")
        asyncio.run(engine.proof(api, ["sensor.temp_node"], batch))
        api.unload("sensor.temp_node")
        result = asyncio.run(
            engine.convert(api, ["sensor.temp_node"], batch, timeout=2)
        )["converted"][0]
        self.assertEqual(result["steps"]["check"], "ok")

    def test_a_proof_whose_rename_fails_keeps_its_helper_in_the_stages(self) -> None:
        # Finding A16: the stage was saved only after the rename, so a failed rename
        # left a helper that no stage named, and the next proof made a second one.
        api = self.api
        batch = self.dry("sensor.temp_node")
        api.states["sensor.temp_node_proof"] = {"state": "1", "attributes": {}}
        with self.assertRaises((engine.Stop, engine.ApiError)):
            asyncio.run(engine.proof(api, ["sensor.temp_node"], batch))
        self.assertEqual(len(api.made()), 3)
        del api.states["sensor.temp_node_proof"]
        rows = asyncio.run(engine.proof(api, ["sensor.temp_node"], batch))["proof"]
        self.assertEqual(
            rows, [{"entity_id": "sensor.temp_node", "proof": "sensor.temp_node_proof"}]
        )
        self.assertEqual(len(api.made()), 3)

    def test_proof_then_convert_of_two_sensors_that_share_two_stages(self) -> None:
        api = self.api
        batch = self.dry("sensor.temp_node")
        rows = asyncio.run(engine.proof(api, ["sensor.temp_node"], batch))["proof"]
        self.assertEqual(
            rows, [{"entity_id": "sensor.temp_node", "proof": "sensor.temp_node_proof"}]
        )
        self.assertEqual(
            api.made(),
            [
                ("filter", "Temp - Node - outlier", "sensor.temp_raw_node"),
                ("filter", "Temp - Node - lowpass", "sensor.temp_node_outlier"),
                ("filter", "Temp - Node proof", "sensor.temp_node_lowpass"),
            ],
        )
        self.assertIn("sensor.temp_node", api.entries)

        again = asyncio.run(engine.proof(api, ["sensor.temp_node"], batch))["proof"]
        self.assertEqual(again, rows)
        self.assertEqual(len(api.made()), 3)

        zero = self.dry("sensor.zero_num")
        text = self.stop(engine.proof(api, ["sensor.zero_num"], zero))
        self.assertIn("filter sensors only", text)

        api.unload("sensor.temp_node")
        result = asyncio.run(
            engine.convert(api, ["sensor.temp_node"], batch, timeout=2)
        )
        converted = result["converted"][0]
        last = next(
            key for key, held in api.helpers.items() if held == "sensor.temp_node"
        )
        self.assertEqual(
            [e for e in api.log if e[0] in ("remove_entry", "remove_entity", "move")],
            [
                ("remove_entry", "sensor.temp_node_proof"),
                ("remove_entity", "sensor.temp_node_2"),
                ("move", "sensor.temp_node", last),
            ],
        )
        self.assertEqual(
            api.made()[3:], [("filter", "Temp - Node", "sensor.temp_node_lowpass")]
        )
        self.assertEqual(
            converted["helpers"],
            [
                "sensor.temp_node_outlier",
                "sensor.temp_node_lowpass",
                "sensor.temp_node",
            ],
        )
        self.assertNotIn("sensor.temp_node_proof", api.entries)
        self.assertEqual(converted["steps"]["check"], "ok")
        self.assertEqual(len(converted["warnings"]), 1)
        self.assertIn("stay unknown", converted["warnings"][0])
        self.assertEqual(
            sorted(
                made["entity_id"]
                for made in storage.read_stages(api.config_dir).values()
            ),
            ["sensor.temp_node_lowpass", "sensor.temp_node_outlier"],
        )

        batch = self.dry("sensor.temp_node_smooth")
        api.unload("sensor.temp_node_smooth")
        result = asyncio.run(
            engine.convert(api, ["sensor.temp_node_smooth"], batch, timeout=1)
        )
        self.assertEqual(
            api.made()[4:],
            [("filter", "Temp - Node Smooth", "sensor.temp_node_lowpass")],
        )
        self.assertEqual(
            result["converted"][0]["helpers"],
            [
                "sensor.temp_node_outlier",
                "sensor.temp_node_lowpass",
                "sensor.temp_node_smooth",
            ],
        )


if __name__ == "__main__":
    unittest.main()
