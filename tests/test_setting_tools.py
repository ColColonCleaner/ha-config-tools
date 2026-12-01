"""The tool that sets the exposure of entities, against the stand-in for Home Assistant."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any
import unittest

from support import Context, Hass, RegistryEntry, ToolInput, load

const = load("const")
setting_tools = load("setting_tools")
exposure = load("exposure")
records = load("records")

ASSIST = "conversation"
LIGHT = "light.kitchen"
SENSOR = "sensor.with_no_registry_entry"
SWITCH = "switch.fan"


class ExposureCase(unittest.TestCase):
    """A test case with two registered entities and one entity with a state only."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.hass = hass = Hass(self.folder)
        hass.entity_registry.entries = [
            RegistryEntry(LIGHT, "l1", "demo"),
            RegistryEntry(SWITCH, "s1", "demo"),
        ]
        hass.state_values[SENSOR] = "1"
        hass.exposure.values[(ASSIST, LIGHT)] = True
        hass.exposure.values[("cloud.alexa", SWITCH)] = True

    def call(self, **arguments: Any) -> Any:
        tool = setting_tools.SetExposureTool()
        context = SimpleNamespace(context=Context(user_id="user-1"))
        return asyncio.run(
            tool.async_call(self.hass, ToolInput(tool.name, arguments), context)
        )

    def record_files(self) -> list[Path]:
        folder = self.folder.joinpath(*records.RECORD_FOLDER)
        return sorted(folder.glob("*.json")) if folder.is_dir() else []

    def exposed(self, assistant: str = ASSIST) -> list[str]:
        return sorted(
            entity_id
            for (held_by, entity_id), value in self.hass.exposure.values.items()
            if held_by == assistant and value
        )


class DryRunTest(ExposureCase):
    """A call with no change code."""

    def test_exposure_store_of_another_form_is_a_refusal_with_the_version(
        self,
    ) -> None:
        # Finding C2: core keeps the store in hass.data, with no public reader.
        for store in (None, SimpleNamespace()):
            with self.subTest(store=store):
                if store is None:
                    self.hass.data.pop("homeassistant.exposed_entities", None)
                else:
                    self.hass.data["homeassistant.exposed_entities"] = store
                result = self.call(assistant=ASSIST, entity_ids=[LIGHT], expose=True)
                self.assertTrue(result.error)
                self.assertIn("does not fit Home Assistant 0.0.0", result.data["error"])

    def test_entity_with_no_stored_value_shows_its_default_exposure(self) -> None:
        # Finding D16: core gives the default exposure for an entity with no stored
        # value (exposed_entities.py, async_get_should_expose), and the stand-in gave
        # False.
        self.hass.exposure.defaults[SWITCH] = True
        result = self.call(assistant=ASSIST, entity_ids=[SWITCH], expose=False)
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            result.data["entities"],
            [{"entity_id": SWITCH, "exposed_now": True, "changes": True}],
        )

    def test_dry_run_shows_each_entity_now_and_changes_nothing(self) -> None:
        result = self.call(
            assistant=ASSIST, entity_ids=[LIGHT, SENSOR, SWITCH], expose=True
        )
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            result.data["entities"],
            [
                {"entity_id": LIGHT, "exposed_now": True, "changes": False},
                {"entity_id": SENSOR, "exposed_now": False, "changes": True},
                {"entity_id": SWITCH, "exposed_now": False, "changes": True},
            ],
        )
        self.assertTrue(result.data["next"].startswith(const.SHOW_TEXT))
        self.assertEqual(
            (result.data["dry_run"], result.data["assistant"], result.data["expose"]),
            (True, ASSIST, True),
        )
        self.assertRegex(result.data["change_code"], r"^[0-9a-f]{16}$")
        self.assertEqual(self.exposed(), [LIGHT])
        self.assertEqual(self.record_files(), [])

    def test_each_assistant_has_its_own_exposure(self) -> None:
        result = self.call(assistant="cloud.alexa", entity_ids=[SWITCH], expose=False)
        self.assertEqual(
            result.data["entities"],
            [{"entity_id": SWITCH, "exposed_now": True, "changes": True}],
        )

    def test_unknown_assistant_is_refused_with_the_names(self) -> None:
        result = self.call(assistant="assist", entity_ids=[LIGHT], expose=True)
        self.assertTrue(result.error)
        self.assertIn("no assistant 'assist'", result.data["error"])
        self.assertIn("conversation", result.data["error"])

    def test_entity_that_does_not_exist_is_refused(self) -> None:
        result = self.call(
            assistant=ASSIST, entity_ids=[LIGHT, "light.none", "x.y"], expose=True
        )
        self.assertTrue(result.error)
        self.assertEqual(
            result.data["error"], "Home Assistant holds no entity light.none, x.y."
        )
        self.assertNotIn((ASSIST, "light.none"), self.hass.exposure.values)

    def test_call_with_no_entity_and_with_too_many_is_refused(self) -> None:
        many = [f"light.number_{number}" for number in range(exposure.MAX_ENTITIES + 1)]
        for entity_ids in ([], many):
            result = self.call(assistant=ASSIST, entity_ids=entity_ids, expose=True)
            self.assertTrue(result.error)
            self.assertIn("1 to 100 entities", result.data["error"])

    def test_entity_named_two_times_is_refused(self) -> None:
        result = self.call(assistant=ASSIST, entity_ids=[LIGHT, LIGHT], expose=True)
        self.assertTrue(result.error)
        self.assertIn("two times", result.data["error"])

    def test_value_that_is_no_boolean_is_refused_and_changes_nothing(self) -> None:
        # Home Assistant stores the value as it gets it and returns it as stored, so
        # the text "false" would read as true. The tool's schema refuses such a value.
        for value in ("false", "true", 0, 1, None):
            with self.subTest(value=value):
                result = self.call(assistant=ASSIST, entity_ids=[SWITCH], expose=value)
                self.assertTrue(result.error, result.data)
                self.assertIn("expected bool at 'expose'", result.data["error"])
                self.assertEqual(self.exposed(), [LIGHT])
                self.assertEqual(self.record_files(), [])

    def test_entity_id_with_capital_letters_is_refused(self) -> None:
        # The state machine finds Switch.X as switch.x, and the exposure would be
        # stored under the text as given (M9).
        result = self.call(assistant=ASSIST, entity_ids=[SWITCH.upper()], expose=True)
        self.assertTrue(result.error)
        self.assertIn("lower case", result.data["error"])
        self.assertEqual(self.record_files(), [])


