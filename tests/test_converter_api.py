"""The converter's calls into Home Assistant, with a scripted flow manager and registry.

`converter/api.py` makes one call for each method, and decides nothing. These tests
check what it sends and how it reads each answer (finding A8): the flow walk, the dry
check of a form, the wait for a new entry's entity, the unique ID check before a move,
and the conversion of stored settings.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
import unittest
from unittest import mock

from support import load

api_module = load("converter.api")
engine = load("converter.engine")
flow_module = __import__("homeassistant.data_entry_flow", fromlist=["x"])
registry_module = __import__("homeassistant.helpers.entity_registry", fromlist=["x"])


class Manager:
    """A flow manager that answers each call with the next scripted result."""

    def __init__(self, results: list[dict[str, Any]]) -> None:
        self.results = list(results)
        self.calls: list[tuple[Any, ...]] = []
        self.aborted: list[str] = []
        self.ended = False

    async def async_init(self, handler: str, context: dict[str, Any]) -> Any:
        self.calls.append(("init", handler, context))
        return self.results.pop(0)

    async def async_configure(self, flow_id: str, step: dict[str, Any]) -> Any:
        self.calls.append(("configure", flow_id, step))
        result = self.results.pop(0)
        self.ended = result["type"] == "create_entry"
        return result

    def async_abort(self, flow_id: str) -> None:
        if self.ended:
            raise flow_module.UnknownFlow(flow_id)
        self.aborted.append(flow_id)


class Registry:
    """An entity registry with the calls that api.py makes."""

    def __init__(self) -> None:
        self.entries: list[SimpleNamespace] = []
        self.updates: list[tuple[Any, ...]] = []

    def async_get_entity_id(self, domain: str, platform: str, unique_id: str) -> Any:
        for entry in self.entries:
            if (entry.domain, entry.platform, entry.unique_id) == (
                domain,
                platform,
                unique_id,
            ):
                return entry.entity_id
        return None

    def async_update_entity_platform(
        self, entity_id: str, platform: str, **more: Any
    ) -> None:
        self.updates.append(("platform", entity_id, platform, more))

    def async_update_entity(self, entity_id: str, **changes: Any) -> None:
        self.updates.append(("entity", entity_id, changes))

    def async_update_entity_options(
        self, entity_id: str, domain: str, options: Any
    ) -> None:
        self.updates.append(("options", entity_id, domain, options))


def form(step_id: str = "user", schema: Any = None) -> dict[str, Any]:
    return {"type": "form", "flow_id": "f1", "step_id": step_id, "data_schema": schema}


def make_api(results: list[dict[str, Any]], entries: set[str] = frozenset()) -> Any:
    manager = Manager(results)
    config_entries = SimpleNamespace(
        flow=manager,
        async_get_entry=lambda entry_id: object() if entry_id in entries else None,
    )
    hass = SimpleNamespace(
        config=SimpleNamespace(config_dir="config"),
        config_entries=config_entries,
        entity_registry=Registry(),
    )
    return api_module.Api(hass)


class FlowTest(unittest.TestCase):
    """The walk through a helper form's flow."""

    def test_dry_check_validates_the_last_step_and_aborts_the_flow(self) -> None:
        seen: list[dict[str, Any]] = []

        def schema(step: dict[str, Any]) -> None:
            seen.append(step)
            if step.get("precision", 0) < 0:
                raise api_module.probatio.Invalid("value must be at least 0")

        api = make_api([form(), form("options", schema)])
        errors = asyncio.run(
            api.flow_check("filter", [{"name": "A"}, {"precision": -1}])
        )
        self.assertEqual(errors, ["value must be at least 0"])
        self.assertEqual(seen, [{"precision": -1}])
        manager = api.hass.config_entries.flow
        self.assertEqual([call[0] for call in manager.calls], ["init", "configure"])
        self.assertEqual(manager.aborted, ["f1"])

    def test_a_flow_that_ends_early_is_an_error(self) -> None:
        api = make_api([{"type": "abort", "flow_id": "f1", "reason": "single"}])
        errors = asyncio.run(api.flow_check("filter", [{"name": "A"}]))
        self.assertEqual(errors, ["the flow ended at step 1 with abort: single"])

    def test_form_errors_stop_the_walk(self) -> None:
        bad = dict(form("user"), errors={"base": "invalid"})
        api = make_api([form(), bad])
        errors = asyncio.run(api.flow_check("filter", [{"name": "A"}, {"x": 1}]))
        self.assertEqual(errors, ["the form user gives {'base': 'invalid'}"])

    def test_create_waits_for_the_new_entry_entity(self) -> None:
        created = {
            "type": "create_entry",
            "flow_id": "f1",
            "result": SimpleNamespace(entry_id="e1"),
        }
        api = make_api([form(), created], entries={"e1"})
        registry = api.hass.entity_registry
        calls = {"n": 0}
        real = registry_module.async_entries_for_config_entry

        def late(reg: Any, entry_id: str) -> list[Any]:
            calls["n"] += 1
            if calls["n"] == 3:
                registry.entries.append(
                    SimpleNamespace(entity_id="sensor.a", config_entry_id="e1")
                )
            return real(reg, entry_id)

        with (
            mock.patch.object(registry_module, "async_entries_for_config_entry", late),
            mock.patch.object(api_module, "ENTITY_WAIT", 0),
        ):
            made = asyncio.run(api.flow_create("filter", [{"name": "A"}]))
        self.assertEqual(made, {"entry_id": "e1", "entity_id": "sensor.a"})
        self.assertEqual(api.hass.config_entries.flow.aborted, [])

    def test_create_with_no_entity_raises_entry_without_entity(self) -> None:
        created = {
            "type": "create_entry",
            "flow_id": "f1",
            "result": SimpleNamespace(entry_id="e1"),
        }
        api = make_api([form(), created], entries={"e1"})
        with (
            mock.patch.object(api_module, "ENTITY_WAIT", 0),
            mock.patch.object(api_module, "ENTITY_TRIES", 2),
            self.assertRaises(engine.EntryWithoutEntity),
        ):
            asyncio.run(api.flow_create("filter", [{"name": "A"}]))

    def test_create_that_ends_with_no_entry_is_an_error(self) -> None:
        api = make_api(
            [form(), {"type": "abort", "flow_id": "f1", "reason": "already_configured"}]
        )
        api.hass.config_entries.flow.ended = True
        with self.assertRaises(engine.ApiError) as caught:
            asyncio.run(api.flow_create("filter", [{"name": "A"}]))
        self.assertIn("already_configured", str(caught.exception))


