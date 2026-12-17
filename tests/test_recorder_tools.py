"""The logbook read and the recorder usage, against stand-ins for core's commands.

The stand-ins answer the commands logbook/get_events, logbook/get_action_calls and
recorder/database_usage with the result shapes of components/logbook/processor.py and
components/recorder/database_usage.py of core 2026.12.2. The two commands that core
gives to an administrator only refuse another user, as core's require_admin does.
"""

from __future__ import annotations

import asyncio
import csv
import datetime
import io
from pathlib import Path
import sys
import tempfile
import types
from types import SimpleNamespace
from typing import Any
import unittest

from support import WEBSOCKET_KEY, Context, Hass, Invalid, ToolInput, load

const = load("const")
recorder_tools = load("recorder_tools")

UTC = datetime.UTC
# 2026-12-11 22:00:00 UTC, as the POSIX time that the logbook gives in "when".
T0 = datetime.datetime(2026, 12, 11, 22, tzinfo=UTC).timestamp()
SECRET = "example-not-a-secret"
LOGBOOK_KEYS = {"start_time", "end_time", "entity_ids", "device_ids", "context_id"}


def _install(name: str, **values: Any) -> types.ModuleType:
    """Put a stand-in module into sys.modules, with each parent module."""
    parent, _, child = name.rpartition(".")
    module = sys.modules.setdefault(name, types.ModuleType(name))
    if parent:
        setattr(_install(parent), child, module)
    for key, value in values.items():
        setattr(module, key, value)
    return module


def _mask(line: str) -> str:
    """Stand-in for core's log mask: it hides the test's one secret value."""
    return line.replace(SECRET, "***")


def _rows(result: Any, part: str | None = None) -> list[dict[str, str]]:
    """Return the CSV rows of a result, or of one part of it, such as entities."""
    data = result.data if part is None else result.data[part]
    return list(csv.DictReader(io.StringIO(data["csv"])))


class ToolCase(unittest.TestCase):
    """A Home Assistant stand-in with the logbook and the recorder."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.hass = Hass(Path(self._tmp.name))
        self.hass.config.components = {"logbook", "recorder"}
        self.hass.users["u-ann"] = SimpleNamespace(id="u-ann", name="Ann")
        self.llm_context = SimpleNamespace(context=Context(user_id="user-1"))
        self.sent: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []
        self.usage: dict[str, Any] | None = None
        self.report: dict[str, Any] = {}
        self.report_runs_long = False
        commands = self.hass.data.setdefault(WEBSOCKET_KEY, {})
        commands["logbook/get_events"] = (self._events, self._check)
        commands["logbook/get_action_calls"] = (self._action_calls, self._check)
        commands["recorder/database_usage"] = (self._usage, self._check)
        _install("homeassistant.components.system_log.llm", _mask_secrets=_mask)

        async def in_executor(function: Any, *args: Any) -> Any:
            return function(*args)

        _install(
            "homeassistant.helpers.recorder",
            get_instance=lambda hass: SimpleNamespace(
                async_add_executor_job=in_executor
            ),
        )

    def _check(self, message: dict[str, Any]) -> dict[str, Any]:
        """Refuse a key that core's command schema does not take."""
        allowed = {"id", "type"} | {
            "logbook/get_events": LOGBOOK_KEYS,
            "logbook/get_action_calls": {"start_time", "end_time"},
            "recorder/database_usage": {"refresh"},
        }[message["type"]]
        extra = sorted(set(message) - allowed)
        if extra:
            raise Invalid(f"extra keys not allowed @ data['{extra[0]}']")
        self.sent.append(dict(message))
        return message

    def _events(self, hass: Any, connection: Any, message: dict[str, Any]) -> None:
        connection.send_result(message["id"], self.events)

    def _action_calls(
        self, hass: Any, connection: Any, message: dict[str, Any]
    ) -> None:
        if not connection.user.is_admin:
            connection.send_error(message["id"], "unauthorized", "Unauthorized")
            return
        connection.send_result(message["id"], self.calls)

    def _usage(self, hass: Any, connection: Any, message: dict[str, Any]) -> None:
        if not connection.user.is_admin:
            connection.send_error(message["id"], "unauthorized", "Unauthorized")
            return
        if message.get("refresh"):
            if self.report_runs_long:
                # Core's report outlasts the call, so no answer comes.
                return
            self.usage = self.report
        connection.send_result(message["id"], self.usage)

    def call(self, tool: Any, **arguments: Any) -> Any:
        tool_input = ToolInput(tool.name, arguments)
        return asyncio.run(tool().async_call(self.hass, tool_input, self.llm_context))


