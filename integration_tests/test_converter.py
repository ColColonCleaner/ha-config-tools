"""The converter's three tools on a test instance of Home Assistant.

The first class needs no YAML entity on the instance. The second class needs the
fixture package in the folder fixtures, which CONTRIBUTING.md describes. It plans each
fixture entity against the instance's helper forms, makes the filter sensor's proof
helpers and removes them, and proves that a conversion stops while a YAML file still
defines its entity. No test here converts an entity, because a conversion needs a
change to a YAML file between its two calls.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar
import unittest

from client import Instance, ToolReply, from_environment

LIST = "config_tools__list_yaml_entities"
PLAN = "config_tools__plan_conversion"
PROVE = "config_tools__prove_conversion"
CONVERT = "config_tools__convert_entities"
NO_ENTITY = "sensor.config_tools_test_no_such_entity"

FIXTURE_FILE = Path(__file__).parent / "fixtures" / "config_tools_test.yaml"
FIXTURE_PACKAGE = "packages/config_tools_test.yaml"
# The fixture file's first sensor's state.
FIXTURE_VERSION = "1"
VERSION = "sensor.config_tools_test_fixture_version"
CONSTANT = "sensor.config_tools_test_constant"
ICON = "sensor.config_tools_test_icon"
FLOW = "sensor.config_tools_test_flow"
MISMATCH = "sensor.config_tools_test_mismatch"
DELAYED = "binary_sensor.config_tools_test_delayed"
TRIGGERED = "sensor.config_tools_test_triggered"
FILTERED = "sensor.config_tools_test_filtered"
HISTORY = "sensor.config_tools_test_history"
STATISTICS = "sensor.config_tools_test_statistics"
# For each fixture entity: its plan's helpers. No helper is a refusal.
HELPERS: dict[str, list[str]] = {
    VERSION: ["template: Config Tools Test Fixture Version"],
    CONSTANT: ["template: Config Tools Test Constant"],
    ICON: [],
    FLOW: ["template: Config Tools Test Flow"],
    MISMATCH: [],
    DELAYED: ["template: Config Tools Test Delayed"],
    TRIGGERED: [],
    FILTERED: [
        "filter: Config Tools Test Filtered - outlier",
        "filter: Config Tools Test Filtered",
    ],
    HISTORY: ["history_stats: Config Tools Test History"],
    STATISTICS: ["statistics: Config Tools Test Statistics"],
}
REASONS: dict[str, str] = {
    ICON: "the form has no field for: icon template",
    MISMATCH: "the form refuses the values: 'gal' is not a valid unit",
    TRIGGERED: "the entity is trigger-based",
}
HELPER_DOMAINS: tuple[str, ...] = ("template", "filter", "history_stats", "statistics")
TEST_TITLE = "Config Tools Test"


class ConverterCase(unittest.TestCase):
    """Each test runs against the instance that the environment names."""

    instance: ClassVar[Instance]

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()

    def plan(self, *entity_ids: str, **more: Any) -> ToolReply:
        return self.instance.call_tool(PLAN, {"entity_ids": list(entity_ids), **more})

    def run_tool(self, name: str, arguments: dict[str, Any]) -> ToolReply:
        """Call a tool that starts a run, until the run ends."""
        for _attempt in range(10):
            reply = self.instance.call_tool(name, arguments)
            if reply.error or not reply.data.get("running"):
                return reply
        self.fail(f"The run of {name} did not end in 10 calls")

    def helpers(self) -> dict[str, list[str]]:
        """Return the helper titles in each converter domain."""
        return {
            domain: sorted(entry["title"] for entry in self.instance.entries(domain))
            for domain in HELPER_DOMAINS
        }


class ConverterTest(ConverterCase):
    """The tools on an instance with no YAML test entity."""

    def test_three_tools_are_in_the_set_and_none_says_that_it_only_reads(self) -> None:
        tools = self.instance.tools()
        for name in (PLAN, PROVE, CONVERT):
            self.assertIn(name, tools)
            self.assertIs(tools[name]["annotations"]["readOnlyHint"], False, name)
        self.assertIs(tools[PLAN]["annotations"]["destructiveHint"], False)
        self.assertIs(tools[PROVE]["annotations"]["destructiveHint"], False)
        self.assertIs(tools[CONVERT]["annotations"]["destructiveHint"], True)
        self.assertEqual(tools[PLAN]["inputSchema"]["required"], ["entity_ids"])
        self.assertEqual(
            sorted(tools[CONVERT]["inputSchema"]["required"]), ["batch", "entity_ids"]
        )
        self.assertEqual(
            tools[PLAN]["inputSchema"]["properties"]["entity_ids"]["type"], "array"
        )
        self.assertNotIn(PLAN, self.instance.tools("/api/mcp/assist"))
        self.assertIs(tools[LIST]["annotations"]["readOnlyHint"], True)

    def test_plan_refuses_an_entity_of_a_config_entry_with_the_reason(self) -> None:
        of_an_entry = next(
            entry["entity_id"]
            for entry in self.instance.registry_entities()
            if entry.get("config_entry_id")
        )
        reply = self.plan(of_an_entry)
        self.assertFalse(reply.error, reply.data)
        self.assertRegex(reply.data["batch"], r"^[0-9a-f]{8}$")
        row = reply.data["entities"][0]
        self.assertEqual((row["entity_id"], row["status"]), (of_an_entry, "refused"))
        self.assertIn("belongs to a config entry", row["reason"])
        self.assertEqual(row["helpers"], [])
        version = self.instance.wait_until_running()
        self.assertEqual(reply.data["home_assistant"], version)

    def test_plan_refuses_an_entity_that_nothing_defines(self) -> None:
        reply = self.plan(NO_ENTITY)
        self.assertFalse(reply.error, reply.data)
        row = reply.data["entities"][0]
        self.assertEqual(row["status"], "refused")
        self.assertIn("no YAML file defines", row["reason"])

    def test_batch_of_eleven_entities_is_refused(self) -> None:
        many = [f"sensor.config_tools_test_{number}" for number in range(11)]
        reply = self.plan(*many)
        self.assertTrue(reply.error)

    def test_convert_and_proof_with_an_unknown_batch_code_change_nothing(self) -> None:
        before = self.helpers()
        for name in (CONVERT, PROVE):
            reply = self.run_tool(
                name, {"entity_ids": [NO_ENTITY], "batch": "00000000"}
            )
            self.assertTrue(reply.error, name)
            self.assertIn("no dry run has the batch code", reply.data["error"])
        self.assertEqual(self.helpers(), before)

    def test_convert_of_a_refused_plan_stops(self) -> None:
        batch = self.plan(NO_ENTITY).data["batch"]
        reply = self.run_tool(CONVERT, {"entity_ids": [NO_ENTITY], "batch": batch})
        self.assertTrue(reply.error)
        self.assertIn("the dry run refused", reply.data["error"])


class FixtureTest(ConverterCase):
    """The tools on the fixture package's YAML entities."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        state = cls.instance.state(VERSION)
        found = None if state is None else state["state"]
        if found != FIXTURE_VERSION:
            raise RuntimeError(
                f"The test instance holds the fixture package at the version {found}, "
                f"and these tests need the version {FIXTURE_VERSION}. CONTRIBUTING.md "
                f"says how to put {FIXTURE_FILE.name} on the instance."
            )

    def remove_test_helpers(self) -> None:
        """Delete each helper in the converter's domains that a test made."""
        for domain in HELPER_DOMAINS:
            for entry in self.instance.entries(domain):
                if entry["title"].startswith(TEST_TITLE):
                    self.instance.delete_entry(entry["entry_id"])

    def yaml_entry(self, entity_id: str) -> dict[str, Any]:
        """Return the registry entry of an entity ID."""
        return next(
            entry
            for entry in self.instance.registry_entities()
            if entry["entity_id"] == entity_id
        )

    def test_plan_gives_the_helpers_of_each_entity_or_the_reason(self) -> None:
        before = self.helpers()
        reply = self.plan(*HELPERS)
        self.assertFalse(reply.error, reply.data)
        rows = {row["entity_id"]: row for row in reply.data["entities"]}
        self.assertEqual(list(rows), list(HELPERS))
        for entity_id, helpers in HELPERS.items():
            row = rows[entity_id]
            with self.subTest(entity_id=entity_id):
                self.assertEqual(row["helpers"], helpers)
                if helpers:
                    self.assertEqual((row["status"], row["reason"]), ("ready", None))
                    self.assertEqual(row["entity_id_from_name"], entity_id)
                    self.assertIs(row["needs_rename"], False)
                else:
                    self.assertEqual(row["status"], "refused")
                    self.assertIn(REASONS[entity_id], row["reason"])
        self.assertIn("volume_flow_rate", " ".join(rows[FLOW]["notes"]))
        self.assertEqual(self.helpers(), before)

    def test_plan_names_an_automation_that_the_bounce_can_start(self) -> None:
        key = "config_tools_test_bounce"
        self.addCleanup(self.instance.delete_automation_if_present, key)
        guard = ["unavailable", "unknown"]
        config = {
            "alias": "Config Tools test bounce",
            "description": "An integration test of ha-config-tools made this automation.",
            "mode": "single",
            "triggers": [
                {"trigger": "state", "entity_id": CONSTANT},
                {
                    "trigger": "state",
                    "entity_id": CONSTANT,
                    "not_from": guard,
                    "not_to": guard,
                },
            ],
            "conditions": [],
            "actions": [{"delay": {"seconds": 1}}],
        }
        status, body = self.instance.request(
            "POST", self.instance.editor("automation", key), config
        )
        self.assertEqual((status, body), (200, {"result": "ok"}))
        automation = self.instance.automation_entity(key)
        reply = self.plan(CONSTANT)
        self.assertFalse(reply.error, reply.data)
        rows = [
            (row["entity"], row["cause"], row["trigger"], row["fires_at"])
            for row in reply.data["automations_that_can_start"]
            if row["automation"] == automation
        ]
        self.assertEqual(
            rows, [(CONSTANT, "convert", "state", ["away", "pending", "back"])]
        )
        self.assertEqual(reply.data["entities"][0]["sources_without_entity"], [])

    def test_list_holds_each_entity_of_the_fixture_with_its_place(self) -> None:
        reply = self.instance.call_tool(LIST, {})
        self.assertFalse(reply.error, reply.data)
        rows = {row["entity_id"]: row for row in reply.data["entities"]}
        lines = FIXTURE_FILE.read_text(encoding="utf-8").splitlines()
        for entity_id in HELPERS:
            with self.subTest(entity_id=entity_id):
                file, _colon, number = rows[entity_id]["defined_at"].rpartition(":")
                self.assertEqual(file, FIXTURE_PACKAGE)
                start = int(number) - 1
                unique_id = "unique_id: " + entity_id.split(".")[1]
                self.assertIn(
                    unique_id, [line.strip() for line in lines[start : start + 3]]
                )
        self.assertIs(rows[TRIGGERED]["has_trigger"], True)
        self.assertIs(rows[CONSTANT]["has_trigger"], False)
        self.assertEqual(
            (rows[FILTERED]["kind"], rows[HISTORY]["kind"], rows[STATISTICS]["kind"]),
            ("filter", "history_stats", "statistics"),
        )
        counts = reply.data["counts"]
        self.assertEqual(sum(counts.values()), len(reply.data["entities"]))
        self.assertGreaterEqual(counts["template"], 7)
        self.assertGreaterEqual(reply.data["with_a_trigger"], 1)
        # No row holds a part of a definition, such as a state template.
        self.assertNotIn("{{", repr(reply.data))

    def test_all_kinds_counts_each_yaml_only_definition_of_the_fixture(self) -> None:
        reply = self.instance.call_tool(LIST, {"all_kinds": True})
        self.assertFalse(reply.error, reply.data)
        definitions = reply.data["definitions"]
        counts = reply.data["definition_counts"]
        self.assertEqual(sum(counts.values()), reply.data["definition_total"])
        self.assertEqual(len(definitions), reply.data["definition_total"])
        from_fixture = [row for row in definitions if row["file"] == FIXTURE_PACKAGE]
        kinds = {row["kind"] for row in from_fixture}
        self.assertIn("sensor/filter", kinds)
        self.assertIn("sensor/history_stats", kinds)
        self.assertIn("sensor/statistics", kinds)
        self.assertTrue(any(kind.startswith("template") for kind in kinds))
        self.assertTrue(all(row["line"] > 0 for row in from_fixture))
        self.assertNotIn("{{", repr(reply.data))

    def test_plan_names_the_file_and_the_line_of_each_definition(self) -> None:
        lines = FIXTURE_FILE.read_text(encoding="utf-8").splitlines()
        reply = self.plan(*HELPERS)
        for row in reply.data["entities"]:
            with self.subTest(entity_id=row["entity_id"]):
                file, _colon, number = row["defined_at"].rpartition(":")
                self.assertEqual(file, FIXTURE_PACKAGE)
                start = int(number) - 1
                self.assertTrue(lines[start].lstrip().startswith("- "), lines[start])
                unique_id = "unique_id: " + row["entity_id"].split(".")[1]
                self.assertIn(
                    unique_id, [line.strip() for line in lines[start : start + 3]]
                )

    def test_accepted_loss_makes_the_plan_of_its_entity_ready(self) -> None:
        reply = self.plan(ICON, accept_losses={ICON: ["icon template"]})
        self.assertFalse(reply.error, reply.data)
        row = reply.data["entities"][0]
        self.assertEqual((row["status"], row["lost"]), ("ready", ["icon template"]))
        self.assertEqual(row["helpers"], ["template: Config Tools Test Icon"])

    def test_each_plan_has_its_own_code_and_only_the_newest_one_counts(self) -> None:
        first, second = self.plan(CONSTANT), self.plan(CONSTANT)
        self.assertNotEqual(first.data["batch"], second.data["batch"])
        reply = self.run_tool(
            CONVERT, {"entity_ids": [CONSTANT], "batch": first.data["batch"]}
        )
        self.assertTrue(reply.error)
        self.assertIn("not from the newest dry run", reply.data["error"])

    def test_proof_makes_the_filter_helpers_beside_the_yaml_sensor(self) -> None:
        self.remove_test_helpers()
        self.addCleanup(self.remove_test_helpers)
        before = self.helpers()
        plan = self.plan(FILTERED)
        first_name, last_name = (
            helper.removeprefix("filter: ")
            for helper in plan.data["entities"][0]["helpers"]
        )
        arguments = {"entity_ids": [FILTERED], "batch": plan.data["batch"]}
        reply = self.run_tool(PROVE, arguments)
        self.assertFalse(reply.error, reply.data)
        proof = FILTERED + "_proof"
        self.assertEqual(reply.data["proof"], [{"entity_id": FILTERED, "proof": proof}])
        with_proof = dict(
            before,
            filter=sorted([*before["filter"], first_name, last_name + " proof"]),
        )
        self.assertEqual(self.helpers(), with_proof)
        made = {
            entry["entry_id"]: entry["title"]
            for entry in self.instance.entries("filter")
            if entry["title"] in (first_name, last_name + " proof")
        }
        entity_of = {
            made[entry["config_entry_id"]]: entry["entity_id"]
            for entry in self.instance.registry_entities()
            if entry.get("config_entry_id") in made
        }
        self.assertEqual(entity_of[last_name + " proof"], proof)
        first = entity_of[first_name]
        yaml_state = self.instance.state(FILTERED)
        assert yaml_state is not None
        source = yaml_state["attributes"]["entity_id"]
        for entity_id, reads in ((first, source), (proof, first)):
            state = self.instance.wait_for_state(entity_id)
            assert state is not None
            self.assertEqual(state["attributes"]["entity_id"], reads)
        self.assertIsNone(self.yaml_entry(FILTERED)["config_entry_id"])

        again = self.run_tool(PROVE, arguments)
        self.assertEqual(again.data, reply.data)
        self.assertEqual(self.helpers(), with_proof)

        self.remove_test_helpers()
        self.assertEqual(self.helpers(), before)
        self.assertIsNone(self.instance.wait_for_state(proof, present=False))
        self.assertIsNotNone(self.instance.state(FILTERED))

    def test_proof_of_an_entity_that_is_no_filter_sensor_makes_nothing(self) -> None:
        before = self.helpers()
        batch = self.plan(CONSTANT).data["batch"]
        reply = self.run_tool(PROVE, {"entity_ids": [CONSTANT], "batch": batch})
        self.assertTrue(reply.error)
        self.assertIn("a proof takes filter sensors only", reply.data["error"])
        self.assertEqual(self.helpers(), before)

    def test_convert_stops_while_a_yaml_file_still_defines_the_entity(self) -> None:
        before = self.helpers()
        batch = self.plan(CONSTANT).data["batch"]
        reply = self.run_tool(CONVERT, {"entity_ids": [CONSTANT], "batch": batch})
        self.assertTrue(reply.error)
        self.assertIn("Step precheck", reply.data["error"])
        self.assertIn(
            f"the file {FIXTURE_PACKAGE} still defines the entity at line",
            reply.data["error"],
        )
        self.assertEqual(self.helpers(), before)
        entry = self.yaml_entry(CONSTANT)
        self.assertEqual(
            (entry["platform"], entry["config_entry_id"]), ("template", None)
        )
        state = self.instance.state(CONSTANT)
        assert state is not None
        self.assertEqual(state["state"], self.instance.shown_temperature(21.5))


if __name__ == "__main__":
    unittest.main()
