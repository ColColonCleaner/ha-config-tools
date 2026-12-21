"""One tool that reports how long Home Assistant takes from a trigger to its actions.

The report comes from the recorder: each automation run, and each manual action with a
user, joined by context to the calls that it made and to the state changes of the
targets. `delay_report.py` holds the arithmetic, and `delay_rows.py` reads the recorder.
The tool loads `delay_rows.py` only inside a call, because the recorder is optional.
"""

from __future__ import annotations

import csv
import datetime
import io
from typing import Any
import zoneinfo

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.llm import LLMContext, ToolResult

from .const import DOMAIN, TOOL_PREFIX
from .delay_report import MANUAL, Report, build_report
from .spans import ALLOW_KEY, ALLOW_TEXT, span_refusal, span_text
from .tools import READS, CheckedTool

DELAY_SPAN = datetime.timedelta(days=1)
DELAY_MAX_SPAN = datetime.timedelta(days=7)
DELAY_LIMIT = 50
DELAY_SLOWEST = 5
DELAY_FALLBACK = 10
DELAY_TEXTS = {
    "start": (
        "The start of the span, as ISO 8601 text. A time with no offset is UTC. The "
        f"default is {span_text(DELAY_SPAN)} before the end."
    ),
    "end": "The end of the span, as ISO 8601 text. The default is now.",
    ALLOW_KEY: ALLOW_TEXT,
    "automation_ids": (
        "Only the runs of these automations, as entity IDs such as "
        "automation.sample_lights. A call with the list leaves out the manual actions "
        "unless include_manual is true."
    ),
    "target_ids": "Only the rows for these target entity IDs.",
    "include_manual": (
        "False to leave out the manual actions, which are the calls of a user, such as "
        "a slider or a button in the UI. The default is true, unless the call names "
        "automation_ids."
    ),
    "fallback_seconds": (
        "How long after a call a target's first change of state still counts as the "
        "call's effect, for a target with no change that carries the run's context. From "
        f"1 to 60. The default is {DELAY_FALLBACK}."
    ),
    "limit": (
        f"The most rows of figures, from 1 to 500, slowest first. The default is {DELAY_LIMIT}."
    ),
    "slowest": (
        "The count of the slowest single runs to list, from 0 to 50. "
        f"The default is {DELAY_SLOWEST}."
    ),
}
FIGURE_COLUMNS = [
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
]
SLOWEST_COLUMNS = [
    "time",
    "source",
    "automation",
    "target",
    "total_ms",
    "ha_ms",
    "device_ms",
]


def _refused(text: str) -> ToolResult:
    return ToolResult(data={"error": text}, error=True)


def _time(text: str) -> datetime.datetime:
    """Return an ISO 8601 time as UTC. A time with no offset is UTC."""
    moment = datetime.datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.UTC)
    return moment.astimezone(datetime.UTC)


def _zone(name: Any) -> datetime.tzinfo:
    """Return the instance's time zone, or UTC when the name is unknown."""
    try:
        return zoneinfo.ZoneInfo(str(name))
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        return datetime.UTC


def _texts(report: Report, zone: datetime.tzinfo, limit: int) -> dict[str, Any]:
    """Return the report's two CSV texts and its counts."""
    figures = io.StringIO()
    writer = csv.writer(figures, lineterminator="\n")
    writer.writerow(FIGURE_COLUMNS)
    for row in report.figures[:limit]:
        writer.writerow(
            [
                row.source,
                row.automation,
                row.target,
                row.runs,
                row.p50,
                row.p90,
                row.longest,
                row.ha_p90,
                row.device_p90,
                row.unchanged,
            ]
        )
    slowest = io.StringIO()
    writer = csv.writer(slowest, lineterminator="\n")
    writer.writerow(SLOWEST_COLUMNS)
    for sample in report.slowest:
        moment = datetime.datetime.fromtimestamp(sample.t, zone)
        writer.writerow(
            [
                moment.isoformat(timespec="milliseconds"),
                sample.source,
                sample.automation,
                sample.target,
                round(sample.total * 1000),
                round(sample.ha * 1000),
                round(sample.device * 1000),
            ]
        )
    return {
        "rows": len(report.figures),
        "limited": len(report.figures) > limit,
        "csv": figures.getvalue(),
        "slowest_csv": slowest.getvalue(),
    }