class FrameTest(unittest.TestCase):
    def test_tools_read_only_and_name_the_integration(self) -> None:
        tools = recorder_tools.recorder_tools()
        self.assertEqual(
            [tool.name for tool in tools],
            ["config_tools__get_logbook", "config_tools__get_recorder_usage"],
        )
        for tool in tools:
            self.assertEqual(tool.integration, const.DOMAIN)
            self.assertIs(tool.annotations.read_only, True)
            self.assertIs(tool.annotations.destructive, False)


class LogbookTest(ToolCase):
    """The logbook entries and the action calls."""

    def setUp(self) -> None:
        super().setUp()
        self.events = [
            {
                "when": T0 + 120,
                "name": "Example Rule",
                "message": "triggered by state of binary_sensor.example_door",
                "source": "state of binary_sensor.example_door",
                "entity_id": "automation.example_rule",
                "context_id": "CTX1",
                "domain": "automation",
            },
            {
                "when": T0 + 60,
                "state": "on",
                "entity_id": "light.example_lamp",
                "context_user_id": "u-ann",
                "context_event_type": "call_service",
                "context_domain": "light",
                "context_service": "turn_on",
            },
            {
                "when": T0 + 121,
                "state": "off",
                "entity_id": "light.example_lamp",
                "context_event_type": "automation_triggered",
                "context_domain": "automation",
                "context_name": "Example Rule",
                "context_entity_id": "automation.example_rule",
                "context_source": "state of binary_sensor.example_door",
            },
            {
                "when": T0 + 125,
                "name": "Example Note",
                "message": f"password={SECRET}",
                "domain": "logbook",
            },
        ]
        self.calls = [
            {
                "when": T0 + 59,
                "domain": "light",
                "service": "turn_on",
                "service_data": {"entity_id": "light.example_lamp"},
                "context_id": "CTX0",
                "context_user_id": "u-ann",
            },
            {
                "when": T0 + 121,
                "domain": "script",
                "service": "turn_on",
                "service_data": {
                    "entity_id": "script.example_night",
                    "variables": {"code": "1234", "password": SECRET},
                },
                "context_id": "CTX1",
            },
            {
                "when": T0 + 130,
                "domain": "switch",
                "service": "turn_off",
                "service_data": {"entity_id": ["switch.example_fan"]},
                "context_id": "CTX2",
            },
        ]

    def test_entries_in_time_order_with_their_context(self) -> None:
        result = self.call(
            recorder_tools.GetLogbookTool,
            start="2026-12-11T22:00:00Z",
            end="2026-12-11T23:00:00Z",
        )
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            self.sent,
            [
                {
                    "id": 1,
                    "type": "logbook/get_events",
                    "start_time": "2026-12-11T22:00:00+00:00",
                    "end_time": "2026-12-11T23:00:00+00:00",
                }
            ],
        )
        rows = _rows(result)
        self.assertEqual(
            list(rows[0]),
            [
                "time",
                "kind",
                "entity_id",
                "state",
                "name",
                "message",
                "source",
                "domain",
                "action",
                "data",
                "context_id",
                "context_user_id",
                "context_user",
                "context_event_type",
                "context_domain",
                "context_service",
                "context_entity_id",
                "context_state",
                "context_name",
                "context_source",
            ],
        )
        self.assertEqual(
            [row["time"] for row in rows],
            [
                "2026-12-11T22:01:00+00:00",
                "2026-12-11T22:02:00+00:00",
                "2026-12-11T22:02:01+00:00",
                "2026-12-11T22:02:05+00:00",
            ],
        )
        first = rows[0]
        self.assertEqual(
            (first["kind"], first["entity_id"], first["state"]),
            ("entry", "light.example_lamp", "on"),
        )
        self.assertEqual(
            (first["context_user_id"], first["context_user"]), ("u-ann", "Ann")
        )
        self.assertEqual(
            (first["context_domain"], first["context_service"]), ("light", "turn_on")
        )
        self.assertEqual(rows[1]["context_id"], "CTX1")
        self.assertEqual(rows[2]["context_entity_id"], "automation.example_rule")
        self.assertEqual(result.data["count"], 4)
        self.assertIs(result.data["limited"], False)

    def test_the_mask_covers_each_text(self) -> None:
        result = self.call(
            recorder_tools.GetLogbookTool,
            start="2026-12-11T21:00:00Z",
            end="2026-12-11T22:00:00Z",
            include_action_calls=True,
        )
        self.assertNotIn(SECRET, result.data["csv"])
        note = next(row for row in _rows(result) if row["name"] == "Example Note")
        self.assertEqual(note["message"], "password=***")

    def test_action_calls_with_their_data_and_the_code_masked(self) -> None:
        result = self.call(
            recorder_tools.GetLogbookTool,
            start="2026-12-11T22:00:00Z",
            end="2026-12-11T23:00:00Z",
            include_action_calls=True,
        )
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            [message["type"] for message in self.sent],
            ["logbook/get_events", "logbook/get_action_calls"],
        )
        calls = [row for row in _rows(result) if row["kind"] == "action_call"]
        self.assertEqual(
            [row["action"] for row in calls],
            ["light.turn_on", "script.turn_on", "switch.turn_off"],
        )
        self.assertEqual(calls[0]["context_user"], "Ann")
        self.assertEqual(calls[1]["context_id"], "CTX1")
        self.assertEqual(
            calls[1]["data"],
            '{"entity_id": "script.example_night", "variables": '
            '{"code": "***", "password": "***"}}',
        )
        self.assertEqual(result.data["count"], 7)

    def test_filters_reach_the_command_and_select_the_action_calls(self) -> None:
        result = self.call(
            recorder_tools.GetLogbookTool,
            start="2026-12-11T21:00:00Z",
            end="2026-12-11T23:00:00Z",
            entity_ids=["switch.example_fan"],
            include_action_calls=True,
        )
        self.assertEqual(self.sent[0]["entity_ids"], ["switch.example_fan"])
        calls = [row for row in _rows(result) if row["kind"] == "action_call"]
        self.assertEqual([row["action"] for row in calls], ["switch.turn_off"])
        self.sent.clear()
        result = self.call(
            recorder_tools.GetLogbookTool,
            start="2026-12-11T21:00:00Z",
            end="2026-12-11T23:00:00Z",
            context_id="CTX1",
            include_action_calls=True,
        )
        self.assertEqual(self.sent[0]["context_id"], "CTX1")
        calls = [row for row in _rows(result) if row["kind"] == "action_call"]
        self.assertEqual([row["action"] for row in calls], ["script.turn_on"])

    def test_newest_first_and_the_limit(self) -> None:
        result = self.call(
            recorder_tools.GetLogbookTool,
            start="2026-12-11T21:00:00Z",
            end="2026-12-11T22:00:00Z",
            newest_first=True,
            limit=2,
        )
        rows = _rows(result)
        self.assertEqual(
            [row["time"] for row in rows],
            ["2026-12-11T22:02:05+00:00", "2026-12-11T22:02:01+00:00"],
        )
        self.assertEqual(result.data["count"], 4)
        self.assertIs(result.data["limited"], True)

    def test_the_default_span_is_the_hour_before_the_end(self) -> None:
        self.call(recorder_tools.GetLogbookTool, end="2026-12-11T23:00:00Z")
        self.assertEqual(self.sent[0]["start_time"], "2026-12-11T22:00:00+00:00")

    def test_a_span_over_the_limit_refuses_unless_allowed(self) -> None:
        for arguments, sent in (
            ({"start": "2026-12-11T22:00:00Z", "end": "2026-12-11T23:00:00Z"}, True),
            ({"start": "2026-12-11T21:59:59Z", "end": "2026-12-11T23:00:00Z"}, False),
            (
                {
                    "start": "2026-12-10T23:00:00Z",
                    "end": "2026-12-11T23:00:00Z",
                    "entity_ids": ["light.example_lamp"],
                },
                True,
            ),
            (
                {
                    "start": "2026-12-10T22:59:59Z",
                    "end": "2026-12-11T23:00:00Z",
                    "device_ids": ["d1"],
                },
                False,
            ),
            (
                {
                    "start": "2026-12-10T22:59:59Z",
                    "end": "2026-12-11T23:00:00Z",
                    "context_id": "CTX1",
                },
                False,
            ),
            (
                {
                    "start": "2026-11-11T23:00:00Z",
                    "end": "2026-12-11T23:00:00Z",
                    "allow_long_span": True,
                },
                True,
            ),
        ):
            with self.subTest(arguments=arguments):
                self.sent.clear()
                result = self.call(recorder_tools.GetLogbookTool, **arguments)
                self.assertEqual(result.error, not sent, result.data)
                self.assertEqual(bool(self.sent), sent)
                if not sent:
                    self.assertIn("allow_long_span", result.data["error"])
                    limit = "1 day" if len(arguments) == 3 else "1 hour"
                    self.assertIn(limit, result.data["error"])

    def test_refusals(self) -> None:
        for arguments in (
            {"start": "not a time"},
            {"start": "2026-12-11T23:00:00Z", "end": "2026-12-11T22:00:00Z"},
            {"context_id": "CTX1", "entity_ids": ["light.example_lamp"]},
            {"context_id": "CTX1", "device_ids": ["d1"]},
        ):
            with self.subTest(arguments=arguments):
                result = self.call(recorder_tools.GetLogbookTool, **arguments)
                self.assertTrue(result.error)
        self.assertEqual(self.sent, [])
        self.hass.config.components = {"recorder"}
        self.assertTrue(self.call(recorder_tools.GetLogbookTool).error)
        self.assertEqual(self.sent, [])

    def test_a_user_who_is_no_administrator_gets_no_action_call(self) -> None:
        self.llm_context = SimpleNamespace(context=Context(user_id="user-2"))
        result = self.call(recorder_tools.GetLogbookTool, include_action_calls=True)
        self.assertTrue(result.error)
        self.assertIn("logbook/get_action_calls", result.data["error"])


