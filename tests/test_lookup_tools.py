"""The related search and the state history, against stand-ins for core's search and recorder."""

from __future__ import annotations

import asyncio
import datetime
from enum import StrEnum
from pathlib import Path
import sys
import tempfile
import types
from types import SimpleNamespace
from typing import Any, ClassVar
import unittest

from support import ConfigEntry, Context, Hass, RegistryEntry, ToolInput, load

const = load("const")
lookup_tools = load("lookup_tools")

UTC = datetime.UTC


class ItemType(StrEnum):
    """The item types of core's search component, 2026.12.2."""

    AREA = "area"
    AUTOMATION = "automation"
    AUTOMATION_BLUEPRINT = "automation_blueprint"
    CONFIG_ENTRY = "config_entry"
    DEVICE = "device"
    ENTITY = "entity"
    FLOOR = "floor"
    GROUP = "group"
    INTEGRATION = "integration"
    LABEL = "label"
    PERSON = "person"
    SCENE = "scene"
    SCRIPT = "script"
    SCRIPT_BLUEPRINT = "script_blueprint"


class Searcher:
    """Stand-in for core's Searcher, with fixed results and a record of each search."""

    calls: ClassVar[list[tuple[Any, ...]]] = []
    results: ClassVar[dict[str, set[str]]] = {}

    def __init__(
        self, hass: Any, sources: Any, *, include_disabled_entities: bool = False
    ) -> None:
        self.include = include_disabled_entities

    def async_search(self, item_type: ItemType, item_id: str) -> dict[str, set[str]]:
        Searcher.calls.append((item_type, item_id, self.include))
        return Searcher.results


def _install(name: str, **values: Any) -> None:
    module = sys.modules.setdefault(name, types.ModuleType(name))
    for key, value in values.items():
        setattr(module, key, value)


def _state(value: str, minute: int, **attributes: Any) -> SimpleNamespace:
    changed = datetime.datetime(2026, 12, 11, 22, minute, tzinfo=UTC)
    return SimpleNamespace(state=value, last_changed=changed, attributes=attributes)


class ToolCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.hass = Hass(Path(self._tmp.name))
        self.hass.config.components = {"recorder", "search"}
        self.hass.entries = [ConfigEntry("e-1", "shelly", "Bench Power")]
        self.hass.states = SimpleNamespace(
            get=lambda entity_id: (
                SimpleNamespace(name="Porch lights")
                if entity_id == "automation.porch"
                else None
            )
        )
        self.hass.device_registry = SimpleNamespace(async_get=lambda device_id: None)
        self.llm_context = SimpleNamespace(context=Context(user_id="user-1"))
        _install(
            "homeassistant.components.search", ItemType=ItemType, Searcher=Searcher
        )
        _install("homeassistant.helpers.entity", entity_sources=lambda hass: {})
        Searcher.calls = []
        Searcher.results = {}
        self.history: dict[str, list[Any]] = {}
        self.reads: list[dict[str, Any]] = []

        def significant(
            hass: Any, start: Any, end: Any = None, entity_ids: Any = None, **more: Any
        ) -> Any:
            self.reads.append(
                {"start": start, "end": end, "entity_ids": entity_ids, **more}
            )
            return {
                key: value for key, value in self.history.items() if key in entity_ids
            }

        async def in_executor(function: Any, *args: Any) -> Any:
            return function(*args)

        _install(
            "homeassistant.components.recorder.history",
            get_significant_states=significant,
        )
        _install(
            "homeassistant.helpers.recorder",
            get_instance=lambda hass: SimpleNamespace(
                async_add_executor_job=in_executor
            ),
        )

    def call(self, tool: Any, **arguments: Any) -> Any:
        tool_input = ToolInput(tool.name, arguments)
        return asyncio.run(tool().async_call(self.hass, tool_input, self.llm_context))


class FrameTest(unittest.TestCase):
    def test_tools_read_only_and_name_the_integration(self) -> None:
        tools = lookup_tools.lookup_tools()
        self.assertEqual(
            [tool.name for tool in tools],
            ["config_tools__find_related", "config_tools__get_state_history"],
        )
        for tool in tools:
            self.assertEqual(tool.integration, const.DOMAIN)
            self.assertIs(tool.annotations.read_only, True)


