"""The tool that deletes a config entry, against the stand-in for Home Assistant."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any
import unittest

from support import (
    ConfigEntry,
    Context,
    Device,
    Hass,
    HomeAssistantError,
    RegistryEntry,
    ToolInput,
    load,
)

const = load("const")
entry_tools = load("entry_tools")
records = load("records")

FIRST = "01JABCDEFGHJKMNPQRSTVWX001"
SECOND = "01JABCDEFGHJKMNPQRSTVWX002"
BROKER = "01JBROKER00000000000000001"
OWN = "01JOWN00000000000000000001"
SECRET = "the-value-that-no-output-may-hold"


class EntryToolCase(unittest.TestCase):
    """A test case with two helpers, one setup of an integration, and this integration."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.hass = hass = Hass(self.folder)
        hass.integration_types = {"template": "helper", "mqtt": "service"}
        hass.entries = [
            ConfigEntry(
                FIRST, "template", "Zero Reading", options={"state": "{{ 0 }}"}
            ),
            ConfigEntry(SECOND, "template", "Other", options={"state": "{{ 1 }}"}),
            ConfigEntry(BROKER, "mqtt", "Broker", data={"password": SECRET}),
            ConfigEntry(OWN, "config_tools", "Config Tools"),
        ]
        hass.entity_registry.entries = [
            RegistryEntry(
                "sensor.zero_reading",
                FIRST,
                "template",
                FIRST,
                "My Zero",
                "Zero Reading",
            ),
            RegistryEntry("sensor.other", SECOND, "template", SECOND),
            RegistryEntry("sensor.broker_state", "b1", "mqtt", BROKER),
            RegistryEntry("sensor.of_a_yaml_file", "y1", "template"),
        ]
        hass.device_registry.devices = [
            Device("Broker hub", {BROKER}),
            Device("Shared", {BROKER, SECOND}, name_by_user="Shared by two"),
        ]

    def call(self, **arguments: Any) -> Any:
        tool = entry_tools.DeleteConfigEntryTool()
        context = SimpleNamespace(context=Context(user_id="user-1"))
        return asyncio.run(
            tool.async_call(self.hass, ToolInput(tool.name, arguments), context)
        )

    def record_files(self) -> list[Path]:
        folder = self.folder.joinpath(*records.RECORD_FOLDER)
        return sorted(folder.glob("*.json")) if folder.is_dir() else []

    def entry_ids(self) -> list[str]:
        return [entry.entry_id for entry in self.hass.entries]


