"""A whole conversion on a test instance of Home Assistant.

The test puts a package of YAML entities on the instance and plans their conversion.
It makes the filter sensor's proof helpers, removes the package, and converts. It
then compares each helper with its YAML entity through Home Assistant's interfaces.
At its end it deletes each helper that it made.

The command in CONFIG_TOOLS_TEST_PACKAGE, which client.py describes, changes the YAML
files. Home Assistant must not restart between the plan and the conversion, so the
test reloads the YAML domains, as the UI's YAML page does.
"""

from __future__ import annotations

from pathlib import Path
import threading
import time
from types import TracebackType
from typing import Any, ClassVar, Self
import unittest

from client import Instance, ToolReply, from_environment, put_package, remove_package

PLAN = "config_tools__plan_conversion"
PROVE = "config_tools__prove_conversion"
CONVERT = "config_tools__convert_entities"

PACKAGE = "config_tools_conversion"
FILE = Path(__file__).parent / "fixtures" / "config_tools_conversion.yaml"
# The domains whose YAML entities the package holds. Each one has a reload action.
YAML_DOMAINS: tuple[str, ...] = ("template", "filter", "history_stats", "statistics")
TITLE = "Config Tools Conversion"
UNIQUE_ID = "config_tools_conversion_"
SOURCE = "sensor.config_tools_conversion_source"
SOURCE_ATTRIBUTES: dict[str, str] = {
    "unit_of_measurement": "°C",
    "device_class": "temperature",
    "state_class": "measurement",
}
CONSTANT = "sensor.config_tools_conversion_constant"
ICON = "sensor.config_tools_conversion_icon"
# The entity ID that the test gives the sensor Icon before the plan.
MOVED = "sensor.config_tools_conversion_moved"
FLOW = "sensor.config_tools_conversion_flow"
DELAYED = "binary_sensor.config_tools_conversion_delayed"
FILTERED = "sensor.config_tools_conversion_filtered"
HISTORY = "sensor.config_tools_conversion_history"
STATISTICS = "sensor.config_tools_conversion_statistics"
# The batch's entity IDs in order, each with its helper's domain.
BATCH: dict[str, str] = {
    CONSTANT: "template",
    MOVED: "template",
    FLOW: "template",
    DELAYED: "template",
    FILTERED: "filter",
    HISTORY: "history_stats",
    STATISTICS: "statistics",
}
STEPS: tuple[str, ...] = (
    "precheck",
    "record",
    "make",
    "move",
    "settings",
    "check",
)
NEW_NAME = "Conversion Renamed"
NEW_ICON = "mdi:test-tube"


class Source:
    """Write a new state to the source entity two times a second, until the block ends.

    A filter helper and a statistics helper give their first state only after a change
    of their source.
    """

    def __init__(self, instance: Instance) -> None:
        self.instance = instance
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self.fault: Exception | None = None

    def write(self, step: int) -> None:
        """Write one value from 20.0 to 20.9, which the outlier filter lets pass."""
        self.instance.set_state(
            SOURCE, f"{20 + (step % 10) / 10:.1f}", SOURCE_ATTRIBUTES
        )

    def _run(self) -> None:
        step = 0
        while not self._stop.wait(0.5):
            step += 1
            try:
                self.write(step)
            except Exception as error:  # noqa: BLE001  The block's end raises it again.
                self.fault = error
                return

    def __enter__(self) -> Self:
        self.write(0)
        self._thread.start()
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self._stop.set()
        self._thread.join(timeout=30)
        if self.fault is not None and error is None:
            raise self.fault


