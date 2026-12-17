"""The logbook read, the recorder usage and the entity list on a test instance.

The logbook test writes a logbook message through the action logbook.log, whose text
holds a key and a value in the form that core's log mask hides, and reads it back
with its action call. The usage test writes states for an entity ID that no
integration holds, and counts them in a span, and it reads core's database report for
the entities and the statistics, ranked by rows and by bytes.
The entity list test makes a template sensor helper, lists it with its automatic ID,
deletes it, and finds its deleted entry. Each test removes what it made.
"""

from __future__ import annotations

import csv
import io
import time
from typing import Any, ClassVar
import unittest

from client import Instance, from_environment

USAGE = "config_tools__get_recorder_usage"
READ_TOOLS = (
    "config_tools__get_logbook",
    USAGE,
    "config_tools__list_entities",
)
STATISTIC_COLUMNS = [
    "statistic_id",
    "source",
    "statistics",
    "statistics_short_term",
    "statistics_bytes",
    "statistics_short_term_bytes",
]
LOGBOOK_NAME = "Config Tools Logbook Test"
# A value in the form that core's log mask hides: a key that names a secret, then =.
SECRET = "example-not-a-secret"
RANK_ENTITY = "sensor.config_tools_rank_test"
RANK_STATES = ("1", "2", "unavailable", "3")
ENTITY_NAME = "Config Tools Entity List"
# How long a test waits for the recorder to write its rows, in seconds.
WAIT = 30


def _rows(data: dict[str, Any]) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(data["csv"])))