class RelatedTest(ToolCase):
    """The related search."""

    def test_passes_the_item_and_names_each_result(self) -> None:
        Searcher.results = {
            "automation": {"automation.porch"},
            "config_entry": {"e-1"},
            "device": {"d-gone"},
        }
        result = self.call(
            lookup_tools.FindRelatedTool,
            item_type="entity",
            item_id="light.porch",
            include_disabled_entities=True,
        )
        self.assertFalse(result.error, result.data)
        self.assertEqual(Searcher.calls, [(ItemType.ENTITY, "light.porch", True)])
        self.assertEqual(
            result.data["related"],
            {
                "automation": [{"id": "automation.porch", "name": "Porch lights"}],
                "config_entry": [
                    {"id": "e-1", "name": "Bench Power", "domain": "shelly"}
                ],
                "device": [{"id": "d-gone", "name": None}],
            },
        )
        self.assertEqual(result.data["missing_entities"], 0)

    def test_marks_each_entity_that_registry_and_states_lack(self) -> None:
        # Core's search lists each entity ID that an automation names, also one that
        # Home Assistant no longer holds (components/search/__init__.py, 2026.12.2).
        self.hass.entity_registry.entries.append(
            RegistryEntry("sensor.example_disabled", "u-1", "template")
        )
        Searcher.results = {
            "automation": {"automation.porch"},
            "entity": {
                "automation.porch",
                "light.example_gone",
                "sensor.example_disabled",
                "switch.example_gone",
            },
            "script": {"script.example_gone"},
        }
        result = self.call(
            lookup_tools.FindRelatedTool,
            item_type="automation",
            item_id="automation.example_rule",
        )
        self.assertFalse(result.error, result.data)
        related = result.data["related"]
        self.assertEqual(
            related["entity"],
            [
                {"id": "automation.porch", "name": "Porch lights"},
                {"id": "light.example_gone", "name": None, "missing": True},
                {"id": "sensor.example_disabled", "name": None},
                {"id": "switch.example_gone", "name": None, "missing": True},
            ],
        )
        self.assertEqual(
            related["script"],
            [{"id": "script.example_gone", "name": None, "missing": True}],
        )
        self.assertEqual(
            related["automation"], [{"id": "automation.porch", "name": "Porch lights"}]
        )
        # Each entity ID counts once, also when two item types list it.
        self.assertEqual(result.data["missing_entities"], 3)

    def test_description_names_the_mark_and_the_count(self) -> None:
        description = lookup_tools.FindRelatedTool().description
        self.assertIn("missing", description)
        self.assertIn("missing_entities", description)

    def test_refuses_an_unknown_item_type(self) -> None:
        result = self.call(
            lookup_tools.FindRelatedTool, item_type="widget", item_id="x"
        )
        self.assertTrue(result.error)
        self.assertEqual(Searcher.calls, [])