class DryRunTest(EntryToolCase):
    """A call with no change code."""

    def test_dry_run_shows_the_entry_and_changes_nothing(self) -> None:
        result = self.call(entry_id=FIRST)
        self.assertFalse(result.error)
        self.assertIs(result.data["dry_run"], True)
        self.assertEqual(
            result.data["entry"],
            {
                "entry_id": FIRST,
                "domain": "template",
                "title": "Zero Reading",
                "source": "user",
                "disabled_by": None,
                "integration_type": "helper",
                "holds_setup_data": False,
                "entities": ["sensor.zero_reading"],
                "devices": [],
            },
        )
        self.assertEqual(result.data["warnings"], [])
        self.assertRegex(result.data["change_code"], r"^[0-9a-f]{16}$")
        self.assertIn(result.data["change_code"], result.data["next"])
        self.assertTrue(result.data["next"].startswith(const.SHOW_TEXT))
        self.assertEqual(self.entry_ids(), [FIRST, SECOND, BROKER, OWN])
        self.assertEqual(self.record_files(), [])
        self.assertEqual(self.hass.task_names, [])

    def test_short_form_names_the_same_entry_with_the_same_code(self) -> None:
        full = self.call(entry_id=FIRST)
        short = self.call(entry_id="template:X001")
        self.assertEqual(short.data["entry"], full.data["entry"])
        self.assertEqual(short.data["change_code"], full.data["change_code"])

    def test_setup_of_an_integration_gets_a_warning_and_shows_no_data(self) -> None:
        result = self.call(entry_id=BROKER)
        self.assertEqual(result.data["warnings"], [entry_tools.NO_HELPER_TEXT])
        self.assertIs(result.data["entry"]["holds_setup_data"], True)
        self.assertEqual(
            result.data["entry"]["devices"], ["Broker hub", "Shared by two"]
        )
        self.assertNotIn(SECRET, json.dumps(result.data))

    def test_entry_of_the_mcp_server_is_refused(self) -> None:
        # The session's own connection runs through this entry (L11).
        mcp = "01JMCP00000000000000000001"
        self.hass.entries.append(ConfigEntry(mcp, "mcp_server", "Assist"))
        result = self.call(entry_id=mcp)
        self.assertTrue(result.error)
        self.assertIn("mcp_server", result.data["error"])
        self.assertIn(mcp, self.entry_ids())

    def test_entry_that_home_assistant_makes_itself_is_refused(self) -> None:
        # Finding C4: core makes an entry with the source system at each start, such
        # as the backup entry, so a delete lasts only until the next restart.
        backup = "01JBACKUP0000000000000001"
        self.hass.entries.append(ConfigEntry(backup, "backup", "Backup", "system"))
        result = self.call(entry_id=backup)
        self.assertTrue(result.error)
        self.assertIn("system", result.data["error"])
        self.assertIn(backup, self.entry_ids())

    def test_dry_run_shows_the_state_of_the_entry(self) -> None:
        # The state shows a broken entry before its removal (L11).
        self.hass.entries[0].state = SimpleNamespace(value="setup_retry")
        result = self.call(entry_id=FIRST)
        self.assertEqual(result.data["state"], "setup_retry")
        self.assertNotIn("state", result.data["entry"])

    def test_entry_of_this_integration_is_refused(self) -> None:
        result = self.call(entry_id=OWN)
        self.assertTrue(result.error)
        self.assertIn("its own integration", result.data["error"])

    def test_text_that_names_no_entry_is_refused_with_the_reason(self) -> None:
        result = self.call(entry_id="template:NONE")
        self.assertTrue(result.error)
        self.assertIn("No config entry of template", result.data["error"])

    def test_integration_that_home_assistant_does_not_know_has_no_type(self) -> None:
        self.hass.integration_types.pop("mqtt")
        result = self.call(entry_id=BROKER)
        self.assertIsNone(result.data["entry"]["integration_type"])
        self.assertEqual(result.data["warnings"], [entry_tools.NO_HELPER_TEXT])


