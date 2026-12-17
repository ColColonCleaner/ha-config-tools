"""The converter's four tools, with the engine's stand-in for Home Assistant."""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
from typing import Any
import unittest
from unittest import mock

from support import Hass, ToolInput, load
from test_converter_engine import Fake

const = load("const")
engine = load("converter.engine")
converter_tools = load("converter_tools")

ZERO = "sensor.zero_num"


class ToolsCase(unittest.TestCase):
    """A Home Assistant stand-in, and the engine's stand-in as its converter API."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        self.hass = Hass(self.folder)
        self.api = Fake(self.folder)
        patched = mock.patch.object(
            converter_tools, "converter_api", lambda hass: self.api
        )
        patched.start()
        self.addCleanup(patched.stop)

    async def call(self, tool: Any, **arguments: Any) -> Any:
        return await tool().async_call(
            self.hass, ToolInput(tool.name, arguments), object()
        )

    def run_call(self, tool: Any, **arguments: Any) -> Any:
        return asyncio.run(self.call(tool, **arguments))


class FrameTest(unittest.TestCase):
    """What each tool declares, for all four."""

    def test_four_tools_have_the_prefix_and_name_the_integration(self) -> None:
        tools = converter_tools.converter_tools()
        self.assertEqual(
            [tool.name for tool in tools],
            [
                "config_tools__list_yaml_entities",
                "config_tools__plan_conversion",
                "config_tools__prove_conversion",
                "config_tools__convert_entities",
            ],
        )
        for tool in tools:
            self.assertEqual(tool.integration, const.DOMAIN, tool.name)
            self.assertTrue(tool.title and tool.description, tool.name)

    def test_only_the_list_says_that_it_only_reads_and_only_the_convert_destroys(
        self,
    ) -> None:
        listing, plan, prove, convert = converter_tools.converter_tools()
        self.assertIs(listing.annotations.read_only, True)
        self.assertEqual(
            [marker.key for marker in listing.parameters.schema], ["all_kinds"]
        )
        for tool in (plan, prove, convert):
            self.assertIs(tool.annotations.read_only, False, tool.name)
            self.assertIs(tool.annotations.open_world, False, tool.name)
        self.assertEqual(
            (
                plan.annotations.destructive,
                prove.annotations.destructive,
                convert.annotations.destructive,
            ),
            (False, False, True),
        )

    def test_proof_and_convert_need_the_batch_code_and_the_plan_does_not(self) -> None:
        def kinds(tool: Any) -> dict[str, str]:
            return {
                marker.key: type(marker).__name__ for marker in tool.parameters.schema
            }

        self.assertEqual(
            kinds(converter_tools.PlanConversionTool),
            {
                "entity_ids": "Required",
                "accept_losses": "Optional",
                "state_templates": "Optional",
            },
        )
        self.assertEqual(
            kinds(converter_tools.ProveConversionTool),
            {"entity_ids": "Required", "batch": "Required"},
        )
        self.assertEqual(
            kinds(converter_tools.ConvertEntitiesTool),
            {"entity_ids": "Required", "batch": "Required", "timeout": "Optional"},
        )

    def test_one_call_waits_less_than_the_60_seconds_of_an_mcp_request(self) -> None:
        self.assertLess(converter_tools.WAIT, 60)


class ListTest(ToolsCase):
    """The YAML entity list."""

    def test_list_returns_each_yaml_entity_and_the_number_of_each_kind(self) -> None:
        result = self.run_call(converter_tools.ListYamlEntitiesTool)
        self.assertFalse(result.error, result.data)
        rows = {row["unique_id"]: row for row in result.data["entities"]}
        self.assertEqual(len(rows), len(self.api.found))
        self.assertEqual(
            rows["zero_reading"],
            {
                "entity_id": ZERO,
                "kind": "template",
                "platform": "sensor",
                "name": "Zero Reading",
                "unique_id": "zero_reading",
                "defined_at": "configuration.yaml:3",
                "has_trigger": False,
            },
        )
        self.assertEqual(result.data["counts"], {"filter": 2, "template": 4})
        self.assertEqual(result.data["with_a_trigger"], 0)
        self.assertNotIn("{{ 0.0 }}", repr(result.data))

    def test_all_kinds_adds_each_yaml_only_definition_and_its_count(self) -> None:
        self.api.definitions_found = [
            {"kind": "mqtt/sensor", "name": "One", "file": "a.yaml", "line": 3},
            {"kind": "mqtt/sensor", "name": "Two", "file": "a.yaml", "line": 6},
            {"kind": "customize", "name": "sensor.x", "file": "b.yaml", "line": 1},
        ]
        plain = self.run_call(converter_tools.ListYamlEntitiesTool)
        self.assertNotIn("definitions", plain.data)
        result = self.run_call(converter_tools.ListYamlEntitiesTool, all_kinds=True)
        self.assertFalse(result.error, result.data)
        self.assertEqual(result.data["definitions"], self.api.definitions_found)
        self.assertEqual(
            result.data["definition_counts"], {"customize": 1, "mqtt/sensor": 2}
        )
        self.assertEqual(result.data["definition_total"], 3)
        self.assertIn("entities", result.data)

    def test_list_makes_nothing_and_writes_no_file(self) -> None:
        self.run_call(converter_tools.ListYamlEntitiesTool)
        self.assertEqual(self.api.made(), [])
        self.assertEqual(
            sorted(path.name for path in self.api.config_dir.iterdir()),
            ["configuration.yaml"],
        )

    def test_configuration_that_does_not_load_is_an_error_of_the_list(self) -> None:
        async def broken() -> list[dict[str, Any]]:
            raise engine.ApiError("the YAML configuration does not load: a fault")

        self.api.load_entities = broken
        result = self.run_call(converter_tools.ListYamlEntitiesTool)
        self.assertTrue(result.error)
        self.assertIn("does not load", result.data["error"])


class PlanTest(ToolsCase):
    """The plan of a conversion."""

    def test_plan_returns_the_summary_a_batch_code_and_the_next_step(self) -> None:
        result = self.run_call(converter_tools.PlanConversionTool, entity_ids=[ZERO])
        self.assertFalse(result.error)
        self.assertRegex(result.data["batch"], r"^[0-9a-f]{8}$")
        row = result.data["entities"][0]
        self.assertEqual(
            (row["entity_id"], row["status"], row["helpers"]),
            (ZERO, "ready", ["template: Zero Reading"]),
        )
        self.assertIn(result.data["batch"], result.data["next"])
        self.assertIn("config_tools__convert_entities", result.data["next"])
        # Finding D4: the plan is the conversion's dry run.
        self.assertTrue(result.data["next"].startswith(const.SHOW_PLAN_TEXT))

    def test_plan_makes_no_helper_and_removes_no_entry(self) -> None:
        self.run_call(converter_tools.PlanConversionTool, entity_ids=[ZERO])
        self.assertEqual(self.api.made(), [])
        self.assertIn(ZERO, self.api.entries)

    def test_accepted_losses_reach_the_dry_run(self) -> None:
        self.api.found[0]["definition"]["icon"] = "{{ 'mdi:a' }}"
        refused = self.run_call(converter_tools.PlanConversionTool, entity_ids=[ZERO])
        self.assertEqual(refused.data["entities"][0]["status"], "refused")
        accepted = self.run_call(
            converter_tools.PlanConversionTool,
            entity_ids=[ZERO],
            accept_losses={ZERO: ["icon template"]},
        )
        self.assertEqual(accepted.data["entities"][0]["status"], "ready")
        self.assertEqual(accepted.data["entities"][0]["lost"], ["icon template"])

    def test_state_template_of_an_entity_with_a_trigger_reaches_the_dry_run(
        self,
    ) -> None:
        self.api.found[0]["trigger_based"] = True
        refused = self.run_call(converter_tools.PlanConversionTool, entity_ids=[ZERO])
        row = refused.data["entities"][0]
        self.assertEqual(row["status"], "refused")
        self.assertIn("state_templates", row["reason"])
        given = "{{ states('input_number.zero_stored') }}"
        ready = self.run_call(
            converter_tools.PlanConversionTool,
            entity_ids=[ZERO],
            state_templates={ZERO: given},
        )
        row = ready.data["entities"][0]
        self.assertEqual((row["status"], row["lost"]), ("ready", ["trigger"]))
        checked = [entry for entry in self.api.log if entry[0] == "check"][-1]
        self.assertEqual(checked[2][1]["state"], given)

    def test_batch_that_is_too_large_is_an_error_of_the_tool(self) -> None:
        many = [f"sensor.x{number}" for number in range(11)]
        result = self.run_call(converter_tools.PlanConversionTool, entity_ids=many)
        self.assertTrue(result.error)
        self.assertIn(
            "length of value must be at most 10 at 'entity_ids'", result.data["error"]
        )

    def test_configuration_that_does_not_load_is_an_error_of_the_tool(self) -> None:
        async def fails() -> list[dict[str, Any]]:
            raise engine.ApiError("the YAML configuration does not load: a fault")

        self.api.load_entities = fails
        result = self.run_call(converter_tools.PlanConversionTool, entity_ids=[ZERO])
        self.assertTrue(result.error)
        self.assertIn("does not load", result.data["error"])


class ConvertTest(ToolsCase):
    """The conversion and the proof, each as a run that a call waits for."""

    def test_plan_then_convert_makes_the_helper_under_the_old_entity_id(self) -> None:
        async def scenario() -> Any:
            planned = await self.call(
                converter_tools.PlanConversionTool, entity_ids=[ZERO]
            )
            self.api.unload(ZERO)
            return await self.call(
                converter_tools.ConvertEntitiesTool,
                entity_ids=[ZERO],
                batch=planned.data["batch"],
                timeout=10,
            )

        result = asyncio.run(scenario())
        self.assertFalse(result.error, result.data)
        converted = result.data["converted"][0]
        self.assertEqual(converted["entity_id"], ZERO)
        self.assertEqual(converted["helpers"], [ZERO])
        self.assertEqual(converted["steps"]["check"], "ok")
        self.assertEqual(self.api.entries[ZERO]["platform"], "template")
        self.assertIsNotNone(self.api.entries[ZERO]["config_entry_id"])

    def test_stop_of_the_engine_is_an_error_of_the_tool(self) -> None:
        result = self.run_call(
            converter_tools.ConvertEntitiesTool, entity_ids=[ZERO], batch="00000000"
        )
        self.assertTrue(result.error)
        self.assertIn("no dry run has the batch code", result.data["error"])
        self.assertEqual(self.hass.data[const.DOMAIN]["converter_runs"], {})

    def test_convert_with_a_definition_still_in_yaml_stops_and_changes_nothing(
        self,
    ) -> None:
        async def scenario() -> Any:
            planned = await self.call(
                converter_tools.PlanConversionTool, entity_ids=[ZERO]
            )
            return await self.call(
                converter_tools.ConvertEntitiesTool,
                entity_ids=[ZERO],
                batch=planned.data["batch"],
            )

        result = asyncio.run(scenario())
        self.assertTrue(result.error)
        self.assertIn("still defines the entity", result.data["error"])
        self.assertEqual(self.api.made(), [])

    def test_proof_makes_the_cascade_beside_the_yaml_sensor(self) -> None:
        async def scenario() -> Any:
            planned = await self.call(
                converter_tools.PlanConversionTool, entity_ids=["sensor.temp_node"]
            )
            return await self.call(
                converter_tools.ProveConversionTool,
                entity_ids=["sensor.temp_node"],
                batch=planned.data["batch"],
            )

        result = asyncio.run(scenario())
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            result.data["proof"],
            [{"entity_id": "sensor.temp_node", "proof": "sensor.temp_node_proof"}],
        )
        self.assertIn("sensor.temp_node", self.api.entries)

    def test_call_that_the_run_outlives_returns_running_and_the_next_call_waits(
        self,
    ) -> None:
        release = asyncio.Event
        started: list[tuple[Any, ...]] = []

        async def scenario() -> tuple[Any, Any, Any, int]:
            gate = release()

            async def slow_convert(
                api: Any, entity_ids: Any, batch: Any, timeout: Any
            ) -> dict[str, Any]:
                started.append((tuple(entity_ids), batch, timeout))
                await gate.wait()
                return {"batch": batch, "converted": []}

            arguments = {"entity_ids": [ZERO], "batch": "0a1b2c3d"}
            with (
                mock.patch.object(engine, "convert", slow_convert),
                mock.patch.object(converter_tools, "WAIT", 0.01),
            ):
                first = await self.call(
                    converter_tools.ConvertEntitiesTool, **arguments
                )
                second = await self.call(
                    converter_tools.ConvertEntitiesTool, **arguments
                )
                runs = len(self.hass.data[const.DOMAIN]["converter_runs"])
                gate.set()
                third = await self.call(
                    converter_tools.ConvertEntitiesTool, **arguments
                )
            return first, second, third, runs

        first, second, third, runs = asyncio.run(scenario())
        self.assertIs(first.data["running"], True)
        self.assertEqual(first.data["batch"], "0a1b2c3d")
        self.assertFalse(first.error)
        self.assertIs(second.data["running"], True)
        self.assertEqual(runs, 1)
        self.assertEqual(started, [((ZERO,), "0a1b2c3d", 120)])
        self.assertEqual(third.data, {"batch": "0a1b2c3d", "converted": []})
        self.assertEqual(self.hass.data[const.DOMAIN]["converter_runs"], {})
        self.assertEqual(self.hass.task_names, ["config_tools convert 0a1b2c3d"])

    def test_call_with_other_arguments_starts_its_own_run(self) -> None:
        # Finding D15: a call with the same batch and another timeout joined the first
        # run and got its result.
        started: list[tuple[Any, ...]] = []

        async def scenario() -> int:
            gate = asyncio.Event()

            async def slow_convert(
                api: Any, entity_ids: Any, batch: Any, timeout: Any
            ) -> dict[str, Any]:
                started.append((tuple(entity_ids), timeout))
                await gate.wait()
                return {"batch": batch, "converted": []}

            with (
                mock.patch.object(engine, "convert", slow_convert),
                mock.patch.object(converter_tools, "WAIT", 0.01),
            ):
                for more in ({}, {"timeout": 30}):
                    await self.call(
                        converter_tools.ConvertEntitiesTool,
                        entity_ids=[ZERO],
                        batch="0a1b2c3d",
                        **more,
                    )
                runs = len(self.hass.data[const.DOMAIN]["converter_runs"])
                gate.set()
                await asyncio.sleep(0.01)
            return runs

        self.assertEqual(asyncio.run(scenario()), 2)
        self.assertEqual(started, [((ZERO,), 120), ((ZERO,), 30)])

    def test_result_of_a_run_that_ended_before_the_call_says_so(self) -> None:
        # Finding D15: a call after the run ended got that run's old result with no
        # sign, also after the caller corrected the cause.
        async def scenario() -> list[Any]:
            gate = asyncio.Event()

            async def failing_convert(
                api: Any, entity_ids: Any, batch: Any, timeout: Any
            ) -> dict[str, Any]:
                await gate.wait()
                raise engine.Stop("the YAML definition is still in its file")

            arguments = {"entity_ids": [ZERO], "batch": "0a1b2c3d"}
            with (
                mock.patch.object(engine, "convert", failing_convert),
                mock.patch.object(converter_tools, "WAIT", 0.01),
            ):
                first = await self.call(
                    converter_tools.ConvertEntitiesTool, **arguments
                )
                gate.set()
                await asyncio.sleep(0.01)
                second = await self.call(
                    converter_tools.ConvertEntitiesTool, **arguments
                )
                third = await self.call(
                    converter_tools.ConvertEntitiesTool, **arguments
                )
            return [first, second, third]

        first, second, third = asyncio.run(scenario())
        self.assertIs(first.data["running"], True)
        self.assertTrue(second.error)
        self.assertIs(second.data["earlier_run"], True)
        self.assertIn("still in its file", second.data["error"])
        self.assertIn("A new call starts a new run", second.data["error"])
        self.assertTrue(third.error)
        self.assertNotIn("earlier_run", third.data)

    def test_wrong_value_types_get_an_error_result(self) -> None:
        # Finding A13: a value that was no list of text raised TypeError in the code.
        cases = (
            {"entity_ids": [ZERO], "accept_losses": {ZERO: True}},
            {"entity_ids": [ZERO], "accept_losses": {ZERO: [5]}},
            {"entity_ids": [ZERO], "state_templates": {ZERO: 5}},
        )
        for arguments in cases:
            with self.subTest(arguments=arguments):
                result = asyncio.run(
                    self.call(converter_tools.PlanConversionTool, **arguments)
                )
                self.assertTrue(result.error)

    def test_two_calls_that_wait_on_one_run_both_get_its_result(self) -> None:
        # Finding A9: the second call raised KeyError when it removed the run.
        async def scenario() -> list[Any]:
            gate = asyncio.Event()

            async def slow_convert(
                api: Any, entity_ids: Any, batch: Any, timeout: Any
            ) -> dict[str, Any]:
                await gate.wait()
                return {"batch": batch, "converted": []}

            arguments = {"entity_ids": [ZERO], "batch": "0a1b2c3d"}
            with (
                mock.patch.object(engine, "convert", slow_convert),
                mock.patch.object(converter_tools, "WAIT", 5),
            ):
                calls = [
                    asyncio.ensure_future(
                        self.call(converter_tools.ConvertEntitiesTool, **arguments)
                    )
                    for _ in range(2)
                ]
                await asyncio.sleep(0.05)
                gate.set()
                return list(await asyncio.gather(*calls))

        results = asyncio.run(scenario())
        self.assertEqual(
            [result.data for result in results],
            [{"batch": "0a1b2c3d", "converted": []}] * 2,
        )
        self.assertEqual(self.hass.data[const.DOMAIN]["converter_runs"], {})

    def test_run_goes_on_when_the_call_that_started_it_is_cancelled(self) -> None:
        async def scenario() -> tuple[bool, Any]:
            gate = asyncio.Event()

            async def slow_convert(*_arguments: Any) -> dict[str, Any]:
                await gate.wait()
                return {"batch": "0a1b2c3d", "converted": ["after the cancel"]}

            arguments = {"entity_ids": [ZERO], "batch": "0a1b2c3d"}
            with mock.patch.object(engine, "convert", slow_convert):
                call = asyncio.ensure_future(
                    self.call(converter_tools.ConvertEntitiesTool, **arguments)
                )
                await asyncio.sleep(0.01)
                call.cancel()
                await asyncio.gather(call, return_exceptions=True)
                gate.set()
                later = await self.call(
                    converter_tools.ConvertEntitiesTool, **arguments
                )
            return call.cancelled(), later

        cancelled, later = asyncio.run(scenario())
        self.assertTrue(cancelled)
        self.assertEqual(later.data["converted"], ["after the cancel"])


class ApiObjectTest(unittest.TestCase):
    """The one object through which the engine reaches Home Assistant."""

    def test_each_call_gets_the_same_object_with_the_same_start_text(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            hass = Hass(Path(folder))
            first = converter_tools.converter_api(hass)
            second = converter_tools.converter_api(hass)
            self.assertIs(first, second)
            self.assertEqual(first.config_dir, Path(folder))
            self.assertRegex(first.boot, r"^[0-9a-f]{32}$")


if __name__ == "__main__":
    unittest.main()
