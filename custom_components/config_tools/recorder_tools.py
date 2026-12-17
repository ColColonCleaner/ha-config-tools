"""Two tools that read what the recorder holds: the logbook, and the database's usage.

The logbook read sends the UI's commands logbook/get_events and, for an administrator,
logbook/get_action_calls (components/logbook/websocket_api.py in 2026.12.2), so core's
own processor builds each entry and its context. Each text in the result passes core's
log mask, which core's tool hassio__get_logs uses (components/system_log/llm.py),
because an action's data can hold a key or a code. The usage read sends core's command
recorder/database_usage (components/recorder/database_usage.py in 2026.12.2), which
counts each entity's state rows and each statistic's rows and short-term rows over the
whole database and estimates their bytes. In a span of time, it counts each entity's
state rows in the recorder's executor instead.
"""

from __future__ import annotations

from collections.abc import Callable
import csv
from dataclasses import dataclass
import datetime
import io
import json
import re
from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, llm
from homeassistant.helpers.llm import LLMContext, ToolResult

from .commands import CommandError, async_send
from .const import DOMAIN, TOOL_PREFIX
from .core_internals import internal_refusal
from .definitions import WriteRefused
from .spans import ALLOW_KEY, ALLOW_TEXT, span_refusal, span_text
from .tools import READS, CheckedTool