class ConversionTest(unittest.TestCase):
    """The test runs against the instance that the environment names."""

    instance: ClassVar[Instance]

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()

    def helpers(self) -> dict[str, list[str]]:
        """Return the titles of this test's helpers, for each domain of a helper."""
        return {
            domain: sorted(
                entry["title"]
                for entry in self.instance.entries(domain)
                if entry["title"].startswith(TITLE)
            )
            for domain in YAML_DOMAINS
        }

    def registry(self) -> dict[str, dict[str, Any]]:
        """Return the registry entries of this test's entities, by their entity IDs."""
        return {
            entry["entity_id"]: entry
            for entry in self.instance.registry_entities()
            if entry["entity_id"].split(".")[1].startswith(UNIQUE_ID)
        }

    def clean(self) -> None:
        """Take each thing of this test off the instance."""
        remove_package(PACKAGE)
        self.instance.reload_yaml(*YAML_DOMAINS)
        for domain in YAML_DOMAINS:
            for entry in self.instance.entries(domain):
                if entry["title"].startswith(TITLE):
                    self.instance.delete_entry(entry["entry_id"])
        for entity_id in self.registry():
            self.instance.remove_registry_entry(entity_id)
        self.instance.delete_state(SOURCE)

    def run_tool(self, name: str, arguments: dict[str, Any]) -> ToolReply:
        """Call a tool that starts a run, until the run ends."""
        for _attempt in range(10):
            reply = self.instance.call_tool(name, arguments)
            if reply.error or not reply.data.get("running"):
                return reply
        self.fail(f"The run of {name} did not end in 10 calls")

    def wait_for(self, entity_id: str, wanted: str) -> dict[str, Any]:
        """Wait until an entity has this state, and return the state with its attributes."""
        state: dict[str, Any] | None = None
        for _attempt in range(60):
            state = self.instance.state(entity_id)
            if state is not None and state["state"] == wanted:
                return state
            time.sleep(0.5)
        self.fail(f"After 30 s, {entity_id} has the state {state}, and not {wanted!r}")

    def wait_for_number(
        self, entity_id: str, unit: str | None = None
    ) -> dict[str, Any]:
        """Wait until the state of an entity is a number, and return the state.

        With a unit, the state must also show that unit. A sensor that takes its unit
        from its source shows a number with no unit for a moment after its start.
        """
        state: dict[str, Any] | None = None
        for _attempt in range(60):
            state = self.instance.state(entity_id)
            try:
                float(state["state"] if state else "")
            except ValueError:
                time.sleep(0.5)
                continue
            assert state is not None
            if unit is None or state["attributes"].get("unit_of_measurement") == unit:
                return state
            time.sleep(0.5)
        self.fail(
            f"After 30 s, {entity_id} has the state {state}, and the test waits for a "
            f"number with the unit {unit}"
        )

    def test_conversion_of_a_batch_keeps_each_entity_id_and_its_settings(self) -> None:
        self.clean()
        self.addCleanup(self.clean)
        # The history query takes the instance's clock, because the test machine's
        # clock can differ from it.
        started = self.instance.now()
        # The constant sensor holds 21.5 °C, which an instance with US customary
        # units shows in °F.
        shown = self.instance.shown_temperature(21.5)

        # The YAML entities, with settings that a person made in the UI.
        put_package(PACKAGE, FILE)
        with Source(self.instance):
            self.instance.reload_yaml(*YAML_DOMAINS)
            self.wait_for(CONSTANT, shown)
            self.wait_for(DELAYED, "on")
            self.wait_for_number(HISTORY)
            unit = SOURCE_ATTRIBUTES["unit_of_measurement"]
            before_filtered = self.wait_for_number(FILTERED, unit)
            before_statistics = self.wait_for_number(STATISTICS, unit)
        self.instance.update_registry(CONSTANT, name=NEW_NAME, icon=NEW_ICON)
        # Home Assistant gives a registry entry that comes back the entity ID that it
        # had at its removal. So after an earlier run of this test, the sensor has
        # the new entity ID from its start.
        if ICON in self.registry():
            self.instance.update_registry(ICON, new_entity_id=MOVED)
        self.wait_for(MOVED, "1")
        yaml_entries = self.registry()
        self.assertEqual(sorted(yaml_entries), sorted(BATCH))
        for entity_id, entry in yaml_entries.items():
            self.assertIsNone(entry["config_entry_id"], entity_id)
        registry_ids = {
            entity_id: entry["id"] for entity_id, entry in yaml_entries.items()
        }

        # The plan.
        plan = self.instance.call_tool(
            PLAN,
            {"entity_ids": list(BATCH), "accept_losses": {MOVED: ["icon template"]}},
        )
        self.assertFalse(plan.error, plan.data)
        rows = {row["entity_id"]: row for row in plan.data["entities"]}
        for entity_id in BATCH:
            self.assertEqual(rows[entity_id]["status"], "ready", rows[entity_id])
        self.assertEqual(
            (rows[MOVED]["entity_id_from_name"], rows[MOVED]["needs_rename"]),
            (ICON, True),
        )
        self.assertEqual(rows[MOVED]["lost"], ["icon template"])
        first_name, last_name = (
            helper.removeprefix("filter: ") for helper in rows[FILTERED]["helpers"]
        )
        batch = plan.data["batch"]

        # The filter sensor's proof, beside the YAML sensor.
        proof = self.run_tool(PROVE, {"entity_ids": [FILTERED], "batch": batch})
        self.assertIn("of other entities", proof.data["error"])
        filter_plan = self.instance.call_tool(PLAN, {"entity_ids": [FILTERED]})
        proof = self.run_tool(
            PROVE, {"entity_ids": [FILTERED], "batch": filter_plan.data["batch"]}
        )
        self.assertFalse(proof.error, proof.data)
        self.assertEqual(
            self.helpers()["filter"], sorted([first_name, last_name + " proof"])
        )

        # The YAML definitions leave their file, and Home Assistant does not restart.
        # Home Assistant keeps the registry entry of an entity that a reload removed,
        # and shows the entity as unavailable and restored.
        remove_package(PACKAGE)
        self.instance.reload_yaml(*YAML_DOMAINS)
        for entity_id in BATCH:
            gone = self.wait_for(entity_id, "unavailable")
            self.assertIs(gone["attributes"].get("restored"), True, entity_id)
        left = self.registry()
        self.assertIn(FILTERED + "_proof", left)
        self.assertEqual(
            sorted(
                entity_id
                for entity_id, entry in left.items()
                if entry["config_entry_id"] is None
            ),
            sorted(BATCH),
        )

        # The conversion. The whole batch's plan is older than the filter sensor's
        # own plan, and it is still the batch's newest plan.
        arguments = {"entity_ids": list(BATCH), "batch": batch, "timeout": 60}
        with Source(self.instance):
            reply = self.run_tool(CONVERT, arguments)
        self.assertFalse(reply.error, reply.data)
        results = {row["entity_id"]: row for row in reply.data["converted"]}
        self.assertEqual(list(results), list(BATCH))
        for entity_id, row in results.items():
            with self.subTest(entity_id=entity_id):
                self.assertEqual(row["steps"], dict.fromkeys(STEPS, "ok"))
                self.assertEqual(row["helpers"][-1], entity_id)
                if entity_id != FLOW:
                    self.assertEqual(row["warnings"], [])
                    continue
                # An instance with metric units shows the flow helper in L/min. The
                # converter then gives it the YAML entity's display unit.
                self.assertLessEqual(len(row["warnings"]), 1)
                for warning in row["warnings"]:
                    self.assertIn("the display unit gal/min", warning)

        # Each entity ID now belongs to a helper, with the YAML entity's settings.
        entries = self.registry()
        self.assertEqual(
            sorted(entries), sorted([*BATCH, results[FILTERED]["helpers"][0]])
        )
        for entity_id, domain in BATCH.items():
            with self.subTest(entity_id=entity_id):
                entry = entries[entity_id]
                self.assertEqual(entry["platform"], domain)
                self.assertIsNotNone(entry["config_entry_id"])
                # The YAML entity's registry entry moved to the helper (finding H3).
                self.assertEqual(entry["id"], registry_ids[entity_id])
        self.assertEqual(
            (entries[CONSTANT]["name"], entries[CONSTANT]["icon"]), (NEW_NAME, NEW_ICON)
        )
        self.assertEqual(
            self.helpers(),
            {
                "template": sorted(
                    f"{TITLE} {name}"
                    for name in ("Constant", "Icon", "Flow", "Delayed")
                ),
                "filter": sorted([first_name, last_name]),
                "history_stats": [f"{TITLE} History"],
                "statistics": [f"{TITLE} Statistics"],
            },
        )

        # The helpers' states.
        constant = self.wait_for(CONSTANT, shown)
        self.assertEqual(
            {key: constant["attributes"].get(key) for key in SOURCE_ATTRIBUTES},
            {
                **SOURCE_ATTRIBUTES,
                "unit_of_measurement": self.instance.temperature_unit(),
            },
        )
        self.assertEqual(constant["attributes"]["friendly_name"], NEW_NAME)
        flow = self.wait_for(FLOW, "2")
        self.assertEqual(
            (
                flow["attributes"]["device_class"],
                flow["attributes"]["unit_of_measurement"],
            ),
            ("volume_flow_rate", "gal/min"),
        )
        self.wait_for(MOVED, "1")
        self.wait_for(DELAYED, "on")
        self.wait_for_number(HISTORY)
        with Source(self.instance):
            filtered = self.wait_for_number(FILTERED, unit)
            statistics = self.wait_for_number(STATISTICS, unit)
        first = results[FILTERED]["helpers"][0]
        self.assertEqual(filtered["attributes"]["entity_id"], first)
        first_state = self.instance.state(first)
        assert first_state is not None
        self.assertEqual(first_state["attributes"]["entity_id"], SOURCE)
        for now, before in (
            (filtered, before_filtered),
            (statistics, before_statistics),
        ):
            for key in SOURCE_ATTRIBUTES:
                self.assertEqual(
                    now["attributes"].get(key), before["attributes"].get(key)
                )

        # The recorder holds the YAML entity's states and the helper's states under one
        # entity ID: the YAML entity's value, then unavailable from the reload, then
        # the helper's value. The recorder writes its rows some seconds after a change.
        values: list[str] = []
        for _attempt in range(30):
            recorded = self.instance.history(CONSTANT, started)
            values = [row["state"] for row in recorded]
            if "unavailable" in values and values[-1] == shown:
                break
            time.sleep(1)
        self.assertIn("unavailable", values)
        self.assertIn(shown, values[: values.index("unavailable")])
        self.assertEqual(values[-1], shown)

        # A second call with the same batch code changes nothing, and a new plan
        # finds no YAML entity.
        made = self.helpers()
        again = self.run_tool(CONVERT, arguments)
        self.assertFalse(again.error, again.data)
        for first_row, second_row in zip(
            reply.data["converted"], again.data["converted"], strict=True
        ):
            self.assertEqual(second_row, {**first_row, "warnings": []})
        self.assertEqual(self.helpers(), made)
        after = self.instance.call_tool(PLAN, {"entity_ids": list(BATCH)})
        for row in after.data["entities"]:
            self.assertEqual(row["status"], "refused", row)
            self.assertIn("belongs to a config entry", row["reason"])


if __name__ == "__main__":
    unittest.main()
