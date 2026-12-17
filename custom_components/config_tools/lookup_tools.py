"""Two tools that look things up across Home Assistant: related items and state history.

The related search runs core's own search, the one that the UI's related view and the
websocket command search/related use. Core's search lists each entity ID that an
automation, a script or a scene names, also one that Home Assistant no longer holds, so
the tool marks each such entity as missing. The state history reads the recorder's states,
which no other tool reads: Home Assistant's history__get_history reads long-term
statistics only. Both tools load core's modules inside the call, because the search and
the recorder are optional components.
"""

from __future__ import annotations

import csv
import datetime
import io
import json
from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    floor_registry as fr,
    label_registry as lr,
    llm,
)
from homeassistant.helpers.llm import LLMContext, ToolResult

from .const import DOMAIN, TOOL_PREFIX
from .spans import ALLOW_KEY, ALLOW_TEXT, span_refusal, span_text
from .tools import READS, CheckedTool

ITEM_TYPES = (
    "area",
    "automation",
    "automation_blueprint",
    "config_entry",
    "device",
    "entity",
    "floor",
    "group",
    "integration",
    "label",
    "person",
    "scene",
    "script",
    "script_blueprint",
)
# The item types whose items are entity IDs, so a state gives each one its name. An
# item of these types that neither the entity registry nor the states hold is missing.
ENTITY_TYPES = frozenset({"automation", "entity", "group", "person", "scene", "script"})
RELATED_TEXTS = {
    "item_type": "The kind of item: " + ", ".join(ITEM_TYPES) + ".",
    "item_id": (
        "The item's ID: an entity ID for an entity, an automation, a script, a scene, "
        "a group or a person, a device ID, an area ID, a floor ID, a label ID, a "
        "config entry ID, an integration's domain, or a blueprint's path."
    ),
    "include_disabled_entities": "True to include disabled entities in the result.",
}
HISTORY_LIMIT = 100
HISTORY_SPAN = datetime.timedelta(days=1)
# The longest span that one call reads (Projects T0377 P21).
HISTORY_MAX_SPAN = datetime.timedelta(days=7)
HISTORY_TEXTS = {
    "entity_ids": "The entity IDs, from 1 to 50.",
    "start": (
        "The span's start, as ISO 8601 time, such as 2026-12-11T21:00:00Z. A time "
        "with no offset is UTC. The default is one day before the end. The first row "
        "of each entity is its state at the start. The span is at most "
        f"{span_text(HISTORY_MAX_SPAN)}, unless {ALLOW_KEY} is true."
    ),
    ALLOW_KEY: ALLOW_TEXT,
    "end": "The span's end, as ISO 8601 time. The default is now.",
    "exclude_states": (
        "States to leave out, such as unavailable and unknown. The tool leaves them "
        "out before it merges repeats."
    ),
    "merge_repeats": (
        "True to keep only the first row of each run of one state. With the excluded "
        "states left out, the newest row of an entity then gives the start of its "
        "current state."
    ),
    "newest_first": "True to give each entity's newest rows first.",
    "limit": (
        f"The most rows for each entity, from 1 to 1000. The default is {HISTORY_LIMIT}."
    ),
    "attributes": (
        "Attribute names to return, in a column of JSON text. With none, the rows "
        "hold no attribute."
    ),
}


def _refused(text: str) -> ToolResult:
    return ToolResult(data={"error": text}, error=True)


def _item_name(hass: HomeAssistant, item_type: str, item_id: str) -> dict[str, Any]:
    """Return one related item with its name, or with None where none is found."""
    row: dict[str, Any] = {"id": item_id, "name": None}
    if item_type in ENTITY_TYPES:
        state = hass.states.get(item_id)
        row["name"] = getattr(state, "name", None) if state is not None else None
    elif item_type == "device":
        device = dr.async_get(hass).async_get(item_id)
        if device is not None:
            row["name"] = device.name_by_user or device.name
    elif item_type == "area":
        area = ar.async_get(hass).async_get_area(item_id)
        row["name"] = area.name if area is not None else None
    elif item_type == "floor":
        floor = fr.async_get(hass).async_get_floor(item_id)
        row["name"] = floor.name if floor is not None else None
    elif item_type == "label":
        label = lr.async_get(hass).async_get_label(item_id)
        row["name"] = label.name if label is not None else None
    elif item_type == "config_entry":
        entry = hass.config_entries.async_get_entry(item_id)
        if entry is not None:
            row["name"] = entry.title
            row["domain"] = entry.domain
    return row