class HistoryTest(ToolCase):
    """The state history, with its filters."""

    def setUp(self) -> None:
        super().setUp()
        self.history = {
            "binary_sensor.door": [
                _state("off", 0),
                _state("unavailable", 1),
                _state("off", 2),
                _state("on", 3, friendly_name="Door"),
                _state("on", 4),
            ],
            "sensor.power": [_state("5", 0, unit_of_measurement="W")],
        }

    def rows(self, result: Any) -> list[str]:
        self.assertFalse(result.error, result.data)
        return result.data["csv"].splitlines()

    def test_rows_with_a_header_oldest_first(self) -> None:
        lines = self.rows(
            self.call(
                lookup_tools.GetStateHistoryTool,
                entity_ids=["binary_sensor.door"],
                start="2026-12-11T21:00:00Z",
                end="2026-12-11T23:00:00Z",
            )
        )
        self.assertEqual(lines[0], "entity_id,state,last_changed")
        self.assertEqual(lines[1], "binary_sensor.door,off,2026-12-11T22:00:00+00:00")
        self.assertEqual(len(lines), 6)
        read = self.reads[0]
        self.assertEqual(read["entity_ids"], ["binary_sensor.door"])
        self.assertEqual(read["start"], datetime.datetime(2026, 12, 11, 21, tzinfo=UTC))
        self.assertIs(read["significant_changes_only"], False)
        self.assertIs(read["no_attributes"], True)

    def test_exclude_and_merge_give_the_start_of_the_current_state(self) -> None:
        lines = self.rows(
            self.call(
                lookup_tools.GetStateHistoryTool,
                entity_ids=["binary_sensor.door"],
                start="2026-12-11T21:00:00Z",
                end="2026-12-11T23:00:00Z",
                exclude_states=["unavailable", "unknown"],
                merge_repeats=True,
                newest_first=True,
                limit=1,
            )
        )
        self.assertEqual(lines[1:], ["binary_sensor.door,on,2026-12-11T22:03:00+00:00"])

    def test_merge_joins_a_run_across_an_excluded_state(self) -> None:
        lines = self.rows(
            self.call(
                lookup_tools.GetStateHistoryTool,
                entity_ids=["binary_sensor.door"],
                start="2026-12-11T21:00:00Z",
                end="2026-12-11T23:00:00Z",
                exclude_states=["unavailable"],
                merge_repeats=True,
            )
        )
        self.assertEqual([line.split(",")[1] for line in lines[1:]], ["off", "on"])

    def test_attributes_by_name(self) -> None:
        result = self.call(
            lookup_tools.GetStateHistoryTool,
            entity_ids=["sensor.power"],
            start="2026-12-11T21:00:00Z",
            end="2026-12-11T23:00:00Z",
            attributes=["unit_of_measurement"],
        )
        lines = self.rows(result)
        self.assertEqual(lines[0], "entity_id,state,last_changed,attributes")
        self.assertEqual(
            lines[1],
            'sensor.power,5,2026-12-11T22:00:00+00:00,"{""unit_of_measurement"": ""W""}"',
        )
        self.assertIs(self.reads[0]["no_attributes"], False)

    def test_counts_and_limit(self) -> None:
        result = self.call(
            lookup_tools.GetStateHistoryTool,
            entity_ids=["binary_sensor.door", "sensor.power"],
            start="2026-12-11T21:00:00Z",
            end="2026-12-11T23:00:00Z",
            limit=2,
        )
        self.assertEqual(
            result.data["counts"], {"binary_sensor.door": 5, "sensor.power": 1}
        )
        self.assertEqual(len(self.rows(result)), 4)

    def test_a_span_over_seven_days_refuses_unless_allowed(self) -> None:
        tool = lookup_tools.GetStateHistoryTool
        for arguments, read in (
            ({}, True),
            ({"start": "2026-12-04T23:00:00Z", "end": "2026-12-11T23:00:00Z"}, True),
            ({"start": "2026-12-04T22:59:59Z", "end": "2026-12-11T23:00:00Z"}, False),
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
                self.reads.clear()
                result = self.call(tool, entity_ids=["sensor.power"], **arguments)
                self.assertEqual(result.error, not read, result.data)
                self.assertEqual(bool(self.reads), read)
                if not read:
                    self.assertIn("7 days", result.data["error"])
                    self.assertIn("allow_long_span", result.data["error"])

    def test_refuses_a_bad_time_a_reversed_span_and_no_recorder(self) -> None:
        for arguments in (
            {"entity_ids": ["sensor.power"], "start": "not a time"},
            {
                "entity_ids": ["sensor.power"],
                "start": "2026-12-11T23:00:00Z",
                "end": "2026-12-11T22:00:00Z",
            },
        ):
            self.assertTrue(
                self.call(lookup_tools.GetStateHistoryTool, **arguments).error
            )
        self.hass.config.components = set()
        result = self.call(
            lookup_tools.GetStateHistoryTool, entity_ids=["sensor.power"]
        )
        self.assertTrue(result.error)
        self.assertEqual(self.reads, [])


if __name__ == "__main__":
    unittest.main()
