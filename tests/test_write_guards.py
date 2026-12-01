"""The guards on a write to a UI editor's file (findings M2, M3, M4 and M7)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tempfile
from typing import Any
import unittest
from unittest import mock

import support
from support import Context, Hass, HomeAssistantError, RegistryEntry, for_kind, load
import yaml

definitions = load("definitions")
automations = for_kind(definitions, definitions.AUTOMATION)
scripts = for_kind(definitions, definitions.SCRIPT)

AUTOMATIONS = """\
- id: evening
  alias: Evening lights
  triggers: []
  actions: []
"""
NEW = {"alias": "Evening lights", "description": "new", "triggers": [], "actions": []}
SCRIPT = {"alias": "Same", "sequence": []}
UI_SAVE = """\
- id: evening
  alias: Evening lights
  triggers: []
  actions: []
- id: added_in_the_ui
  alias: Added in the UI
  triggers: []
  actions: []
"""


class WriteGuardCase(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.file = self.folder / "automations.yaml"
        self.file.write_text(AUTOMATIONS, encoding="utf-8", newline="\n")
        (self.folder / "scripts.yaml").write_text("{}\n", encoding="utf-8")
        self.hass = Hass(self.folder)
        self.hass.entity_registry.entries = [
            RegistryEntry("automation.evening_lights", "evening", "automation")
        ]
        self.context = Context(user_id="user-1")
        support.validated.clear()

    def run_(self, coroutine: Any) -> Any:
        return asyncio.run(coroutine)

    def records(self) -> list[dict[str, Any]]:
        folder = self.folder / "config_tools" / "records"
        if not folder.is_dir():
            return []
        return [json.loads(p.read_text(encoding="utf-8")) for p in folder.iterdir()]

    def save(self, code: str) -> Any:
        return self.run_(
            automations.async_save(
                self.hass, "evening", NEW, code, tool="t", context=self.context
            )
        )


class FailedWriteTest(WriteGuardCase):
    """B6: a write that fails leaves no record, and comes back as a refusal."""

    def test_failed_write_removes_its_record(self) -> None:
        code = self.run_(automations.async_plan_save(self.hass, "evening", NEW)).code
        with (
            mock.patch.object(
                definitions, "_write_if_unchanged", side_effect=OSError("disk full")
            ),
            self.assertRaises(definitions.WriteRefused) as raised,
        ):
            self.save(code)
        self.assertIn("disk full", str(raised.exception))
        self.assertEqual(self.records(), [])

    def test_key_that_json_cannot_hold_becomes_text(self) -> None:
        from datetime import date

        items = load("items")
        self.assertEqual(
            items.as_json({date(2026, 1, 2): {"a": 1}}), {"2026-01-02": {"a": 1}}
        )


class FileChangedTest(WriteGuardCase):
    """M2: a UI save between the read and the write is not overwritten."""

    def test_save_of_the_ui_during_the_record_write_is_kept(self) -> None:
        code = self.run_(automations.async_plan_save(self.hass, "evening", NEW)).code
        real_record = definitions._async_record

        async def record_while_the_ui_saves(*arguments: Any, **named: Any) -> str:
            path: str = await real_record(*arguments, **named)
            self.file.write_text(UI_SAVE, encoding="utf-8", newline="\n")
            return path

        with (
            mock.patch.object(definitions, "_async_record", record_while_the_ui_saves),
            self.assertRaises(definitions.WriteRefused) as raised,
        ):
            self.save(code)
        self.assertIn("changed", str(raised.exception))
        self.assertEqual(self.file.read_text(encoding="utf-8"), UI_SAVE)
        self.assertEqual(self.records(), [])


class ReloadFailsTest(WriteGuardCase):
    """M3: a reload that fails after the write gives the result with the reason."""

    def test_failed_reload_returns_the_applied_change_and_the_reason(self) -> None:
        code = self.run_(automations.async_plan_save(self.hass, "evening", NEW)).code

        async def failing_call(*arguments: Any, **named: Any) -> None:
            raise HomeAssistantError("a broken include elsewhere")

        with mock.patch.object(self.hass.services, "async_call", failing_call):
            applied = self.save(code)
        self.assertEqual(applied.reload_error, "a broken include elsewhere")
        self.assertEqual(applied.after["description"], "new")
        self.assertEqual(len(self.records()), 1)


class WrongShapeTest(WriteGuardCase):
    """M4: a file whose top level has another shape is refused, and stays."""

    def test_mapping_at_the_top_of_automations_yaml_is_refused(self) -> None:
        text = "evening:\n  alias: Pasted without a dash\n"
        self.file.write_text(text, encoding="utf-8", newline="\n")
        with self.assertRaises(definitions.WriteRefused) as raised:
            self.run_(automations.async_plan_save(self.hass, None, NEW))
        self.assertIn("automations.yaml", str(raised.exception))
        self.assertEqual(self.file.read_text(encoding="utf-8"), text)

    def test_empty_file_counts_as_empty(self) -> None:
        self.file.write_text("", encoding="utf-8", newline="\n")
        change = self.run_(automations.async_plan_save(self.hass, None, NEW))
        self.assertIsNone(change.now)


class ScriptCodeTest(WriteGuardCase):
    """M7: the change code of a script binds the script's key."""

    def test_code_of_one_new_script_does_not_save_another(self) -> None:
        foo = self.run_(scripts.async_plan_save(self.hass, "foo", SCRIPT))
        bar = self.run_(scripts.async_plan_save(self.hass, "bar", SCRIPT))
        self.assertNotEqual(foo.code, bar.code)
        with self.assertRaises(definitions.WriteRefused):
            self.run_(
                scripts.async_save(
                    self.hass, "bar", SCRIPT, foo.code, tool="t", context=self.context
                )
            )
        self.assertEqual(
            yaml.safe_load((self.folder / "scripts.yaml").read_text(encoding="utf-8")),
            {},
        )


if __name__ == "__main__":
    unittest.main()