class ApplyTest(ExposureCase):
    """A call with a change code."""

    def code(self, **arguments: Any) -> str:
        code: str = self.call(**arguments).data["change_code"]
        return code

    def test_change_sets_each_entity_after_the_record(self) -> None:
        arguments = {
            "assistant": ASSIST,
            "entity_ids": [SENSOR, SWITCH],
            "expose": True,
        }
        result = self.call(**arguments, change_code=self.code(**arguments))
        self.assertFalse(result.error, result.data)
        self.assertIs(result.data["done"], True)
        self.assertEqual(
            result.data["entities"],
            [
                {"entity_id": SENSOR, "exposed": True},
                {"entity_id": SWITCH, "exposed": True},
            ],
        )
        self.assertEqual(self.exposed(), [LIGHT, SENSOR, SWITCH])
        self.assertEqual(self.exposed("cloud.alexa"), [SWITCH])
        (path,) = self.record_files()
        kept = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(
            (kept["tool"], kept["user_id"], kept["kind"], kept["id"]),
            ("config_tools__set_exposure", "user-1", "exposure", ASSIST),
        )
        self.assertEqual(kept["before"], {SENSOR: False, SWITCH: False})
        self.assertEqual(kept["after"], {SENSOR: True, SWITCH: True})
        self.assertEqual(result.data["record"], str(path))

    def test_hide_takes_an_entity_from_the_assistant(self) -> None:
        arguments = {"assistant": ASSIST, "entity_ids": [LIGHT], "expose": False}
        result = self.call(**arguments, change_code=self.code(**arguments))
        self.assertIs(result.data["done"], True)
        self.assertEqual(self.exposed(), [])

    def test_code_of_the_other_value_changes_nothing(self) -> None:
        code = self.code(assistant=ASSIST, entity_ids=[SWITCH], expose=False)
        result = self.call(
            assistant=ASSIST, entity_ids=[SWITCH], expose=True, change_code=code
        )
        self.assertTrue(result.error)
        self.assertIn("not the code of this change", result.data["error"])
        self.assertEqual(self.exposed(), [LIGHT])
        self.assertEqual(self.record_files(), [])

    def test_exposure_that_changed_after_the_dry_run_stops_the_change(self) -> None:
        arguments = {"assistant": ASSIST, "entity_ids": [LIGHT, SWITCH], "expose": True}
        code = self.code(**arguments)
        self.hass.exposure.values[(ASSIST, LIGHT)] = False
        result = self.call(**arguments, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("changed after the dry run", result.data["error"])
        self.assertEqual(self.exposed(), [])

    def test_entity_that_keeps_its_exposure_is_an_error_with_its_name(self) -> None:
        arguments = {
            "assistant": ASSIST,
            "entity_ids": [SENSOR, SWITCH],
            "expose": True,
        }
        code = self.code(**arguments)
        self.hass.exposure.ignores.add(SWITCH)
        result = self.call(**arguments, change_code=code)
        self.assertTrue(result.error)
        self.assertIs(result.data["done"], False)
        self.assertIn(f"than this call set for {SWITCH}", result.data["error"])
        self.assertEqual(len(self.record_files()), 1)


class ToolTest(unittest.TestCase):
    """What the tool says of itself."""

    def test_tool_needs_the_assistant_the_entities_and_the_value(self) -> None:
        tool = setting_tools.setting_tools()[0]
        self.assertEqual(tool.name, "config_tools__set_exposure")
        self.assertIs(tool.annotations.read_only, False)
        keys = {marker.key: type(marker).__name__ for marker in tool.parameters.schema}
        self.assertEqual(
            keys,
            {
                "assistant": "Required",
                "entity_ids": "Required",
                "expose": "Required",
                "change_code": "Optional",
            },
        )


if __name__ == "__main__":
    unittest.main()
