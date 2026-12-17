"""The tools for the config entries, against the stand-in for Home Assistant.

One tool deletes a config entry, and one changes its title.
"""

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
    UnknownEntry,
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
        self.assertIn("source system", result.data["error"])
        self.assertIn("system_entry true", result.data["error"])
        self.assertIn(backup, self.entry_ids())

    def test_entry_with_the_source_system_is_refused_with_system_entry_false(
        self,
    ) -> None:
        backup = "01JBACKUP0000000000000001"
        self.hass.entries.append(ConfigEntry(backup, "backup", "Backup", "system"))
        result = self.call(entry_id=backup, system_entry=False)
        self.assertTrue(result.error)
        self.assertIn("source system", result.data["error"])

    def test_system_entry_true_gives_a_dry_run_that_warns_of_the_source(self) -> None:
        # An integration with a preview feature can make its entry with the source
        # system only while it holds no entry, so a caller can replace that entry.
        voice = "01JVOICE00000000000000001"
        self.hass.entries.append(
            ConfigEntry(voice, "example_preview", "Example Preview", "system")
        )
        result = self.call(entry_id=voice, system_entry=True)
        self.assertFalse(result.error, result.data)
        self.assertIs(result.data["dry_run"], True)
        self.assertEqual(result.data["entry"]["source"], "system")
        self.assertIn(entry_tools.SYSTEM_TEXT, result.data["warnings"])
        self.assertIn("system_entry true", result.data["next"])
        self.assertIn(voice, self.entry_ids())
        self.assertEqual(self.record_files(), [])

    def test_dry_run_of_another_entry_names_no_system_entry(self) -> None:
        result = self.call(entry_id=FIRST, system_entry=True)
        self.assertFalse(result.error, result.data)
        self.assertNotIn(entry_tools.SYSTEM_TEXT, result.data["warnings"])
        plain = self.call(entry_id=FIRST)
        self.assertNotIn("system_entry", plain.data["next"])
        self.assertEqual(result.data["change_code"], plain.data["change_code"])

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

    def test_system_entry_true_deletes_an_entry_with_the_source_system(self) -> None:
        voice = "01JVOICE00000000000000001"
        self.hass.entries.append(
            ConfigEntry(voice, "example_preview", "Example Preview", "system")
        )
        code = self.call(entry_id=voice, system_entry=True).data["change_code"]
        result = self.call(entry_id=voice, change_code=code, system_entry=True)
        self.assertFalse(result.error, result.data)
        self.assertIs(result.data["done"], True)
        self.assertEqual(result.data["entry"]["source"], "system")
        self.assertEqual(self.entry_ids(), [FIRST, SECOND, BROKER, OWN])
        (path,) = self.record_files()
        kept = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual((kept["id"], kept["before"]["source"]), (voice, "system"))

    def test_code_without_system_entry_leaves_the_system_entry(self) -> None:
        # The change code alone does not lift the refusal: each call names the source.
        voice = "01JVOICE00000000000000001"
        self.hass.entries.append(
            ConfigEntry(voice, "example_preview", "Example Preview", "system")
        )
        code = self.call(entry_id=voice, system_entry=True).data["change_code"]
        result = self.call(entry_id=voice, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("source system", result.data["error"])
        self.assertIn(voice, self.entry_ids())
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


NEW_TITLE = "Zero Reading Renamed"


class TitleCase(EntryToolCase):
    """A test case for the tool that changes the title of an entry."""

    def rename(self, **arguments: Any) -> Any:
        tool = entry_tools.UpdateConfigEntryTool()
        context = SimpleNamespace(context=Context(user_id="user-1"))
        return asyncio.run(
            tool.async_call(self.hass, ToolInput(tool.name, arguments), context)
        )

    def titles(self) -> dict[str, str]:
        return {entry.entry_id: entry.title for entry in self.hass.entries}

    def code(self, entry_id: str, title: str) -> str:
        code: str = self.rename(entry_id=entry_id, title=title).data["change_code"]
        return code


TITLES = {
    FIRST: "Zero Reading",
    SECOND: "Other",
    BROKER: "Broker",
    OWN: "Config Tools",
}


class TitleDryRunTest(TitleCase):
    """The title tool's dry run: a call with no change code."""

    def test_dry_run_shows_both_titles_and_changes_nothing(self) -> None:
        result = self.rename(entry_id=FIRST, title=NEW_TITLE)
        self.assertFalse(result.error, result.data)
        self.assertIs(result.data["dry_run"], True)
        self.assertEqual(result.data["entry_id"], FIRST)
        self.assertEqual(result.data["domain"], "template")
        self.assertEqual(result.data["now"], {"title": "Zero Reading"})
        self.assertEqual(result.data["new"], {"title": NEW_TITLE})
        self.assertIs(result.data["reloads"], False)
        self.assertRegex(result.data["change_code"], r"^[0-9a-f]{16}$")
        self.assertTrue(result.data["next"].startswith(const.SHOW_TEXT))
        self.assertIn(result.data["change_code"], result.data["next"])
        self.assertIn(repr(FIRST), result.data["next"])
        self.assertEqual(self.titles(), TITLES)
        self.assertEqual(self.hass.entry_updates, [])
        self.assertEqual(self.record_files(), [])

    def test_short_form_names_the_same_entry_with_the_same_code(self) -> None:
        full = self.rename(entry_id=FIRST, title=NEW_TITLE)
        short = self.rename(entry_id="template:X001", title=NEW_TITLE)
        self.assertEqual(short.data, full.data)

    def test_dry_run_shows_no_value_of_the_data(self) -> None:
        result = self.rename(entry_id=BROKER, title="MQTT Broker")
        self.assertFalse(result.error, result.data)
        self.assertNotIn(SECRET, json.dumps(result.data))

    def test_empty_title_is_refused(self) -> None:
        for title in ("", "   "):
            with self.subTest(title=title):
                result = self.rename(entry_id=FIRST, title=title)
                self.assertTrue(result.error)
                self.assertIn("a character other than a space", result.data["error"])
        self.assertEqual(self.titles(), TITLES)

    def test_title_that_the_entry_holds_already_is_refused(self) -> None:
        result = self.rename(entry_id=FIRST, title="Zero Reading")
        self.assertTrue(result.error)
        self.assertIn("already", result.data["error"])

    def test_text_that_names_no_entry_is_refused_with_the_reason(self) -> None:
        result = self.rename(entry_id="template:NONE", title=NEW_TITLE)
        self.assertTrue(result.error)
        self.assertIn("No config entry of template", result.data["error"])

    def test_entries_that_the_delete_refuses_take_a_new_title(self) -> None:
        # A title changes no setup and no session, so the entries that the delete
        # refuses keep no refusal here: this integration's own entry, the entry of
        # mcp_server and an entry with the source system.
        mcp = "01JMCP00000000000000000001"
        backup = "01JBACKUP0000000000000001"
        self.hass.entries += [
            ConfigEntry(mcp, "mcp_server", "Assist"),
            ConfigEntry(backup, "backup", "Backup", "system"),
        ]
        for entry_id in (OWN, mcp, backup):
            with self.subTest(entry_id=entry_id):
                result = self.rename(entry_id=entry_id, title="A New Title")
                self.assertFalse(result.error, result.data)


class TitleChangeTest(TitleCase):
    """The title tool's change: a call with a change code."""

    def test_change_sets_the_title_after_the_record(self) -> None:
        code = self.code(FIRST, NEW_TITLE)
        result = self.rename(entry_id=FIRST, title=NEW_TITLE, change_code=code)
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            {key: value for key, value in result.data.items() if key != "record"},
            {
                "done": True,
                "entry_id": FIRST,
                "domain": "template",
                "before": {"title": "Zero Reading"},
                "after": {"title": NEW_TITLE},
                "reloaded": False,
                "require_restart": False,
            },
        )
        self.assertEqual(self.titles(), {**TITLES, FIRST: NEW_TITLE})
        # The UI's command sends only the title, and so does the tool.
        self.assertEqual(self.hass.entry_updates, [(FIRST, {"title": NEW_TITLE})])
        self.assertEqual(self.hass.entry_reloads, [])
        (path,) = self.record_files()
        self.assertEqual(result.data["record"], str(path))
        self.assertIn("config_entry_update", path.name)
        kept = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(
            (kept["tool"], kept["user_id"], kept["kind"], kept["id"]),
            (
                "config_tools__update_config_entry",
                "user-1",
                "config_entry_update",
                FIRST,
            ),
        )
        self.assertEqual(
            kept["before"], {"domain": "template", "title": "Zero Reading"}
        )
        self.assertEqual(kept["after"], {"domain": "template", "title": NEW_TITLE})
        self.assertEqual(
            self.hass.ran_in_executor.index("write_record"),
            len(self.hass.ran_in_executor) - 1,
        )

    def test_change_keeps_each_entity_name_and_each_device_name(self) -> None:
        entities = list(self.hass.entity_registry.entries)
        devices = [
            (device.name, device.name_by_user)
            for device in self.hass.device_registry.devices
        ]
        code = self.code(BROKER, "MQTT Broker")
        result = self.rename(entry_id=BROKER, title="MQTT Broker", change_code=code)
        self.assertIs(result.data["done"], True)
        self.assertEqual(self.hass.entity_registry.entries, entities)
        self.assertEqual(
            [
                (device.name, device.name_by_user)
                for device in self.hass.device_registry.devices
            ],
            devices,
        )

    def test_short_form_changes_with_the_code_of_the_full_id(self) -> None:
        code = self.code(SECOND, "Other Reading")
        result = self.rename(
            entry_id="template:X002", title="Other Reading", change_code=code
        )
        self.assertIs(result.data["done"], True)
        self.assertEqual(self.titles()[SECOND], "Other Reading")

    def test_code_of_another_title_changes_nothing(self) -> None:
        code = self.code(FIRST, "Another Title")
        result = self.rename(entry_id=FIRST, title=NEW_TITLE, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("not the code of this change", result.data["error"])
        self.assertEqual(self.titles(), TITLES)
        self.assertEqual(self.record_files(), [])

    def test_code_of_another_entry_changes_nothing(self) -> None:
        code = self.code(SECOND, NEW_TITLE)
        result = self.rename(entry_id=FIRST, title=NEW_TITLE, change_code=code)
        self.assertTrue(result.error)
        self.assertEqual(self.titles(), TITLES)

    def test_title_that_changed_after_the_dry_run_stays(self) -> None:
        code = self.code(FIRST, NEW_TITLE)
        self.hass.entries[0].title = "Renamed in the UI"
        result = self.rename(entry_id=FIRST, title=NEW_TITLE, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("changed after the dry run", result.data["error"])
        self.assertEqual(self.titles()[FIRST], "Renamed in the UI")
        self.assertEqual(self.record_files(), [])

    def test_change_of_the_options_after_the_dry_run_keeps_the_code(self) -> None:
        # The tool changes only the title, so its code holds only the title.
        code = self.code(FIRST, NEW_TITLE)
        self.hass.entries[0].options["state"] = "{{ 5 }}"
        result = self.rename(entry_id=FIRST, title=NEW_TITLE, change_code=code)
        self.assertFalse(result.error, result.data)
        self.assertEqual(self.titles()[FIRST], NEW_TITLE)

    def test_title_that_changes_while_the_record_is_written_stays(self) -> None:
        # Finding C1: the record write waits in the executor, and the UI can rename
        # the entry then.
        code = self.code(FIRST, NEW_TITLE)

        def rename_in_the_ui() -> None:
            self.hass.entries[0].title = "Renamed in the UI"

        self.hass.after_executor["write_record"] = rename_in_the_ui
        result = self.rename(entry_id=FIRST, title=NEW_TITLE, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("while the tool wrote its record", result.data["error"])
        self.assertEqual(self.titles()[FIRST], "Renamed in the UI")
        self.assertEqual(self.hass.entry_updates, [])
        self.assertEqual(self.record_files(), [])

    def test_entry_that_goes_while_the_record_is_written_gets_no_title(self) -> None:
        code = self.code(FIRST, NEW_TITLE)

        def delete_in_the_ui() -> None:
            self.hass.entries = self.hass.entries[1:]

        self.hass.after_executor["write_record"] = delete_in_the_ui
        result = self.rename(entry_id=FIRST, title=NEW_TITLE, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("while the tool wrote its record", result.data["error"])
        self.assertEqual(self.hass.entry_updates, [])
        self.assertEqual(self.record_files(), [])

    def test_update_that_home_assistant_refuses_gives_the_reason(self) -> None:
        code = self.code(FIRST, NEW_TITLE)
        self.hass.update_fault = UnknownEntry(FIRST)
        result = self.rename(entry_id=FIRST, title=NEW_TITLE, change_code=code)
        self.assertTrue(result.error)
        self.assertIn(f"holds no config entry {FIRST}", result.data["error"])
        self.assertEqual(self.titles(), TITLES)
        self.assertEqual(self.record_files(), [])

    def test_second_call_with_the_same_code_is_refused(self) -> None:
        code = self.code(FIRST, NEW_TITLE)
        self.rename(entry_id=FIRST, title=NEW_TITLE, change_code=code)
        again = self.rename(entry_id=FIRST, title=NEW_TITLE, change_code=code)
        self.assertTrue(again.error)
        self.assertIn("already", again.data["error"])
        self.assertEqual(len(self.record_files()), 1)


LOADED = SimpleNamespace(value="loaded")
FAILED_UNLOAD = SimpleNamespace(value="failed_unload")


class SystemOptionTest(TitleCase):
    """The update tool with the two system options, alone and with a title."""

    def test_dry_run_of_polling_on_a_loaded_entry_says_that_it_reloads(self) -> None:
        self.hass.entries[0].state = LOADED
        result = self.rename(entry_id=FIRST, pref_disable_polling=True)
        self.assertFalse(result.error, result.data)
        self.assertEqual(result.data["now"], {"pref_disable_polling": False})
        self.assertEqual(result.data["new"], {"pref_disable_polling": True})
        self.assertIs(result.data["reloads"], True)
        self.assertIn(result.data["change_code"], result.data["next"])
        self.assertIn("pref_disable_polling True", result.data["next"])
        self.assertEqual(self.hass.entry_updates, [])
        self.assertEqual(self.record_files(), [])

    def test_polling_change_reloads_a_loaded_entry_after_the_record(self) -> None:
        self.hass.entries[0].state = LOADED
        code = self.rename(entry_id=FIRST, pref_disable_polling=True).data[
            "change_code"
        ]
        result = self.rename(
            entry_id=FIRST, pref_disable_polling=True, change_code=code
        )
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            {key: value for key, value in result.data.items() if key != "record"},
            {
                "done": True,
                "entry_id": FIRST,
                "domain": "template",
                "before": {"pref_disable_polling": False},
                "after": {"pref_disable_polling": True},
                "reloaded": True,
                "require_restart": False,
            },
        )
        self.assertIs(self.hass.entries[0].pref_disable_polling, True)
        self.assertEqual(
            self.hass.entry_updates, [(FIRST, {"pref_disable_polling": True})]
        )
        self.assertEqual(self.hass.entry_reloads, [FIRST])
        self.assertIn(f"config_tools reload config entry {FIRST}", self.hass.task_names)
        (path,) = self.record_files()
        kept = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(
            (kept["before"], kept["after"]),
            (
                {"domain": "template", "pref_disable_polling": False},
                {"domain": "template", "pref_disable_polling": True},
            ),
        )

    def test_polling_change_of_an_entry_that_is_not_loaded_reloads_nothing(
        self,
    ) -> None:
        dry = self.rename(entry_id=FIRST, pref_disable_polling=True)
        self.assertIs(dry.data["reloads"], False)
        result = self.rename(
            entry_id=FIRST,
            pref_disable_polling=True,
            change_code=dry.data["change_code"],
        )
        self.assertIs(result.data["done"], True)
        self.assertIs(result.data["reloaded"], False)
        self.assertEqual(self.hass.entry_reloads, [])

    def test_reload_that_fails_to_unload_asks_for_a_restart(self) -> None:
        # Core's command answers so when the reload leaves the state failed_unload
        # (components/config/config_entries.py lines 572 to 580 of 2026.12.2).
        self.hass.entries[0].state = LOADED
        self.hass.reload_result = False
        self.hass.reload_leaves = FAILED_UNLOAD
        code = self.rename(entry_id=FIRST, pref_disable_polling=True).data[
            "change_code"
        ]
        result = self.rename(
            entry_id=FIRST, pref_disable_polling=True, change_code=code
        )
        self.assertFalse(result.error, result.data)
        self.assertIs(result.data["require_restart"], True)
        self.assertIs(result.data["reloaded"], False)

    def test_reload_that_raises_keeps_the_change_and_gives_the_reason(self) -> None:
        self.hass.entries[0].state = LOADED
        self.hass.reload_fault = HomeAssistantError("the setup is in progress")
        code = self.rename(entry_id=FIRST, pref_disable_polling=True).data[
            "change_code"
        ]
        result = self.rename(
            entry_id=FIRST, pref_disable_polling=True, change_code=code
        )
        self.assertTrue(result.error)
        self.assertEqual(result.data["reload_error"], "the setup is in progress")
        self.assertIn("holds the change", result.data["error"])
        self.assertIs(self.hass.entries[0].pref_disable_polling, True)
        self.assertEqual(len(self.record_files()), 1)

    def test_new_entities_change_reloads_nothing(self) -> None:
        self.hass.entries[0].state = LOADED
        dry = self.rename(entry_id=FIRST, pref_disable_new_entities=True)
        self.assertIs(dry.data["reloads"], False)
        result = self.rename(
            entry_id=FIRST,
            pref_disable_new_entities=True,
            change_code=dry.data["change_code"],
        )
        self.assertIs(result.data["done"], True)
        self.assertIs(self.hass.entries[0].pref_disable_new_entities, True)
        self.assertEqual(self.hass.entry_reloads, [])

    def test_title_and_both_options_change_in_one_update(self) -> None:
        given = {
            "title": NEW_TITLE,
            "pref_disable_polling": True,
            "pref_disable_new_entities": True,
        }
        dry = self.rename(entry_id=FIRST, **given)
        self.assertEqual(
            dry.data["now"],
            {
                "title": "Zero Reading",
                "pref_disable_polling": False,
                "pref_disable_new_entities": False,
            },
        )
        self.assertEqual(dry.data["new"], given)
        result = self.rename(
            entry_id=FIRST, change_code=dry.data["change_code"], **given
        )
        self.assertIs(result.data["done"], True)
        self.assertEqual(self.hass.entry_updates, [(FIRST, given)])
        self.assertEqual(result.data["after"], given)

    def test_call_with_no_change_is_refused(self) -> None:
        result = self.rename(entry_id=FIRST)
        self.assertTrue(result.error)
        self.assertIn("at least one", result.data["error"])

    def test_option_that_the_entry_holds_already_is_refused(self) -> None:
        result = self.rename(entry_id=FIRST, pref_disable_new_entities=False)
        self.assertTrue(result.error)
        self.assertIn("pref_disable_new_entities", result.data["error"])
        self.assertIn("already", result.data["error"])

    def test_option_that_changed_after_the_dry_run_stays(self) -> None:
        code = self.rename(entry_id=FIRST, title=NEW_TITLE).data["change_code"]
        self.hass.entries[0].pref_disable_polling = True
        changed = self.rename(
            entry_id=FIRST,
            title=NEW_TITLE,
            pref_disable_polling=False,
            change_code=code,
        )
        self.assertTrue(changed.error)
        self.assertIn("not the code of this change", changed.data["error"])
        code = self.rename(entry_id=FIRST, pref_disable_polling=False).data[
            "change_code"
        ]
        self.hass.entries[0].pref_disable_polling = False
        result = self.rename(
            entry_id=FIRST, pref_disable_polling=False, change_code=code
        )
        self.assertTrue(result.error)
        self.assertIn("already", result.data["error"])
        self.assertEqual(self.record_files(), [])

    def test_option_that_changes_while_the_record_is_written_stays(self) -> None:
        code = self.rename(entry_id=FIRST, pref_disable_polling=True).data[
            "change_code"
        ]

        def change_in_the_ui() -> None:
            self.hass.entries[0].pref_disable_polling = True

        self.hass.after_executor["write_record"] = change_in_the_ui
        result = self.rename(
            entry_id=FIRST, pref_disable_polling=True, change_code=code
        )
        self.assertTrue(result.error)
        self.assertIn("while the tool wrote its record", result.data["error"])
        self.assertEqual(self.hass.entry_updates, [])
        self.assertEqual(self.record_files(), [])


class ToolTest(unittest.TestCase):
    """What the tools say of themselves."""

    def tools(self) -> dict[str, Any]:
        return {tool.name: tool for tool in entry_tools.entry_tools()}

    def test_there_are_three_tools(self) -> None:
        self.assertEqual(
            sorted(self.tools()),
            [
                "config_tools__delete_config_entry",
                "config_tools__get_config_entry_data",
                "config_tools__update_config_entry",
            ],
        )

    def test_tool_can_destroy_and_needs_only_the_entry(self) -> None:
        tool = self.tools()["config_tools__delete_config_entry"]
        self.assertEqual(tool.integration, "config_tools")
        self.assertIs(tool.annotations.read_only, False)
        self.assertIs(tool.annotations.destructive, True)
        keys = {marker.key: type(marker).__name__ for marker in tool.parameters.schema}
        self.assertEqual(
            keys,
            {
                "entry_id": "Required",
                "change_code": "Optional",
                "system_entry": "Optional",
            },
        )

    def test_delete_tool_names_the_system_entry_option(self) -> None:
        description = entry_tools.DeleteConfigEntryTool.description
        self.assertIn("source system", description)
        self.assertIn("system_entry", description)

    def test_title_tool_writes_and_needs_the_entry_and_the_title(self) -> None:
        tool = self.tools()["config_tools__update_config_entry"]
        self.assertEqual(tool.integration, "config_tools")
        self.assertIs(tool.annotations.read_only, False)
        self.assertIs(tool.annotations.idempotent, False)
        keys = {marker.key: type(marker).__name__ for marker in tool.parameters.schema}
        self.assertEqual(
            keys,
            {
                "entry_id": "Required",
                "title": "Optional",
                "pref_disable_polling": "Optional",
                "pref_disable_new_entities": "Optional",
                "change_code": "Optional",
            },
        )

    def test_update_tool_names_both_system_options(self) -> None:
        description = entry_tools.UpdateConfigEntryTool.description
        for text in ("pref_disable_polling", "pref_disable_new_entities", "reloads"):
            self.assertIn(text, description)

    def test_title_tool_says_that_it_changes_no_other_name(self) -> None:
        description = entry_tools.UpdateConfigEntryTool.description
        self.assertIn("no device name", description)
        self.assertIn("no entity name", description)
        self.assertIn("no entity ID", description)


if __name__ == "__main__":
    unittest.main()
