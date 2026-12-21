"""Tests of the delay report tool, with a stand-in for the recorder read."""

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

from support import Context, Hass, ToolInput, load

load("const")
delay_report = load("delay_report")
delay_tools = load("delay_tools")

UTC = datetime.UTC
TOOL = delay_tools.GetDelayReportTool
# 2026-12-21 18:00:00 UTC, which is 19:00:00 in Berlin.
T0 = datetime.datetime(2026, 12, 21, 18, tzinfo=UTC).timestamp()
PARENT, RUN, OTHER, MANUAL = (
    b"parent-context-0",
    b"run-context-0000",
    b"other-run-ctx-00",
    b"manual-context-0",
)


def _install(name: str, **values: Any) -> types.ModuleType:
    """Put a stand-in module into sys.modules, with each parent module."""
    parent, _, child = name.rpartition(".")
    module = sys.modules.setdefault(name, types.ModuleType(name))
    if parent:
        setattr(_install(parent), child, module)
    for key, value in values.items():
        setattr(module, key, value)
    return module


def _rows(result: Any, key: str = "csv") -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(result.data[key])))


class DelayCase(unittest.TestCase):
    """A Home Assistant stand-in whose recorder read gives a fixed set of rows."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.hass = Hass(Path(self._tmp.name))
        self.hass.config.components = {"recorder"}
        self.hass.config.time_zone = "Europe/Berlin"
        self.hass.users["u-ann"] = SimpleNamespace(id="u-ann", name="Ann")
        self.llm_context = SimpleNamespace(context=Context(user_id="user-1"))
        self.reads: list[tuple[float, float, float, bool]] = []
        self.runs = [
            delay_report.Run(
                context_id=RUN,
                t=T0 + 0.003,
                automation="automation.lamps",
                description="state of binary_sensor.sample_pir",
                trigger_id=PARENT,
            ),
            delay_report.Run(
                context_id=OTHER,
                t=T0 + 50.003,
                automation="automation.porch",
                description="state of binary_sensor.porch_pir",
                trigger_id=None,
            ),
            delay_report.Run(
                context_id=MANUAL,
                t=T0 + 100.0,
                automation=delay_report.MANUAL,
                user_id="u-ann",
            ),
        ]
        self.calls = [
            delay_report.Call(T0 + 0.004, RUN, ("switch.a",)),
            delay_report.Call(T0 + 50.004, OTHER, ("light.porch",)),
            delay_report.Call(T0 + 100.0, MANUAL, ("light.b",)),
        ]
        self.changes = [
            delay_report.Change(T0 + 1.2, "switch.a", RUN, True),
            delay_report.Change(T0 + 50.5, "light.porch", OTHER, True),
            delay_report.Change(T0 + 100.4, "light.b", MANUAL, True),
        ]
        self.triggers = [delay_report.Trigger(T0, "binary_sensor.sample_pir", PARENT)]

        def read_delay_rows(
            hass: Any, start: float, end: float, fallback: float, manual: bool
        ) -> Any:
            self.reads.append((start, end, fallback, manual))
            return self.runs, self.calls, self.changes, self.triggers

        _install("config_tools.delay_rows", read_delay_rows=read_delay_rows)

        async def in_executor(function: Any, *args: Any) -> Any:
            return function(*args)

        _install(
            "homeassistant.helpers.recorder",
            get_instance=lambda hass: SimpleNamespace(
                async_add_executor_job=in_executor
            ),
        )

    def call(self, **arguments: Any) -> Any:
        tool_input = ToolInput(TOOL.name, arguments)
        return asyncio.run(TOOL().async_call(self.hass, tool_input, self.llm_context))


class FrameTest(DelayCase):
    def test_the_tool_reads_only_and_names_the_integration(self) -> None:
        tool = TOOL()
        self.assertEqual(tool.name, "config_tools__get_delay_report")
        self.assertEqual(tool.integration, "config_tools")
        self.assertTrue(tool.annotations.read_only)
        self.assertEqual(len(delay_tools.delay_tools()), 1)

    def test_the_description_names_the_columns_and_the_span_limit(self) -> None:
        text = TOOL.description
        for part in (
            "p50",
            "p90",
            "ha_p90_ms",
            "device_p90_ms",
            "nearest-rank",
            "7 days",
        ):
            self.assertIn(part, text)
        self.assertIn("allow_long_span", text)
        self.assertIn("allow_long_span", [m.key for m in TOOL.parameters.schema])


class ReportTest(DelayCase):
    def test_a_span_gives_one_row_for_each_source_automation_and_target(self) -> None:
        result = self.call(start="2026-12-21T17:00:00Z", end="2026-12-21T19:00:00Z")
        self.assertFalse(result.error, result.data)
        rows = _rows(result)
        self.assertEqual(
            list(rows[0]),
            [
                "source",
                "automation",
                "target",
                "runs",
                "p50_ms",
                "p90_ms",
                "longest_ms",
                "ha_p90_ms",
                "device_p90_ms",
                "unchanged",
            ],
        )
        self.assertEqual(
            [(r["source"], r["automation"], r["target"]) for r in rows],
            [
                ("binary_sensor.sample_pir", "automation.lamps", "switch.a"),
                ("state of binary_sensor.porch_pir", "automation.porch", "light.porch"),
                ("user Ann", "manual", "light.b"),
            ],
        )

    def test_the_figures_are_in_milliseconds(self) -> None:
        rows = {r["target"]: r for r in _rows(self.call())}
        figures = rows["switch.a"]
        self.assertEqual(
            (figures["p50_ms"], figures["p90_ms"], figures["longest_ms"]),
            ("1200", "1200", "1200"),
        )
        self.assertEqual(
            (figures["ha_p90_ms"], figures["device_p90_ms"], figures["runs"]),
            ("4", "1196", "1"),
        )

    def test_the_counts_come_with_the_rows(self) -> None:
        result = self.call()
        self.assertEqual(
            (
                result.data["runs"],
                result.data["manual_runs"],
                result.data["samples"],
                result.data["unchanged_targets"],
                result.data["rows"],
                result.data["limited"],
            ),
            (3, 1, 3, 0, 3, False),
        )

    def test_the_slowest_runs_carry_their_time_in_the_instance_time_zone(self) -> None:
        result = self.call()
        slowest = _rows(result, "slowest_csv")
        self.assertEqual(slowest[0]["target"], "switch.a")
        self.assertEqual(slowest[0]["time"], "2026-12-21T19:00:00.000+01:00")
        self.assertEqual(slowest[0]["total_ms"], "1200")
        self.assertEqual(result.data["time_zone"], "Europe/Berlin")

    def test_the_slowest_count_cuts_the_list(self) -> None:
        self.assertEqual(len(_rows(self.call(slowest=1), "slowest_csv")), 1)
        self.assertEqual(_rows(self.call(slowest=0), "slowest_csv"), [])

    def test_an_unknown_time_zone_falls_back_to_utc(self) -> None:
        self.hass.config.time_zone = "No/Such_Zone"
        slowest = _rows(self.call(), "slowest_csv")
        self.assertEqual(slowest[0]["time"], "2026-12-21T18:00:00.000+00:00")

    def test_the_limit_cuts_the_rows_and_says_so(self) -> None:
        result = self.call(limit=2)
        self.assertEqual(len(_rows(result)), 2)
        self.assertEqual((result.data["rows"], result.data["limited"]), (3, True))

    def test_a_manual_action_shows_its_users_name(self) -> None:
        rows = {r["target"]: r for r in _rows(self.call())}
        self.assertEqual(rows["light.b"]["source"], "user Ann")


class ReadArgumentsTest(DelayCase):
    def test_the_default_span_is_the_day_before_now(self) -> None:
        self.call()
        ((start, end, fallback, manual),) = self.reads
        self.assertEqual(end - start, 86400)
        self.assertEqual((fallback, manual), (10.0, True))

    def test_a_span_reaches_the_read_as_posix_times(self) -> None:
        self.call(start="2026-12-21T17:00:00Z", end="2026-12-21T19:00:00+00:00")
        self.assertEqual(self.reads, [(T0 - 3600, T0 + 3600, 10.0, True)])

    def test_a_time_with_no_offset_is_utc(self) -> None:
        self.call(start="2026-12-21T17:00:00", end="2026-12-21T19:00:00")
        self.assertEqual(self.reads[0][:2], (T0 - 3600, T0 + 3600))

    def test_the_fallback_reaches_the_read(self) -> None:
        self.call(fallback_seconds=30)
        self.assertEqual(self.reads[0][2], 30.0)

    def test_named_automations_leave_out_the_manual_actions(self) -> None:
        result = self.call(automation_ids=["automation.lamps"])
        self.assertFalse(self.reads[0][3])
        self.assertEqual([r["target"] for r in _rows(result)], ["switch.a"])
        self.assertEqual(result.data["manual_runs"], 0)

    def test_include_manual_keeps_them_with_named_automations(self) -> None:
        result = self.call(automation_ids=["automation.lamps"], include_manual=True)
        self.assertTrue(self.reads[0][3])
        self.assertEqual(
            sorted(r["target"] for r in _rows(result)), ["light.b", "switch.a"]
        )

    def test_include_manual_false_leaves_them_out(self) -> None:
        self.call(include_manual=False)
        self.assertFalse(self.reads[0][3])

    def test_target_ids_keep_only_their_rows(self) -> None:
        result = self.call(target_ids=["light.porch"])
        self.assertEqual([r["target"] for r in _rows(result)], ["light.porch"])
        self.assertEqual(
            [r["target"] for r in _rows(result, "slowest_csv")], ["light.porch"]
        )


class RefusalTest(DelayCase):
    def refused(self, **arguments: Any) -> str:
        result = self.call(**arguments)
        self.assertTrue(result.error, result.data)
        self.assertEqual(self.reads, [])
        return str(result.data["error"])

    def test_a_span_over_the_limit_refuses_unless_allowed(self) -> None:
        text = self.refused(start="2026-12-01T00:00:00Z", end="2026-12-10T00:00:00Z")
        self.assertIn("7 days", text)
        self.assertIn("allow_long_span", text)
        result = self.call(
            start="2026-12-01T00:00:00Z",
            end="2026-12-10T00:00:00Z",
            allow_long_span=True,
        )
        self.assertFalse(result.error, result.data)
        self.assertEqual(len(self.reads), 1)

    def test_a_span_of_seven_days_is_allowed(self) -> None:
        result = self.call(start="2026-12-01T00:00:00Z", end="2026-12-08T00:00:00Z")
        self.assertFalse(result.error, result.data)

    def test_the_start_must_come_before_the_end(self) -> None:
        self.assertIn(
            "before the end",
            self.refused(start="2026-12-21T19:00:00Z", end="2026-12-21T18:00:00Z"),
        )

    def test_a_time_that_does_not_parse_refuses(self) -> None:
        self.assertIn("ISO 8601", self.refused(start="not a time"))

    def test_a_home_assistant_with_no_recorder_refuses(self) -> None:
        self.hass.config.components = set()
        self.assertIn("no recorder", self.refused())

    def test_arguments_out_of_range_refuse(self) -> None:
        for arguments in (
            {"limit": 0},
            {"limit": 501},
            {"slowest": 51},
            {"fallback_seconds": 0},
            {"fallback_seconds": 61},
            {"automation_ids": []},
            {"unknown": 1},
        ):
            with self.subTest(arguments=arguments):
                self.assertIn("do not fit", self.refused(**arguments))


if __name__ == "__main__":
    unittest.main()