class RegistryTest(unittest.TestCase):
    """The moves and the settings that go to the entity registry."""

    def test_move_refuses_a_unique_id_that_another_entity_holds(self) -> None:
        api = make_api([])
        api.hass.entity_registry.entries.append(
            SimpleNamespace(
                entity_id="sensor.other",
                domain="sensor",
                platform="filter",
                unique_id="e9",
            )
        )
        with self.assertRaises(engine.ApiError) as caught:
            api.move_entity("sensor.a", "filter", "e2", "e9")
        self.assertIn("sensor.other holds the unique ID e9", str(caught.exception))
        self.assertEqual(api.hass.entity_registry.updates, [])

    def test_move_sends_the_new_platform_entry_and_unique_id(self) -> None:
        api = make_api([])
        api.move_entity("sensor.a", "filter", "e2", "e9")
        self.assertEqual(
            api.hass.entity_registry.updates,
            [
                (
                    "platform",
                    "sensor.a",
                    "filter",
                    {"new_config_entry_id": "e2", "new_unique_id": "e9"},
                )
            ],
        )

    def test_settings_convert_labels_aliases_hidden_by_and_options(self) -> None:
        api = make_api([])
        with (
            mock.patch.object(
                registry_module,
                "_deserialize_aliases",
                lambda a: ("aliases", tuple(a)),
                create=True,
            ),
            mock.patch.object(
                registry_module,
                "RegistryEntryHider",
                lambda v: ("hider", v),
                create=True,
            ),
        ):
            api.apply_settings(
                "sensor.a",
                {
                    "name": "A",
                    "labels": ["x", "y"],
                    "aliases": ["b"],
                    "hidden_by": "user",
                    "options": {"sensor": {"display_precision": 1}},
                },
            )
        self.assertEqual(
            api.hass.entity_registry.updates,
            [
                (
                    "entity",
                    "sensor.a",
                    {
                        "name": "A",
                        "labels": {"x", "y"},
                        "aliases": ("aliases", ("b",)),
                        "hidden_by": ("hider", "user"),
                    },
                ),
                ("options", "sensor.a", "sensor", {"display_precision": 1}),
            ],
        )


if __name__ == "__main__":
    unittest.main()