class FindRelatedTool(CheckedTool):
    """Return the items that core's search relates to one item."""

    name = f"{TOOL_PREFIX}find_related"
    title = "Find related items"
    description = (
        "Returns the items that Home Assistant relates to one item, by core's own "
        "search, which the UI's related view uses. For an entity, the result holds "
        "each automation, script, scene and group that names it, its device, its area, "
        "its config entry and more. For a device, an area, a floor, a label, a config "
        "entry, an integration or a blueprint, it holds what uses or holds that item. "
        "Each related item has its ID and its name where one exists. Core's search "
        "also lists each entity ID that an automation, a script or a scene names when "
        "Home Assistant no longer holds that entity. Such an item, which neither the "
        "entity registry nor the states hold, has missing true, and the result's "
        "missing_entities counts these entity IDs. Which part of an automation names "
        "the item comes from automation__get_config."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            probatio.Required("item_type", description=RELATED_TEXTS["item_type"]): str,
            probatio.Required("item_id", description=RELATED_TEXTS["item_id"]): str,
            probatio.Optional(
                "include_disabled_entities",
                description=RELATED_TEXTS["include_disabled_entities"],
            ): bool,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Run core's search, and return each related item with its name."""
        item_type: str = arguments["item_type"]
        if item_type not in ITEM_TYPES:
            return _refused(f"An item type is one of {', '.join(ITEM_TYPES)}.")
        # The search component is optional, so its module loads only at a call.
        from homeassistant.components.search import ItemType, Searcher
        from homeassistant.helpers.entity import entity_sources

        searcher = Searcher(
            hass,
            entity_sources(hass),
            include_disabled_entities=arguments.get("include_disabled_entities")
            is True,
        )
        found = searcher.async_search(ItemType(item_type), arguments["item_id"])
        related = {
            str(kind): [_item_name(hass, str(kind), item) for item in sorted(items)]
            for kind, items in sorted(found.items(), key=lambda pair: str(pair[0]))
        }
        registry = er.async_get(hass)
        missing: set[str] = set()
        for kind, rows in related.items():
            if kind not in ENTITY_TYPES:
                continue
            for row in rows:
                if (
                    registry.async_get(row["id"]) is None
                    and hass.states.get(row["id"]) is None
                ):
                    row["missing"] = True
                    missing.add(row["id"])
        data: dict[str, Any] = {
            "item_type": item_type,
            "item_id": arguments["item_id"],
            "related": related,
            "missing_entities": len(missing),
        }
        return ToolResult(data=data)


def _time(text: str) -> datetime.datetime:
    """Return an ISO 8601 time as UTC. A time with no offset is UTC."""
    moment = datetime.datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.UTC)
    return moment.astimezone(datetime.UTC)


def history_rows(
    states: list[Any],
    exclude: frozenset[str],
    merge: bool,
    newest_first: bool,
    limit: int,
) -> tuple[list[Any], int]:
    """Return the states that the filters keep, at most `limit`, and the count kept."""
    kept = [state for state in states if state.state not in exclude]
    if merge:
        runs: list[Any] = []
        for state in kept:
            if runs and runs[-1].state == state.state:
                continue
            runs.append(state)
        kept = runs
    if newest_first:
        kept = kept[::-1]
    return kept[:limit], len(kept)