USAGE = recorder_tools.GetRecorderUsageTool
STATISTIC_COLUMNS = [
    "statistic_id",
    "source",
    "statistics",
    "statistics_short_term",
    "statistics_bytes",
    "statistics_short_term_bytes",
]


# A call that reads core's report over the whole database names it.
WHOLE = {"whole_database": True}


class UsageTest(ToolCase):
    """The recorder usage, from core's database report or from a count in a span."""

    def setUp(self) -> None:
        super().setUp()
        self.report = {
            "generated_at": "2026-12-11T22:00:00+00:00",
            "duration": 0.5,
            "total_bytes": 90000,
            "free_bytes": 1000,
            "wal_bytes": 4000,
            "tables": [{"table": "states", "bytes": 80000}],
            "entities": [
                {
                    "entity_id": "light.example_lamp",
                    "states": 20,
                    "states_bytes": 200,
                    "attributes_bytes": 9000,
                },
                {
                    "entity_id": "sensor.example_power",
                    "states": 500,
                    "states_bytes": 5000,
                    "attributes_bytes": 100,
                },
                {
                    "entity_id": "sensor.example_voltage",
                    "states": 300,
                    "states_bytes": 3000,
                    "attributes_bytes": 60,
                },
                {
                    "entity_id": None,
                    "states": 7,
                    "states_bytes": 70,
                    "attributes_bytes": 0,
                },
            ],
            # The rows rank the meter, the voltage, the power. The bytes rank the
            # power, the meter, the voltage.
            "statistics": [
                {
                    "statistic_id": "sensor.example_power",
                    "source": "recorder",
                    "statistics": 100,
                    "statistics_short_term": 900,
                    "statistics_bytes": 1000,
                    "statistics_short_term_bytes": 39000,
                },
                {
                    "statistic_id": "sensor.example_voltage",
                    "source": "recorder",
                    "statistics": 50,
                    "statistics_short_term": 2000,
                    "statistics_bytes": 500,
                    "statistics_short_term_bytes": 15000,
                },
                {
                    "statistic_id": "example_meter:energy",
                    "source": "example_meter",
                    "statistics": 3000,
                    "statistics_short_term": 0,
                    "statistics_bytes": 30000,
                    "statistics_short_term_bytes": 0,
                },
                {
                    "statistic_id": None,
                    "source": None,
                    "statistics": 4,
                    "statistics_short_term": 6,
                    "statistics_bytes": 40,
                    "statistics_short_term_bytes": 60,
                },
            ],
        }
        attributes = {
            "light.example_lamp": {},
            "sensor.example_power": {
                "unit_of_measurement": "W",
                "device_class": "power",
            },
            "sensor.example_voltage": {
                "unit_of_measurement": "V",
                "device_class": "voltage",
            },
        }
        self.hass.states = SimpleNamespace(
            get=lambda entity_id: (
                SimpleNamespace(attributes=attributes[entity_id])
                if entity_id in attributes
                else None
            )
        )
        platforms = {
            "light.example_lamp": "zha",
            "sensor.example_power": "esphome",
            "sensor.example_voltage": "esphome",
        }
        self.hass.entity_registry = SimpleNamespace(
            async_get=lambda entity_id: (
                SimpleNamespace(
                    platform=platforms[entity_id],
                    unit_of_measurement=None,
                    device_class=None,
                    original_device_class=None,
                )
                if entity_id in platforms
                else None
            )
        )
        self.counted: list[tuple[Any, ...]] = []
        self.counts = {"sensor.example_power": 40, "light.example_lamp": 2}

        def count_state_rows(
            hass: Any, start: float, end: float, states: list[str]
        ) -> dict[str, int]:
            self.counted.append((start, end, states))
            return dict(self.counts)

        _install("config_tools.recorder_counts", count_state_rows=count_state_rows)

    def ids(self, **arguments: Any) -> list[str]:
        result = self.call(USAGE, **WHOLE, **arguments)
        self.assertFalse(result.error, result.data)
        return [row["entity_id"] for row in _rows(result, "entities")]

    def statistic_ids(self, **arguments: Any) -> list[str]:
        result = self.call(USAGE, **WHOLE, include="statistics", **arguments)
        self.assertFalse(result.error, result.data)
        return [row["statistic_id"] for row in _rows(result, "statistics")]

    def test_database_report_largest_first(self) -> None:
        result = self.call(USAGE, **WHOLE)
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            [message.get("refresh") for message in self.sent], [False, True]
        )
        rows = _rows(result, "entities")
        self.assertEqual(
            rows[0],
            {
                "entity_id": "sensor.example_power",
                "rows": "500",
                "states_bytes": "5000",
                "attributes_bytes": "100",
            },
        )
        self.assertEqual(
            [row["entity_id"] for row in rows],
            ["sensor.example_power", "sensor.example_voltage", "light.example_lamp"],
        )
        self.assertEqual(result.data["source"], "recorder/database_usage")
        self.assertEqual(result.data["generated_at"], "2026-12-11T22:00:00+00:00")
        self.assertEqual(
            (
                result.data["total_bytes"],
                result.data["free_bytes"],
                result.data["wal_bytes"],
            ),
            (90000, 1000, 4000),
        )
        self.assertEqual(result.data["tables"], [{"table": "states", "bytes": 80000}])
        entities = result.data["entities"]
        self.assertEqual(entities["rows_without_entity"], 7)
        self.assertEqual((entities["count"], entities["limited"]), (3, False))

    def test_both_parts_by_default_with_the_statistics_by_rows(self) -> None:
        result = self.call(USAGE, **WHOLE)
        self.assertEqual(
            set(result.data) & {"entities", "statistics"}, {"entities", "statistics"}
        )
        rows = _rows(result, "statistics")
        self.assertEqual(list(rows[0]), STATISTIC_COLUMNS)
        self.assertEqual(
            [row["statistic_id"] for row in rows],
            ["example_meter:energy", "sensor.example_voltage", "sensor.example_power"],
        )
        self.assertEqual(
            rows[2],
            {
                "statistic_id": "sensor.example_power",
                "source": "recorder",
                "statistics": "100",
                "statistics_short_term": "900",
                "statistics_bytes": "1000",
                "statistics_short_term_bytes": "39000",
            },
        )
        statistics = result.data["statistics"]
        self.assertEqual(statistics["rows_without_statistic"], 10)
        self.assertEqual((statistics["count"], statistics["limited"]), (3, False))

    def test_include_picks_one_part(self) -> None:
        entities = self.call(USAGE, **WHOLE, include="entities")
        self.assertIn("entities", entities.data)
        self.assertNotIn("statistics", entities.data)
        statistics = self.call(USAGE, **WHOLE, include="statistics")
        self.assertIn("statistics", statistics.data)
        self.assertNotIn("entities", statistics.data)

    def test_order_by_bytes(self) -> None:
        self.assertEqual(
            self.ids(order_by="bytes"),
            ["light.example_lamp", "sensor.example_power", "sensor.example_voltage"],
        )
        self.assertEqual(
            self.statistic_ids(order_by="bytes"),
            ["sensor.example_power", "example_meter:energy", "sensor.example_voltage"],
        )

    def test_each_filter_on_the_statistics(self) -> None:
        self.assertEqual(
            self.statistic_ids(domain="example_meter"), ["example_meter:energy"]
        )
        self.assertEqual(
            self.statistic_ids(domain="sensor"),
            ["sensor.example_voltage", "sensor.example_power"],
        )
        # An external statistic's integration is its source, and a statistic that the
        # recorder makes for an entity takes its entity's integration.
        self.assertEqual(
            self.statistic_ids(integration="example_meter"), ["example_meter:energy"]
        )
        self.assertEqual(
            self.statistic_ids(integration="esphome"),
            ["sensor.example_voltage", "sensor.example_power"],
        )
        self.assertEqual(self.statistic_ids(unit="W"), ["sensor.example_power"])
        self.assertEqual(
            self.statistic_ids(device_class="voltage"), ["sensor.example_voltage"]
        )
        self.assertEqual(
            self.statistic_ids(entity_ids=["sensor.example_power"]),
            ["sensor.example_power"],
        )

    def test_the_limit_holds_for_each_part(self) -> None:
        result = self.call(USAGE, **WHOLE, limit=1)
        for part, count in (("entities", 3), ("statistics", 3)):
            with self.subTest(part=part):
                self.assertEqual(len(_rows(result, part)), 1)
                self.assertEqual(
                    (result.data[part]["count"], result.data[part]["limited"]),
                    (count, True),
                )

    def test_a_report_in_core_cache_needs_no_new_run(self) -> None:
        self.usage = self.report
        self.ids()
        self.assertEqual([message.get("refresh") for message in self.sent], [False])
        self.sent.clear()
        self.ids(refresh=True)
        self.assertEqual([message.get("refresh") for message in self.sent], [True])

    def test_each_filter(self) -> None:
        self.assertEqual(self.ids(domain="light"), ["light.example_lamp"])
        self.assertEqual(
            self.ids(integration="esphome"),
            ["sensor.example_power", "sensor.example_voltage"],
        )
        self.assertEqual(self.ids(unit="V"), ["sensor.example_voltage"])
        self.assertEqual(self.ids(device_class="power"), ["sensor.example_power"])
        self.assertEqual(
            self.ids(entity_ids=["light.example_lamp", "sensor.example_voltage"]),
            ["sensor.example_voltage", "light.example_lamp"],
        )
        self.assertEqual(self.ids(domain="sensor", unit="W"), ["sensor.example_power"])

    def test_a_span_counts_rows_in_the_recorder(self) -> None:
        result = self.call(
            USAGE,
            start="2026-12-11T21:00:00Z",
            end="2026-12-11T23:00:00Z",
            only_states=["unavailable"],
        )
        self.assertFalse(result.error, result.data)
        self.assertEqual(self.sent, [])
        start = datetime.datetime(2026, 12, 11, 21, tzinfo=UTC).timestamp()
        self.assertEqual(self.counted, [(start, start + 7200, ["unavailable"])])
        # A span counts the state rows only, so the result holds no statistics.
        self.assertNotIn("statistics", result.data)
        self.assertNotIn("rows_without_entity", result.data["entities"])
        rows = _rows(result, "entities")
        self.assertEqual(
            rows[0],
            {
                "entity_id": "sensor.example_power",
                "rows": "40",
                "states_bytes": "",
                "attributes_bytes": "",
            },
        )
        self.assertEqual(result.data["source"], "count")
        self.assertEqual(
            (result.data["start"], result.data["end"]),
            ("2026-12-11T21:00:00+00:00", "2026-12-11T23:00:00+00:00"),
        )

    def test_a_start_alone_counts_to_now(self) -> None:
        start = datetime.datetime.now(UTC) - datetime.timedelta(hours=1)
        result = self.call(USAGE, start=start.isoformat(), include="entities")
        self.assertFalse(result.error, result.data)
        self.assertEqual(len(self.counted), 1)
        self.assertEqual(self.counted[0][2], [])

    def test_a_call_with_no_start_and_no_whole_database_refuses(self) -> None:
        for arguments in (
            {},
            {"whole_database": False},
            {"refresh": True},
            {"include": "statistics"},
            {"order_by": "bytes"},
        ):
            with self.subTest(arguments=arguments):
                result = self.call(USAGE, **arguments)
                self.assertTrue(result.error)
                self.assertIn("start", result.data["error"])
                self.assertIn("whole_database", result.data["error"])
        self.assertEqual((self.sent, self.counted), ([], []))

    def test_a_span_over_one_day_refuses_unless_allowed(self) -> None:
        for arguments, counted in (
            ({"start": "2026-12-10T23:00:00Z", "end": "2026-12-11T23:00:00Z"}, True),
            ({"start": "2026-12-10T22:59:59Z", "end": "2026-12-11T23:00:00Z"}, False),
            (
                {
                    "start": "2026-11-11T23:00:00Z",
                    "end": "2026-12-11T23:00:00Z",
                    "allow_long_span": True,
                },
                True,
            ),
        ):
            with self.subTest(arguments=arguments):
                self.counted.clear()
                result = self.call(USAGE, **arguments)
                self.assertEqual(result.error, not counted, result.data)
                self.assertEqual(bool(self.counted), counted)
                if not counted:
                    self.assertIn("1 day", result.data["error"])
                    self.assertIn("allow_long_span", result.data["error"])
        result = self.call(USAGE, **WHOLE, allow_long_span=True)
        self.assertTrue(result.error)
        self.assertIn("allow_long_span", result.data["error"])

    def test_refusals(self) -> None:
        span = {"start": "2026-12-11T21:00:00Z", "end": "2026-12-11T22:00:00Z"}
        for arguments in (
            {**WHOLE, "only_states": ["unavailable"]},
            {**WHOLE, "end": "2026-12-11T23:00:00Z"},
            {"end": "2026-12-11T23:00:00Z"},
            {"start": "not a time"},
            {"start": "2026-12-11T23:00:00Z", "end": "2026-12-11T22:00:00Z"},
            {**span, **WHOLE},
            {**span, "refresh": True},
            {**span, "include": "statistics"},
            {**span, "include": "both"},
            {**span, "order_by": "bytes"},
            {**WHOLE, "include": "widgets"},
            {**WHOLE, "order_by": "size"},
        ):
            with self.subTest(arguments=arguments):
                result = self.call(USAGE, **arguments)
                self.assertTrue(result.error)
        self.assertEqual((self.sent, self.counted), ([], []))
        self.hass.config.components = {"logbook"}
        self.assertTrue(self.call(USAGE, **WHOLE).error)

    def test_description_names_each_part_and_each_input(self) -> None:
        tool = USAGE()
        for text in (
            "statistics",
            "short-term",
            "bytes",
            "recorder/database_usage",
            "whole_database",
            "minutes",
        ):
            self.assertIn(text, tool.description)
        keys = {marker.key for marker in tool.parameters.schema}
        self.assertEqual(
            keys,
            {
                "include",
                "order_by",
                "start",
                "whole_database",
                "allow_long_span",
                "end",
                "domain",
                "integration",
                "unit",
                "device_class",
                "entity_ids",
                "only_states",
                "refresh",
                "limit",
            },
        )
        for marker in tool.parameters.schema:
            with self.subTest(key=marker.key):
                self.assertTrue(marker.description)

    def test_a_user_who_is_no_administrator_gets_no_report(self) -> None:
        self.llm_context = SimpleNamespace(context=Context(user_id="user-2"))
        result = self.call(USAGE, **WHOLE)
        self.assertTrue(result.error)
        self.assertIn("recorder/database_usage", result.data["error"])

    def test_a_long_report_says_that_core_goes_on_with_it(self) -> None:
        self.report_runs_long = True
        recorder_tools.REPORT_TIMEOUT = 0.05
        self.addCleanup(setattr, recorder_tools, "REPORT_TIMEOUT", 45)
        result = self.call(USAGE, **WHOLE)
        self.assertTrue(result.error)
        self.assertIn("did not end in 0.05 seconds", result.data["error"])
        self.assertIn("call with no refresh", result.data["error"])
        self.assertEqual(
            [message.get("refresh") for message in self.sent], [False, True]
        )


if __name__ == "__main__":
    unittest.main()
