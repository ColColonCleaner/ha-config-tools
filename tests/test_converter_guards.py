"""Guards of a convert after a fault (findings M1, M10, M11, L16 and the resume guard C6)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
import unittest

from test_converter_engine import EngineCase, engine, storage

IDS = ["sensor.problem_codes"]


def record_of(text: str) -> dict[str, Any]:
    """Return the record that the text of a Stop names."""
    loaded: dict[str, Any] = json.loads(
        Path(text.split("Record: ")[1]).read_text(encoding="utf-8")
    )
    return loaded


class LateEntityTest(EngineCase):
    """M1: an entry whose entity comes late is kept in the record, and made once."""

    def test_entry_whose_entity_comes_late_is_made_once(self) -> None:
        api = self.api
        batch = self.dry(*IDS)
        api.unload(*IDS)
        api.late.add("Problem codes")
        text = self.stop(engine.convert(api, IDS, batch))
        self.assertIn("Step make", text)
        (entry_id,) = api.pending
        self.assertIn(entry_id, text)
        self.assertEqual(record_of(text)["made"]["0"]["entry_id"], entry_id)

        text = self.stop(engine.convert(api, IDS, batch))
        self.assertIn("still has no entity", text)
        self.assertEqual(len(api.made()), 1)

        api.arrive(entry_id)
        results = asyncio.run(engine.convert(api, IDS, batch))["converted"]
        self.assertEqual(results[0]["steps"]["check"], "ok")
        self.assertEqual(len(api.made()), 1)


class ProofGoneTest(EngineCase):
    """M10: a proof helper that the UI deleted does not stop the convert."""

    def test_convert_goes_on_when_the_proof_entry_is_gone(self) -> None:
        api = self.api
        batch = self.dry("sensor.temp_node")
        asyncio.run(engine.proof(api, ["sensor.temp_node"], batch))
        stages = storage.read_stages(api.config_dir)
        asyncio.run(api.remove_entry(stages["proof:sensor.temp_node"]["entry_id"]))
        api.unload("sensor.temp_node")
        result = asyncio.run(
            engine.convert(api, ["sensor.temp_node"], batch, timeout=2)
        )
        self.assertEqual(result["converted"][0]["steps"]["check"], "ok")
        self.assertNotIn("proof:sensor.temp_node", storage.read_stages(api.config_dir))


class UnexpectedErrorTest(EngineCase):
    """L16: an error that is no ApiError stops the run, and the record names the step."""

    def test_file_error_in_make_is_a_stop_with_the_step_in_the_record(self) -> None:
        api = self.api
        batch = self.dry(*IDS)
        api.unload(*IDS)
        real_io = api.io

        async def failing_io(function: Any, *arguments: Any) -> Any:
            if function is storage.read_stages:
                raise OSError("disk full")
            return await real_io(function, *arguments)

        api.io = failing_io  # type: ignore[method-assign]
        text = self.stop(engine.convert(api, IDS, batch))
        self.assertIn("Step make", text)
        self.assertIn("disk full", text)
        self.assertEqual(record_of(text)["failed"]["step"], "make")


class ResumeTest(EngineCase):
    """C6: a second run after a failed make checks the YAML before it makes anything."""

    def test_retry_after_the_yaml_came_back_makes_no_helper(self) -> None:
        api = self.api
        batch = self.dry(*IDS)
        found = list(api.found)
        api.unload(*IDS)
        api.broken.add("Problem codes")
        self.stop(engine.convert(api, IDS, batch))
        api.broken.clear()
        api.found = found
        text = self.stop(engine.convert(api, IDS, batch))
        self.assertIn("still defines the entity", text)
        self.assertEqual(api.made(), [])


class OneLoadTest(EngineCase):
    """L15: a convert parses the YAML configuration once, not once for each entity."""

    def test_convert_of_two_entities_loads_the_yaml_once(self) -> None:
        api = self.api
        ids = ["sensor.water_units_per_minute", "sensor.problem_codes"]
        batch = self.dry(*ids)
        api.unload(*ids)
        before = api.loads
        asyncio.run(engine.convert(api, ids, batch))
        self.assertEqual(api.loads - before, 1)


class BatchCodeFormTest(EngineCase):
    """L12: a batch code goes into file paths only in the form of a dry run's code."""

    def test_text_that_is_no_batch_code_is_refused(self) -> None:
        for code in ("../x", "ABCDEF12", "abc", "0123456789"):
            with self.subTest(code=code):
                text = self.stop(engine.convert(self.api, IDS, code))
                self.assertIn("8 characters", text)


class VersionGateTest(EngineCase):
    """L13: the dry run uses private functions of core, so it runs on the tested version."""

    def test_dry_run_on_another_version_is_refused(self) -> None:
        # A version that no release has, so the test holds for each tested version.
        self.api.version = "0.0.0"
        text = self.stop(engine.dry_run(self.api, IDS))
        self.assertIn("is tested with Home Assistant", text)


class NoStateTest(EngineCase):
    """M11: a helper with no state passes when its YAML entity had none either."""

    def test_helper_with_no_state_passes_when_the_yaml_entity_had_none(self) -> None:
        api = self.api
        api.states["sensor.problem_codes"] = {"state": "unavailable", "attributes": {}}
        batch = self.dry(*IDS)
        api.unload(*IDS)
        api.no_state.add("Problem codes")
        results = asyncio.run(engine.convert(api, IDS, batch, timeout=2))["converted"]
        self.assertEqual(results[0]["steps"]["check"], "ok")
        self.assertTrue(
            any("had no state" in warning for warning in results[0]["warnings"])
        )

    def test_helper_with_no_state_stops_when_the_yaml_entity_had_one(self) -> None:
        api = self.api
        api.states["sensor.problem_codes"] = {"state": "P0420", "attributes": {}}
        batch = self.dry(*IDS)
        api.unload(*IDS)
        api.no_state.add("Problem codes")
        text = self.stop(engine.convert(api, IDS, batch, timeout=2))
        self.assertIn("no state arrived", text)


if __name__ == "__main__":
    unittest.main()