class GetStateHistoryTool(CheckedTool):
    """Return the recorder's state history of entities, as CSV text."""

    name = f"{TOOL_PREFIX}get_state_history"
    title = "Get state history"
    description = (
        "Returns the states that the recorder holds for entities in a span of time, as "
        "CSV text with the columns entity_id, state and last_changed, and a column "
        "attributes when the call names attributes. Each change counts, not only "
        "the significant ones. Filters leave out states and merge runs of one state, "
        "so a call finds, for example, when each sensor's current state started. The "
        "result also holds each entity's count of rows after the filters. Home "
        "Assistant's history__get_history reads long-term statistics, and this tool "
        "reads the states. A span is at most "
        f"{span_text(HISTORY_MAX_SPAN)}, because the read takes each row of the span, "
        f"and {ALLOW_KEY} lifts that limit only when the user explicitly allowed it."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            probatio.Required(
                "entity_ids", description=HISTORY_TEXTS["entity_ids"]
            ): probatio.All([str], probatio.Length(min=1, max=50)),
            probatio.Optional("start", description=HISTORY_TEXTS["start"]): str,
            probatio.Optional("end", description=HISTORY_TEXTS["end"]): str,
            probatio.Optional(ALLOW_KEY, description=HISTORY_TEXTS[ALLOW_KEY]): bool,
            probatio.Optional(
                "exclude_states", description=HISTORY_TEXTS["exclude_states"]
            ): [str],
            probatio.Optional(
                "merge_repeats", description=HISTORY_TEXTS["merge_repeats"]
            ): bool,
            probatio.Optional(
                "newest_first", description=HISTORY_TEXTS["newest_first"]
            ): bool,
            probatio.Optional(
                "limit", description=HISTORY_TEXTS["limit"]
            ): probatio.All(int, probatio.Range(min=1, max=1000)),
            probatio.Optional("attributes", description=HISTORY_TEXTS["attributes"]): [
                str
            ],
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Read the states in the recorder's executor, and return the filtered rows."""
        if "recorder" not in hass.config.components:
            return _refused(
                "Home Assistant runs no recorder, so it holds no state history."
            )
        try:
            end = (
                _time(arguments["end"])
                if "end" in arguments
                else datetime.datetime.now(datetime.UTC)
            )
            start = (
                _time(arguments["start"])
                if "start" in arguments
                else end - HISTORY_SPAN
            )
        except ValueError as error:
            return _refused(
                f"A time is ISO 8601 text, such as 2026-12-11T21:00:00Z: {error}"
            )
        if start >= end:
            return _refused("The start must come before the end.")
        if refusal := span_refusal(start, end, HISTORY_MAX_SPAN, arguments):
            return _refused(refusal)
        entity_ids: list[str] = list(dict.fromkeys(arguments["entity_ids"]))
        names: list[str] = arguments.get("attributes", [])
        # The recorder is optional, so its modules load only at a call.
        from homeassistant.components.recorder.history import get_significant_states
        from homeassistant.helpers.recorder import get_instance

        def read() -> dict[str, list[Any]]:
            found: dict[str, list[Any]] = get_significant_states(
                hass,
                start,
                end,
                entity_ids,
                include_start_time_state=True,
                significant_changes_only=False,
                minimal_response=False,
                no_attributes=not names,
            )
            return found

        found = await get_instance(hass).async_add_executor_job(read)
        text = io.StringIO()
        writer = csv.writer(text, lineterminator="\n")
        writer.writerow(
            ["entity_id", "state", "last_changed", *(["attributes"] if names else [])]
        )
        counts: dict[str, int] = {}
        for entity_id in entity_ids:
            rows, counts[entity_id] = history_rows(
                list(found.get(entity_id, [])),
                frozenset(arguments.get("exclude_states", [])),
                arguments.get("merge_repeats") is True,
                arguments.get("newest_first") is True,
                arguments.get("limit", HISTORY_LIMIT),
            )
            for state in rows:
                row = [entity_id, state.state, state.last_changed.isoformat()]
                if names:
                    kept = {
                        key: state.attributes[key]
                        for key in names
                        if key in state.attributes
                    }
                    row.append(json.dumps(kept, ensure_ascii=False, default=str))
                writer.writerow(row)
        data: dict[str, Any] = {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "counts": counts,
            "csv": text.getvalue(),
        }
        return ToolResult(data=data)


def lookup_tools() -> list[llm.Tool]:
    """Return one instance of each tool that looks things up across Home Assistant."""
    return [FindRelatedTool(), GetStateHistoryTool()]