LOGBOOK_SPAN = datetime.timedelta(hours=1)
# The longest span that one call reads, with an entity, device or context filter and
# with none, and the longest span of a row count (Projects T0377 P21).
LOGBOOK_MAX_SPAN = datetime.timedelta(days=1)
LOGBOOK_MAX_SPAN_UNFILTERED = datetime.timedelta(hours=1)
COUNT_MAX_SPAN = datetime.timedelta(days=1)
LOGBOOK_LIMIT = 200
RANK_LIMIT = 50
# How long the ranking waits for core's database report, in seconds. Home Assistant
# gives one MCP request 60 seconds.
REPORT_TIMEOUT = 45
# The data key in which the actions of alarm_control_panel and lock take a code
# (ATTR_CODE in homeassistant/const.py). Core's log mask matches no such key, so the
# tool masks its value before that mask runs.
CODE_KEYS = frozenset({"code"})
MASK = "***"
LOGBOOK_COLUMNS = (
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
)
ENTITY_COLUMNS = ("entity_id", "rows", "states_bytes", "attributes_bytes")
# The keys of one statistic in core's report (StatisticUsage in
# components/recorder/database_usage.py of 2026.12.2), as the CSV columns.
STATISTIC_COLUMNS = (
    "statistic_id",
    "source",
    "statistics",
    "statistics_short_term",
    "statistics_bytes",
    "statistics_short_term_bytes",
)
INCLUDES = ("entities", "statistics", "both")
ORDERS = ("rows", "bytes")
# The source of a statistic that the recorder makes from an entity's states. Each
# other source is the integration that imports an external statistic.
RECORDER_SOURCE = "recorder"
# An entity ID has a dot after its domain, and an external statistic's ID a colon.
DOMAIN_END = re.compile(r"[.:]")
TIME_TEXT = "A time is ISO 8601 text, such as 2026-12-11T21:00:00Z"
LOGBOOK_TEXTS = {
    "start": (
        "The span's start, as ISO 8601 time, such as 2026-12-11T21:00:00Z. A time with "
        "no offset is UTC. The default is one hour before the end. The span is at "
        f"most {span_text(LOGBOOK_MAX_SPAN)} with entity IDs, device IDs or a context "
        f"ID, and {span_text(LOGBOOK_MAX_SPAN_UNFILTERED)} with none, unless "
        f"{ALLOW_KEY} is true."
    ),
    ALLOW_KEY: ALLOW_TEXT,
    "end": "The span's end, as ISO 8601 time. The default is now.",
    "entity_ids": (
        "Only the entries of these entities, from 1 to 50. Core's logbook leaves out "
        "an entity whose state changes continuously, such as a sensor with a unit or "
        "a state class."
    ),
    "device_ids": "Only the entries of these devices' entities, from 1 to 50.",
    "context_id": (
        "Only the entries that one context caused, such as one automation run. An "
        "automation's entry and an action call give their context ID. It takes no "
        "entity IDs and no device IDs."
    ),
    "include_action_calls": (
        "True to add each action call in the span, with its data, as core records it. "
        "With entity IDs or device IDs, only the calls whose data names one of them, "
        "and with a context ID, only that context's calls. Each value of a key that "
        "names a secret, such as password, token or code, shows as ***. Only an "
        "administrator gets the action calls."
    ),
    "newest_first": "True to give the newest rows first.",
    "limit": (
        f"The most rows to return, from 1 to 2000. The default is {LOGBOOK_LIMIT}."
    ),
}
USAGE_TEXTS = {
    "include": (
        "What to rank: entities, statistics or both. The default is both with "
        "whole_database, and entities with a start, because a span counts the state "
        "rows only."
    ),
    "order_by": (
        "rows or bytes, largest first. The default is rows: an entity's state rows, "
        "or a statistic's rows and short-term rows together. bytes ranks by the sum "
        "of the byte columns, and it needs whole_database."
    ),
    "start": (
        "The span's start, as ISO 8601 time. The tool counts each entity's state rows "
        "in the span. A call needs a start or whole_database. The span is at most "
        f"{span_text(COUNT_MAX_SPAN)}, unless {ALLOW_KEY} is true."
    ),
    ALLOW_KEY: ALLOW_TEXT,
    "whole_database": (
        "True to read core's database report, which counts the rows over the whole "
        "database and gives their bytes, the tables' bytes and the statistics. On a "
        "large database the report can run for minutes, longer than one call waits. "
        "It takes no start. A call needs a start or whole_database."
    ),
    "end": "The span's end, as ISO 8601 time, with a start only. The default is now.",
    "domain": (
        "Only the entities in this domain, such as sensor, and only the statistics "
        "whose ID starts with it before a dot or a colon."
    ),
    "integration": (
        "Only the entities that this integration gives, such as esphome. A statistic "
        "of an entity takes its entity's integration, and an external statistic takes "
        "its source."
    ),
    "unit": (
        "Only the entities with this unit of measurement now, such as W, and only the "
        "statistics of such entities."
    ),
    "device_class": (
        "Only the entities with this device class now, such as voltage, and only the "
        "statistics of such entities."
    ),
    "entity_ids": (
        "Only these entities, and only the statistics with these IDs, from 1 to 200. "
        "The statistic of an entity has the entity ID as its ID."
    ),
    "only_states": (
        "Count only the state rows with one of these states, such as unavailable. It "
        "needs a start."
    ),
    "refresh": (
        "True to ask core for a new database report. Core keeps its last report for "
        "one hour, and gives a report younger than one minute again. It needs "
        "whole_database."
    ),
    "limit": (
        f"The most rows to return for the entities and for the statistics each, from "
        f"1 to 1000. The default is {RANK_LIMIT}."
    ),
}


def _refused(text: str) -> ToolResult:
    return ToolResult(data={"error": text}, error=True)


def _user_id(llm_context: LLMContext) -> str | None:
    context = llm_context.context
    return context.user_id if context else None


def _utc(text: str) -> datetime.datetime:
    """Return an ISO 8601 time as UTC. A time with no offset is UTC."""
    moment = datetime.datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.UTC)
    return moment.astimezone(datetime.UTC)


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _when(value: Any) -> str:
    """Return the logbook's POSIX time as ISO 8601 text in UTC."""
    if value is None:
        return ""
    return datetime.datetime.fromtimestamp(float(value), datetime.UTC).isoformat()