class GetDelayReportTool(CheckedTool):
    """Return the delay from each trigger to its targets' changes, from the recorder."""

    name = f"{TOOL_PREFIX}get_delay_report"
    title = "Get delay report"
    description = (
        "Reports how long Home Assistant takes from a trigger until the targets of its "
        "actions change, from the recorder, as CSV text. It has one row for each "
        "source, automation and target, with the count of runs and the delay's median "
        "(p50), 90th percentile (p90) and longest, in milliseconds, by the nearest-rank "
        "method. The source is the entity whose state change started an automation run, "
        "or the trigger's description when no such change exists, or the user of a "
        "manual action. The delay runs from the trigger's state change to the target's "
        "first change. The columns ha_p90_ms and device_p90_ms split it: Home Assistant's "
        "part runs from the trigger to the call that names the target, and the device's "
        "part runs from that call to the change. Their percentiles do not add up to "
        "p90_ms. A target that does not change in a run counts in the column unchanged. "
        "The result lists the slowest single runs in the instance's time zone. The "
        "recorder holds neither the time from a motion to its device's report, nor the "
        "panel that a person used. A group and its members, and a switch that a light "
        "wraps, have a row each. The rows come slowest first by p90_ms, and the read "
        f"covers a span of at most {span_text(DELAY_MAX_SPAN)}, because it takes each "
        f"row of the span. {ALLOW_KEY} lifts that limit only when the user explicitly "
        "allowed it."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            probatio.Optional("start", description=DELAY_TEXTS["start"]): str,
            probatio.Optional("end", description=DELAY_TEXTS["end"]): str,
            probatio.Optional(ALLOW_KEY, description=DELAY_TEXTS[ALLOW_KEY]): bool,
            probatio.Optional(
                "automation_ids", description=DELAY_TEXTS["automation_ids"]
            ): probatio.All([str], probatio.Length(min=1, max=50)),
            probatio.Optional(
                "target_ids", description=DELAY_TEXTS["target_ids"]
            ): probatio.All([str], probatio.Length(min=1, max=50)),
            probatio.Optional(
                "include_manual", description=DELAY_TEXTS["include_manual"]
            ): bool,
            probatio.Optional(
                "fallback_seconds", description=DELAY_TEXTS["fallback_seconds"]
            ): probatio.All(int, probatio.Range(min=1, max=60)),
            probatio.Optional("limit", description=DELAY_TEXTS["limit"]): probatio.All(
                int, probatio.Range(min=1, max=500)
            ),
            probatio.Optional(
                "slowest", description=DELAY_TEXTS["slowest"]
            ): probatio.All(int, probatio.Range(min=0, max=50)),
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Read the recorder in its executor, join the rows, and return the figures."""
        if "recorder" not in hass.config.components:
            return _refused("Home Assistant runs no recorder, so it holds no delays.")
        try:
            end = (
                _time(arguments["end"])
                if "end" in arguments
                else datetime.datetime.now(datetime.UTC)
            )
            start = (
                _time(arguments["start"]) if "start" in arguments else end - DELAY_SPAN
            )
        except ValueError as error:
            return _refused(
                f"A time is ISO 8601 text, such as 2026-12-11T21:00:00Z: {error}"
            )
        if start >= end:
            return _refused("The start must come before the end.")
        if refusal := span_refusal(start, end, DELAY_MAX_SPAN, arguments):
            return _refused(refusal)
        automations = set(arguments.get("automation_ids", []))
        targets = set(arguments.get("target_ids", []))
        manual = arguments.get("include_manual", not automations) is True
        fallback = float(arguments.get("fallback_seconds", DELAY_FALLBACK))
        # The recorder is optional, so its modules load only at a call.
        from homeassistant.helpers.recorder import get_instance

        from .delay_rows import read_delay_rows

        def read() -> Any:
            return read_delay_rows(
                hass, start.timestamp(), end.timestamp(), fallback, manual
            )

        runs, calls, changes, triggers = await get_instance(
            hass
        ).async_add_executor_job(read)
        if automations:
            runs = [
                r
                for r in runs
                if r.automation in automations or (manual and r.automation == MANUAL)
            ]
        users: dict[str, str] = {}
        for run in runs:
            if run.user_id is not None and run.user_id not in users:
                user = await hass.auth.async_get_user(run.user_id)
                if user is not None and user.name:
                    users[run.user_id] = str(user.name)
        report = build_report(
            runs,
            calls,
            changes,
            triggers,
            users,
            fallback,
            arguments.get("slowest", DELAY_SLOWEST),
        )
        if targets:
            report.figures = [row for row in report.figures if row.target in targets]
            report.slowest = [row for row in report.slowest if row.target in targets]
        zone = _zone(hass.config.time_zone)
        data: dict[str, Any] = {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "time_zone": str(zone),
            "runs": report.runs,
            "manual_runs": report.manual_runs,
            "samples": report.samples,
            "unchanged_targets": report.unchanged,
            **_texts(report, zone, arguments.get("limit", DELAY_LIMIT)),
        }
        return ToolResult(data=data)


def delay_tools() -> list[llm.Tool]:
    """Return one instance of each tool that reports delays."""
    return [GetDelayReportTool()]