class ReadToolsTest(unittest.TestCase):
    """Each test runs against the instance that the environment names."""

    instance: ClassVar[Instance]

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()

    # The tool's name is positional only, so a tool argument `name` reaches the tool.
    def call(self, tool: str, /, **arguments: object) -> dict[str, Any]:
        reply = self.instance.call_tool(tool, arguments)
        self.assertIsNone(reply.protocol_error, tool)
        self.assertFalse(reply.error, reply.data)
        data: dict[str, Any] = reply.data
        return data

    def wait_for(self, tool: str, test: Any, /, **arguments: object) -> dict[str, Any]:
        """Call a tool until `test` passes on its result, for at most WAIT seconds."""
        end = time.monotonic() + WAIT
        while True:
            data = self.call(tool, **arguments)
            if test(data) or time.monotonic() > end:
                return data
            time.sleep(1)

    def test_each_tool_is_in_the_set_and_says_that_it_reads(self) -> None:
        tools = self.instance.tools()
        for name in READ_TOOLS:
            with self.subTest(tool=name):
                notes = tools[name]["annotations"]
                self.assertEqual(
                    (notes["readOnlyHint"], notes["destructiveHint"]), (True, False)
                )

    def test_logbook_message_with_its_action_call_and_the_mask(self) -> None:
        start = self.instance.now()
        status, body = self.instance.request(
            "POST",
            "/api/services/logbook/log",
            {"name": LOGBOOK_NAME, "message": f"token={SECRET}"},
        )
        self.assertEqual(status, 200, body)

        def written(data: dict[str, Any]) -> bool:
            return any(row["name"] == LOGBOOK_NAME for row in _rows(data))

        found = self.wait_for(
            "config_tools__get_logbook",
            written,
            start=start,
            include_action_calls=True,
        )
        self.assertNotIn(SECRET, found["csv"])
        rows = _rows(found)
        entry = next(row for row in rows if row["name"] == LOGBOOK_NAME)
        self.assertEqual((entry["kind"], entry["message"]), ("entry", "token=***"))
        self.assertTrue(entry["context_user_id"])
        self.assertTrue(entry["context_user"])
        call = next(
            row
            for row in rows
            if row["action"] == "logbook.log" and LOGBOOK_NAME in row["data"]
        )
        self.assertEqual(call["kind"], "action_call")
        self.assertIn("token=***", call["data"])
        self.assertTrue(call["context_id"])
        # The message and its action call share one context, so the context ID finds
        # both.
        both = self.call(
            "config_tools__get_logbook",
            start=start,
            context_id=call["context_id"],
            include_action_calls=True,
        )
        kinds = sorted(row["kind"] for row in _rows(both))
        self.assertEqual(kinds, ["action_call", "entry"])

    def test_rows_in_a_span_and_core_database_report(self) -> None:
        start = self.instance.now()
        self.addCleanup(self.instance.delete_state, RANK_ENTITY)
        for state in RANK_STATES:
            self.instance.set_state(RANK_ENTITY, state)

        def counted(data: dict[str, Any]) -> bool:
            rows = _rows(data)
            return bool(rows) and rows[0]["rows"] == str(len(RANK_STATES))

        found = self.wait_for(
            USAGE,
            lambda data: counted(data["entities"]),
            start=start,
            entity_ids=[RANK_ENTITY],
        )
        self.assertEqual(found["source"], "count")
        self.assertNotIn("statistics", found)
        self.assertEqual(
            _rows(found["entities"]),
            [
                {
                    "entity_id": RANK_ENTITY,
                    "rows": str(len(RANK_STATES)),
                    "states_bytes": "",
                    "attributes_bytes": "",
                }
            ],
        )
        only = self.call(
            USAGE,
            start=start,
            entity_ids=[RANK_ENTITY],
            only_states=["unavailable"],
        )
        self.assertEqual([row["rows"] for row in _rows(only["entities"])], ["1"])
        report = self.call(USAGE, whole_database=True, domain="sun", include="entities")
        self.assertEqual(report["source"], "recorder/database_usage")
        self.assertNotIn("statistics", report)
        self.assertGreater(report["total_bytes"], 0)
        entities = report["entities"]
        rows = _rows(entities)
        self.assertIn("sun.sun", [row["entity_id"] for row in rows])
        self.assertTrue(all(row["entity_id"].startswith("sun.") for row in rows))
        self.assertEqual(entities["count"], len(rows))
        self.assertGreater(int(rows[0]["rows"]), 0)

    def test_statistics_in_core_database_report_by_rows_and_by_bytes(self) -> None:
        both = self.call(USAGE, whole_database=True, limit=1000)
        self.assertEqual(
            set(both) & {"entities", "statistics"}, {"entities", "statistics"}
        )
        statistics = both["statistics"]
        header = statistics["csv"].splitlines()[0]
        self.assertEqual(header.split(","), STATISTIC_COLUMNS)
        rows = _rows(statistics)
        # The test instance can hold more statistics than the limit.
        self.assertEqual(len(rows), min(statistics["count"], 1000))
        self.assertIs(statistics["limited"], statistics["count"] > 1000)
        self.assertGreaterEqual(statistics["rows_without_statistic"], 0)
        totals = [
            int(row["statistics"]) + int(row["statistics_short_term"]) for row in rows
        ]
        self.assertEqual(totals, sorted(totals, reverse=True))
        by_bytes = self.call(
            USAGE,
            whole_database=True,
            include="statistics",
            order_by="bytes",
            limit=1000,
        )
        self.assertNotIn("entities", by_bytes)
        sizes = [
            int(row["statistics_bytes"] or 0)
            + int(row["statistics_short_term_bytes"] or 0)
            for row in _rows(by_bytes["statistics"])
        ]
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        refused = self.instance.call_tool(
            USAGE, {"start": self.instance.now(), "include": "statistics"}
        )
        self.assertTrue(refused.error)
        # A call with no start and no whole_database reads nothing.
        unbounded = self.instance.call_tool(USAGE, {"include": "entities"})
        self.assertTrue(unbounded.error)
        # A span over a tool's limit refuses before core reads it.
        for name, arguments in (
            ("config_tools__get_logbook", {"start": "2020-01-01T00:00:00Z"}),
            (USAGE, {"start": "2020-01-01T00:00:00Z"}),
            (
                "config_tools__get_state_history",
                {"entity_ids": ["sun.sun"], "start": "2020-01-01T00:00:00Z"},
            ),
        ):
            with self.subTest(tool=name):
                long_span = self.instance.call_tool(name, arguments)
                self.assertTrue(long_span.error)

    def test_entity_list_with_its_automatic_id_and_deleted_entry(self) -> None:
        entry_id = self.instance.make_template_sensor(ENTITY_NAME, "1")
        deleted = False

        def delete() -> None:
            if not deleted:
                self.instance.delete_entry(entry_id)

        self.addCleanup(delete)
        (entity_id,) = [
            entry["entity_id"]
            for entry in self.instance.registry_entities()
            if entry.get("config_entry_id") == entry_id
        ]
        unique_id = self.instance.registry_entry(entity_id)["unique_id"]
        found = self.call(
            "config_tools__list_entities",
            integration="template",
            name=entity_id,
            include_automatic_id=True,
        )
        row = next(row for row in found["entities"] if row["entity_id"] == entity_id)
        self.assertEqual(
            (row["integration"], row["unique_id"], row["config_entry_id"]),
            ("template", unique_id, entry_id),
        )
        self.assertEqual(row["automatic_entity_id"], entity_id)
        self.instance.delete_entry(entry_id)
        deleted = True
        self.instance.wait_for_state(entity_id, present=False)
        gone = self.call(
            "config_tools__list_entities",
            integration="template",
            name=entity_id,
            include_deleted=True,
        )
        rows = [row for row in gone["entities"] if row.get("unique_id") == unique_id]
        self.assertEqual(len(rows), 1, gone)
        self.assertIs(rows[0]["deleted"], True)
        self.assertIsNone(rows[0]["config_entry_id"])
        self.assertTrue(rows[0]["orphaned_at"])


if __name__ == "__main__":
    unittest.main()