def without_codes(value: Any) -> Any:
    """Return action data with each value of a code key as the mask."""
    if isinstance(value, dict):
        return {
            key: MASK if str(key).casefold() in CODE_KEYS else without_codes(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [without_codes(item) for item in value]
    return value


def _named(data: dict[str, Any], key: str) -> set[str]:
    """Return the IDs that an action's data names under one key, a text or a list."""
    given = data.get(key)
    if isinstance(given, str):
        return {given}
    if isinstance(given, list):
        return {str(item) for item in given}
    return set()


def call_wanted(call: dict[str, Any], arguments: dict[str, Any]) -> bool:
    """Return whether one action call passes the logbook filters that a call sets."""
    if "context_id" in arguments:
        return bool(call.get("context_id") == arguments["context_id"])
    entities = set(arguments.get("entity_ids", []))
    devices = set(arguments.get("device_ids", []))
    if not entities and not devices:
        return True
    data = call.get("service_data") or {}
    return bool(
        _named(data, "entity_id") & entities or _named(data, "device_id") & devices
    )


class GetLogbookTool(CheckedTool):
    """Return the logbook's entries, and optionally the action calls, as CSV text."""

    name = f"{TOOL_PREFIX}get_logbook"
    title = "Get logbook"
    description = (
        "Returns the logbook entries in a span of time as CSV text, as core's logbook "
        "builds them: state changes, automation and script runs, and logbook messages. "
        "Each row has its time, its kind, the entity, the state or the message, and "
        "what caused it: the user's ID and name, the event type, the domain and the "
        "action, the entity and its state, and the automation's name and trigger. With "
        "include_action_calls, the rows also hold each action call with its data, and "
        "an automation run's context ID finds the calls that it made. Filters take "
        "entity IDs, device IDs or one context ID. Values that look like a secret show "
        "as ***. The result holds the count of rows before the limit. A span is at "
        f"most {span_text(LOGBOOK_MAX_SPAN)} with a filter and "
        f"{span_text(LOGBOOK_MAX_SPAN_UNFILTERED)} with none, because core reads each "
        f"entry of the span, and {ALLOW_KEY} lifts that limit only when the user "
        "explicitly allowed it."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            probatio.Optional("start", description=LOGBOOK_TEXTS["start"]): str,
            probatio.Optional("end", description=LOGBOOK_TEXTS["end"]): str,
            probatio.Optional(ALLOW_KEY, description=LOGBOOK_TEXTS[ALLOW_KEY]): bool,
            probatio.Optional(
                "entity_ids", description=LOGBOOK_TEXTS["entity_ids"]
            ): probatio.All([str], probatio.Length(min=1, max=50)),
            probatio.Optional(
                "device_ids", description=LOGBOOK_TEXTS["device_ids"]
            ): probatio.All([str], probatio.Length(min=1, max=50)),
            probatio.Optional(
                "context_id", description=LOGBOOK_TEXTS["context_id"]
            ): str,
            probatio.Optional(
                "include_action_calls",
                description=LOGBOOK_TEXTS["include_action_calls"],
            ): bool,
            probatio.Optional(
                "newest_first", description=LOGBOOK_TEXTS["newest_first"]
            ): bool,
            probatio.Optional(
                "limit", description=LOGBOOK_TEXTS["limit"]
            ): probatio.All(int, probatio.Range(min=1, max=2000)),
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Send core's logbook commands, and return the masked rows."""
        if "logbook" not in hass.config.components:
            return _refused("Home Assistant runs no logbook, so it holds no entry.")
        if "context_id" in arguments and (
            "entity_ids" in arguments or "device_ids" in arguments
        ):
            return _refused(
                "A context ID takes no entity IDs and no device IDs, as in core's "
                "logbook."
            )
        try:
            end = (
                _utc(arguments["end"])
                if "end" in arguments
                else datetime.datetime.now(datetime.UTC)
            )
            start = (
                _utc(arguments["start"]) if "start" in arguments else end - LOGBOOK_SPAN
            )
        except ValueError as error:
            return _refused(f"{TIME_TEXT}: {error}")
        if start >= end:
            return _refused("The start must come before the end.")
        filtered = any(
            key in arguments for key in ("entity_ids", "device_ids", "context_id")
        )
        longest = LOGBOOK_MAX_SPAN if filtered else LOGBOOK_MAX_SPAN_UNFILTERED
        if refusal := span_refusal(start, end, longest, arguments):
            return _refused(refusal)
        try:
            from homeassistant.components.system_log.llm import (
                _mask_secrets as core_mask,
            )
        except ImportError as error:
            return _refused(str(internal_refusal("Core's log mask", error)))
        mask: Callable[[str], str] = core_mask
        span = {"start_time": start.isoformat(), "end_time": end.isoformat()}
        message: dict[str, Any] = {"type": "logbook/get_events", **span}
        for key in ("entity_ids", "device_ids", "context_id"):
            if key in arguments:
                message[key] = arguments[key]
        user_id = _user_id(llm_context)
        try:
            entries: list[dict[str, Any]] = (
                await async_send(hass, user_id, message) or []
            )
            calls: list[dict[str, Any]] = []
            if arguments.get("include_action_calls") is True:
                found = await async_send(
                    hass, user_id, {"type": "logbook/get_action_calls", **span}
                )
                calls = [call for call in found or [] if call_wanted(call, arguments)]
        except WriteRefused as error:
            return _refused(str(error))
        names: dict[str, str] = {}
        for item in (*entries, *calls):
            user = item.get("context_user_id")
            if user and user not in names:
                found_user = await hass.auth.async_get_user(user)
                names[user] = getattr(found_user, "name", None) or ""
        rows: list[tuple[float, list[str]]] = []
        for entry in entries:
            rows.append((float(entry.get("when") or 0), _entry_row(entry, names)))
        for call in calls:
            rows.append((float(call.get("when") or 0), _call_row(call, names)))
        rows.sort(
            key=lambda pair: pair[0], reverse=arguments.get("newest_first") is True
        )
        limit: int = arguments.get("limit", LOGBOOK_LIMIT)
        text = io.StringIO()
        writer = csv.writer(text, lineterminator="\n")
        writer.writerow(LOGBOOK_COLUMNS)
        for _time, cells in rows[:limit]:
            writer.writerow([mask(cell) for cell in cells])
        data: dict[str, Any] = {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "count": len(rows),
            "limited": len(rows) > limit,
            "csv": text.getvalue(),
        }
        return ToolResult(data=data)


def _context_cells(item: dict[str, Any], names: dict[str, str]) -> list[str]:
    """Return the context columns, from context_id on, for one entry or call."""
    user = item.get("context_user_id")
    return [
        _text(item.get("context_id")),
        _text(user),
        names.get(user, "") if user else "",
        _text(item.get("context_event_type")),
        _text(item.get("context_domain")),
        _text(item.get("context_service")),
        _text(item.get("context_entity_id")),
        _text(item.get("context_state")),
        _text(item.get("context_name")),
        _text(item.get("context_source") or item.get("context_message")),
    ]


def _entry_row(entry: dict[str, Any], names: dict[str, str]) -> list[str]:
    return [
        _when(entry.get("when")),
        "entry",
        _text(entry.get("entity_id")),
        _text(entry.get("state")),
        _text(entry.get("name")),
        _text(entry.get("message")),
        _text(entry.get("source")),
        _text(entry.get("domain")),
        "",
        "",
        *_context_cells(entry, names),
    ]


def _call_row(call: dict[str, Any], names: dict[str, str]) -> list[str]:
    domain = _text(call.get("domain"))
    data = json.dumps(
        without_codes(call.get("service_data") or {}), ensure_ascii=False, default=str
    )
    return [
        _when(call.get("when")),
        "action_call",
        "",
        "",
        "",
        "",
        "",
        domain,
        f"{domain}.{_text(call.get('service'))}",
        data,
        *_context_cells(call, names),
    ]


class GetRecorderUsageTool(CheckedTool):
    """Rank the entities and the statistics by what they use in the recorder's database."""

    name = f"{TOOL_PREFIX}get_recorder_usage"
    title = "Get recorder usage"
    description = (
        "Ranks what uses the recorder's database, largest first, as CSV text: the "
        "entities by their state rows and bytes, and the statistics by their rows, "
        "short-term rows and bytes. A call needs a start or whole_database. With a "
        "start, it counts each entity's state rows in that span, optionally only the "
        "rows with given states such as unavailable, and gives no bytes and no "
        "statistics. With whole_database, it reads core's database report "
        "recorder/database_usage, which counts the rows over the whole database and "
        "estimates their bytes, and the result also holds the database's total_bytes, "
        "free_bytes and wal_bytes, and the bytes of each table. On a large database "
        "that report can run for minutes, so ask for it only when the bytes or the "
        f"statistics are needed. A span is at most {span_text(COUNT_MAX_SPAN)}, and "
        f"{ALLOW_KEY} lifts that limit only when the user explicitly allowed it. The "
        "entities' CSV has the columns entity_id, rows, states_bytes and "
        "attributes_bytes. The statistics' CSV has the columns statistic_id, source, "
        "statistics, statistics_short_term, statistics_bytes and "
        "statistics_short_term_bytes. include picks entities, statistics or both, and "
        "order_by picks rows or bytes. Filters take a domain, an integration, a unit, "
        "a device class and IDs, and combine with AND. Each part holds its count "
        "before the limit, and limited, which is true when the limit cut rows."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            **{
                probatio.Optional(key, description=USAGE_TEXTS[key]): str
                for key in (
                    "include",
                    "order_by",
                    "start",
                    "end",
                    "domain",
                    "integration",
                    "unit",
                    "device_class",
                )
            },
            probatio.Optional(
                "entity_ids", description=USAGE_TEXTS["entity_ids"]
            ): probatio.All([str], probatio.Length(min=1, max=200)),
            probatio.Optional(
                "only_states", description=USAGE_TEXTS["only_states"]
            ): probatio.All([str], probatio.Length(min=1, max=20)),
            probatio.Optional(
                "whole_database", description=USAGE_TEXTS["whole_database"]
            ): bool,
            probatio.Optional(ALLOW_KEY, description=USAGE_TEXTS[ALLOW_KEY]): bool,
            probatio.Optional("refresh", description=USAGE_TEXTS["refresh"]): bool,
            probatio.Optional("limit", description=USAGE_TEXTS["limit"]): probatio.All(
                int, probatio.Range(min=1, max=1000)
            ),
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Read the rows from core's report or from a count, and rank them."""
        if "recorder" not in hass.config.components:
            return _refused(
                "Home Assistant runs no recorder, so it holds no state row."
            )
        span = "start" in arguments
        whole = arguments.get("whole_database") is True
        if span and whole:
            return _refused(
                "A start counts the state rows in a span, and whole_database reads "
                "core's report over the whole database. Give one of them."
            )
        if not span and not whole:
            return _refused(
                "Give a start, to count each entity's state rows from that time, or "
                "whole_database true, for core's report over the whole database with "
                "bytes and statistics, which can run for minutes on a large database."
            )
        include: str = arguments.get("include", "entities" if span else "both")
        if include not in INCLUDES:
            return _refused(f"include is one of {', '.join(INCLUDES)}.")
        order: str = arguments.get("order_by", "rows")
        if order not in ORDERS:
            return _refused(f"order_by is one of {', '.join(ORDERS)}.")
        limit: int = arguments.get("limit", RANK_LIMIT)
        data: dict[str, Any]
        if span:
            if arguments.get("refresh") is True:
                return _refused(
                    "refresh asks for core's report over the whole database, and a "
                    "span counts its rows at each call. Give whole_database in place "
                    "of the start, or no refresh."
                )
            if include != "entities":
                return _refused(
                    "A span counts the entities' state rows only, and core counts no "
                    "statistic rows in a span. With a start, include takes entities."
                )
            if order != "rows":
                return _refused(
                    "A count in a span gives no bytes. Give whole_database in place of "
                    "the start to rank by bytes."
                )
            try:
                start = _utc(arguments["start"])
                end = (
                    _utc(arguments["end"])
                    if "end" in arguments
                    else datetime.datetime.now(datetime.UTC)
                )
            except ValueError as error:
                return _refused(f"{TIME_TEXT}: {error}")
            if start >= end:
                return _refused("The start must come before the end.")
            if refusal := span_refusal(start, end, COUNT_MAX_SPAN, arguments):
                return _refused(refusal)
            # The recorder is optional, so its modules load only at a call.
            from homeassistant.helpers.recorder import get_instance

            from .recorder_counts import count_state_rows

            found: dict[str, int] = await get_instance(hass).async_add_executor_job(
                count_state_rows,
                hass,
                start.timestamp(),
                end.timestamp(),
                list(arguments.get("only_states", [])),
            )
            items = [
                Ranked(entity_id, [entity_id, rows, "", ""], rows, 0)
                for entity_id, rows in found.items()
                if usage_wanted(hass, entity_id, arguments)
            ]
            data = {
                "source": "count",
                "start": start.isoformat(),
                "end": end.isoformat(),
                "entities": ranked_part(ENTITY_COLUMNS, items, order, limit, {}),
            }
            return ToolResult(data=data)
        if "end" in arguments:
            return _refused("An end needs a start.")
        if ALLOW_KEY in arguments:
            return _refused(
                f"{ALLOW_KEY} lifts the limit of a span, and whole_database reads no "
                "span. Give it with a start only."
            )
        if "only_states" in arguments:
            return _refused(
                "only_states needs a start: core's database report counts each "
                "entity's rows with no regard to their states."
            )
        try:
            report = await _async_report(
                hass, _user_id(llm_context), arguments.get("refresh") is True
            )
        except WriteRefused as error:
            return _refused(str(error))
        data = {
            "source": "recorder/database_usage",
            **{
                key: report.get(key)
                for key in (
                    "generated_at",
                    "total_bytes",
                    "free_bytes",
                    "wal_bytes",
                    "tables",
                )
            },
        }
        if include in ("entities", "both"):
            data["entities"] = _entity_part(hass, report, arguments, order, limit)
        if include in ("statistics", "both"):
            data["statistics"] = _statistic_part(hass, report, arguments, order, limit)
        return ToolResult(data=data)


@dataclass(frozen=True, slots=True)
class Ranked:
    """One row of a ranking: its ID, its CSV cells, its row count and its bytes."""

    key: str
    cells: list[Any]
    rows: int
    bytes: int


def _number(value: Any) -> int:
    """Return a count or a byte figure of core's report, with None as 0."""
    return int(value or 0)


def ranked_part(
    columns: tuple[str, ...],
    items: list[Ranked],
    order: str,
    limit: int,
    extra: dict[str, Any],
) -> dict[str, Any]:
    """Return one part of the result: its count, its extra keys, and its CSV text."""
    ordered = sorted(
        items,
        key=lambda item: (-(item.rows if order == "rows" else item.bytes), item.key),
    )
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(columns)
    for item in ordered[:limit]:
        writer.writerow([_text(cell) for cell in item.cells])
    return {
        "count": len(ordered),
        "limited": len(ordered) > limit,
        **extra,
        "csv": text.getvalue(),
    }


def _entity_part(
    hass: HomeAssistant,
    report: dict[str, Any],
    arguments: dict[str, Any],
    order: str,
    limit: int,
) -> dict[str, Any]:
    """Return the entities of core's report that pass the filters, ranked."""
    items: list[Ranked] = []
    without_entity = 0
    for row in report.get("entities") or []:
        entity_id = row.get("entity_id")
        rows = _number(row.get("states"))
        if entity_id is None:
            without_entity += rows
            continue
        if not usage_wanted(hass, entity_id, arguments):
            continue
        cells = [
            entity_id,
            rows,
            row.get("states_bytes"),
            row.get("attributes_bytes"),
        ]
        size = _number(row.get("states_bytes")) + _number(row.get("attributes_bytes"))
        items.append(Ranked(entity_id, cells, rows, size))
    return ranked_part(
        ENTITY_COLUMNS, items, order, limit, {"rows_without_entity": without_entity}
    )


def _statistic_part(
    hass: HomeAssistant,
    report: dict[str, Any],
    arguments: dict[str, Any],
    order: str,
    limit: int,
) -> dict[str, Any]:
    """Return the statistics of core's report that pass the filters, ranked."""
    items: list[Ranked] = []
    without_statistic = 0
    for row in report.get("statistics") or []:
        statistic_id = row.get("statistic_id")
        rows = _number(row.get("statistics")) + _number(
            row.get("statistics_short_term")
        )
        if statistic_id is None:
            without_statistic += rows
            continue
        if not usage_wanted(hass, statistic_id, arguments, row.get("source")):
            continue
        size = _number(row.get("statistics_bytes")) + _number(
            row.get("statistics_short_term_bytes")
        )
        cells = [row.get(column) for column in STATISTIC_COLUMNS]
        items.append(Ranked(statistic_id, cells, rows, size))
    return ranked_part(
        STATISTIC_COLUMNS,
        items,
        order,
        limit,
        {"rows_without_statistic": without_statistic},
    )


async def _async_report(
    hass: HomeAssistant, user_id: str | None, refresh: bool
) -> dict[str, Any]:
    """Return core's database report: the report in core's cache, else a new one.

    A report that takes longer than REPORT_TIMEOUT raises WriteRefused. Core then goes
    on with it and keeps it in its cache.
    """
    report: dict[str, Any] | None = None
    if not refresh:
        report = await async_send(
            hass, user_id, {"type": "recorder/database_usage", "refresh": False}
        )
    if report is None:
        try:
            report = await async_send(
                hass,
                user_id,
                {"type": "recorder/database_usage", "refresh": True},
                REPORT_TIMEOUT,
            )
        except WriteRefused as error:
            cause = error.__cause__
            if isinstance(cause, CommandError) and cause.code == "timeout":
                raise WriteRefused(
                    f"Core's database report did not end in {REPORT_TIMEOUT} seconds. "
                    "Core goes on with it and keeps the result for one hour, so a "
                    "call with no refresh after the report ends gets it."
                ) from error
            raise
    return report or {}


def usage_wanted(
    hass: HomeAssistant,
    item_id: str,
    arguments: dict[str, Any],
    source: str | None = None,
) -> bool:
    """Return whether one entity or statistic passes each filter that the call sets.

    `item_id` is an entity ID or a statistic ID, and `source` is a statistic's source.
    A statistic that the recorder makes from an entity's states has the entity ID as
    its ID, so the entity's integration, unit and device class hold for it. An
    external statistic's ID has a colon after its domain, such as `domain:name`, and
    its source names the integration that imports it.
    """
    if "entity_ids" in arguments and item_id not in arguments["entity_ids"]:
        return False
    if "domain" in arguments and DOMAIN_END.split(item_id, 1)[0] != arguments["domain"]:
        return False
    if not {"integration", "unit", "device_class"} & set(arguments):
        return True
    entry = er.async_get(hass).async_get(item_id)
    state = hass.states.get(item_id)
    attributes = state.attributes if state is not None else {}
    unit = attributes.get("unit_of_measurement") or getattr(
        entry, "unit_of_measurement", None
    )
    device_class = (
        attributes.get("device_class")
        or getattr(entry, "device_class", None)
        or getattr(entry, "original_device_class", None)
    )
    integration = (
        source
        if source not in (None, RECORDER_SOURCE)
        else getattr(entry, "platform", None)
    )
    checks = [
        arguments.get("integration") in (None, integration),
        arguments.get("unit") in (None, unit),
        arguments.get("device_class") in (None, device_class),
    ]
    return all(checks)


def recorder_tools() -> list[llm.Tool]:
    """Return one instance of each tool that reads what the recorder holds."""
    return [GetLogbookTool(), GetRecorderUsageTool()]