class DeleteTest(EntryToolCase):
    """A call with a change code."""

    def code(self, entry_id: str) -> str:
        code: str = self.call(entry_id=entry_id).data["change_code"]
        return code

    def test_delete_removes_the_entry_with_its_entities_after_the_record(self) -> None:
        result = self.call(entry_id=FIRST, change_code=self.code(FIRST))
        self.assertFalse(result.error, result.data)
        self.assertIs(result.data["done"], True)
        self.assertIs(result.data["require_restart"], False)
        self.assertEqual(result.data["entry"]["entities"], ["sensor.zero_reading"])
        self.assertEqual(self.entry_ids(), [SECOND, BROKER, OWN])
        self.assertEqual(
            [entry.entity_id for entry in self.hass.entity_registry.entries],
            ["sensor.other", "sensor.broker_state", "sensor.of_a_yaml_file"],
        )
        (path,) = self.record_files()
        self.assertEqual(result.data["record"], str(path))
        kept = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(
            (kept["tool"], kept["user_id"], kept["kind"], kept["id"], kept["after"]),
            (
                "config_tools__delete_config_entry",
                "user-1",
                "config_entry",
                FIRST,
                None,
            ),
        )
        self.assertEqual(kept["before"]["options"], {"state": "{{ 0 }}"})
        self.assertEqual(kept["before"]["data_keys"], [])
        self.assertEqual(
            kept["before"]["entities"],
            [
                {
                    "entity_id": "sensor.zero_reading",
                    "unique_id": FIRST,
                    "name": "My Zero",
                    "original_name": "Zero Reading",
                    "platform": "template",
                }
            ],
        )
        self.assertIn("write_record", self.hass.ran_in_executor)
        self.assertEqual(
            self.hass.task_names, [f"config_tools remove config entry {FIRST}"]
        )

    def test_short_form_deletes_with_the_code_of_the_full_id(self) -> None:
        result = self.call(entry_id="template:X002", change_code=self.code(SECOND))
        self.assertIs(result.data["done"], True)
        self.assertEqual(self.entry_ids(), [FIRST, BROKER, OWN])
        self.assertEqual(
            [device.name for device in self.hass.device_registry.devices],
            ["Broker hub", "Shared"],
        )

    def test_code_of_another_entry_changes_nothing(self) -> None:
        result = self.call(entry_id=FIRST, change_code=self.code(SECOND))
        self.assertTrue(result.error)
        self.assertIn("not the code of this removal", result.data["error"])
        self.assertEqual(self.entry_ids(), [FIRST, SECOND, BROKER, OWN])
        self.assertEqual(self.record_files(), [])

    def test_entry_whose_options_changed_after_the_dry_run_stays(self) -> None:
        code = self.code(FIRST)
        self.hass.entries[0].options["state"] = "{{ 5 }}"
        result = self.call(entry_id=FIRST, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("changed after the dry run", result.data["error"])
        self.assertEqual(self.entry_ids(), [FIRST, SECOND, BROKER, OWN])

    def test_entry_that_got_an_entity_after_the_dry_run_stays(self) -> None:
        code = self.code(FIRST)
        self.hass.entity_registry.entries.append(
            RegistryEntry("sensor.new", "n1", "template", FIRST)
        )
        result = self.call(entry_id=FIRST, change_code=code)
        self.assertTrue(result.error)
        self.assertEqual(self.entry_ids(), [FIRST, SECOND, BROKER, OWN])

    def test_record_of_a_setup_holds_the_names_of_its_data_and_no_value(self) -> None:
        result = self.call(entry_id=BROKER, change_code=self.code(BROKER))
        self.assertIs(result.data["done"], True)
        self.assertNotIn(SECRET, json.dumps(result.data))
        (path,) = self.record_files()
        text = path.read_text(encoding="utf-8")
        self.assertNotIn(SECRET, text)
        self.assertEqual(json.loads(text)["before"]["data_keys"], ["password"])
        self.assertEqual(
            [device.name for device in self.hass.device_registry.devices], ["Shared"]
        )

    def test_removal_that_home_assistant_refuses_gives_the_reason(self) -> None:
        code = self.code(FIRST)
        self.hass.remove_fault = HomeAssistantError("the entry is in a setup")
        result = self.call(entry_id=FIRST, change_code=code)
        self.assertTrue(result.error)
        self.assertEqual(
            result.data["error"],
            "Home Assistant refused the removal: the entry is in a setup",
        )
        self.assertEqual(self.entry_ids(), [FIRST, SECOND, BROKER, OWN])
        self.assertEqual(len(self.record_files()), 1)

    def test_entry_that_is_still_there_after_the_removal_is_an_error(self) -> None:
        code = self.code(FIRST)
        self.hass.remove_leaves_the_entry = True
        result = self.call(entry_id=FIRST, change_code=code)
        self.assertTrue(result.error)
        self.assertIs(result.data["done"], False)
        self.assertIs(result.data["require_restart"], True)
        self.assertIn("still holds the entry", result.data["error"])


class ToolTest(unittest.TestCase):
    """What the tool says of itself."""

    def test_tool_can_destroy_and_needs_only_the_entry(self) -> None:
        (tool,) = entry_tools.entry_tools()
        self.assertEqual(tool.name, "config_tools__delete_config_entry")
        self.assertEqual(tool.integration, "config_tools")
        self.assertIs(tool.annotations.read_only, False)
        self.assertIs(tool.annotations.destructive, True)
        keys = {marker.key: type(marker).__name__ for marker in tool.parameters.schema}
        self.assertEqual(keys, {"entry_id": "Required", "change_code": "Optional"})


if __name__ == "__main__":
    unittest.main()
