"""The tools for the storage helpers, and the command that they send.

The stand-in for Home Assistant holds helpers of two kinds with their four commands,
and a stand-in for a WebSocket API connection runs a command.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any
import unittest
from unittest import mock

from support import Context, Hass, HelperCollection, RegistryEntry, ToolInput, load

commands = load("commands")
const = load("const")
helper_tools = load("helper_tools")
records = load("records")
definitions = load("definitions")
mapping = load("converter.mapping")


class HelperCase(unittest.TestCase):
    """A test case with the commands of two kinds, and one counter."""

    user_id: str | None = "user-1"

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.hass = hass = Hass(self.folder)
        self.counters = HelperCollection(hass, "counter", ("icon", "step"))
        self.texts = HelperCollection(hass, "input_text", ("icon",))
        self.counters.items["visits"] = {"id": "visits", "name": "Visits", "step": 2}

    def call(self, tool: Any, **arguments: Any) -> Any:
        made = tool()
        context = SimpleNamespace(context=Context(user_id=self.user_id))
        return asyncio.run(
            made.async_call(self.hass, ToolInput(made.name, arguments), context)
        )

    def apply(self, tool: Any, **arguments: Any) -> Any:
        dry = self.call(tool, **arguments)
        self.assertFalse(dry.error, dry.data)
        return self.call(tool, **arguments, change_code=dry.data["change_code"])

    def record_files(self) -> list[Path]:
        folder = self.folder.joinpath(*records.RECORD_FOLDER)
        return sorted(folder.glob("*.json")) if folder.is_dir() else []


class CommandTest(HelperCase):
    """One WebSocket API command from inside Home Assistant."""

    def send(self, message: dict[str, Any], user_id: str | None = "user-1") -> Any:
        return asyncio.run(commands.async_command(self.hass, user_id, message))

    def test_command_returns_the_result_and_closes_its_connection(self) -> None:
        result = self.send({"type": "counter/list"})
        self.assertEqual(result, [{"id": "visits", "name": "Visits", "step": 2}])
        (connection,) = self.hass.connections
        self.assertIs(connection.closed, True)
        self.assertEqual(connection.user.id, "user-1")

    def test_error_answer_raises_with_its_code_and_its_text(self) -> None:
        with self.assertRaises(commands.CommandError) as caught:
            self.send({"type": "counter/delete", "counter_id": "none"})
        self.assertEqual(caught.exception.code, "not_found")
        self.assertIn("Unable to find counter_id none", str(caught.exception))
        self.assertIs(self.hass.connections[0].closed, True)

    def test_command_that_no_integration_registered_is_an_error(self) -> None:
        with self.assertRaises(commands.CommandError) as caught:
            self.send({"type": "timer/list"})
        self.assertEqual(caught.exception.code, "unknown_command")

    def test_call_with_no_user_and_with_an_unknown_user_is_refused(self) -> None:
        for user_id in (None, "no-such-user"):
            with self.assertRaises(definitions.WriteRefused):
                self.send({"type": "counter/list"}, user_id)
        self.assertEqual(self.hass.connections, [])

    def test_command_runs_with_the_rights_of_the_user(self) -> None:
        with self.assertRaises(commands.CommandError) as caught:
            self.send({"type": "counter/create", "name": "A"}, "user-2")
        self.assertEqual(caught.exception.code, "unauthorized")
        self.assertEqual(sorted(self.counters.items), ["visits"])

    def test_command_with_no_answer_ends_after_the_wait(self) -> None:
        self.counters.silent = "list"
        commands.TIMEOUT = 0.05
        self.addCleanup(setattr, commands, "TIMEOUT", 30)
        with self.assertRaises(commands.CommandError) as caught:
            self.send({"type": "counter/list"})
        self.assertEqual(caught.exception.code, "timeout")
        self.assertIs(self.hass.connections[0].closed, True)

    def test_handler_table_of_another_form_is_a_refusal_with_the_version(self) -> None:
        # Finding C2: a changed core part raised an exception that the MCP server
        # turns into a protocol error. Core types the schema slot as a schema or False.
        table = self.hass.data["websocket_api"]
        for registered in (("a handler only",), ("a handler", False)):
            table["counter/create"] = registered
            with self.subTest(registered=registered):
                with self.assertRaises(definitions.WriteRefused) as caught:
                    commands.command_schema(self.hass, "counter/create")
                self.assertIn(
                    "does not fit Home Assistant 0.0.0", str(caught.exception)
                )
                self.assertIn(mapping.TESTED_VERSION, str(caught.exception))

    def test_connection_class_of_another_form_is_a_refusal_with_the_version(
        self,
    ) -> None:
        def changed(*arguments: Any) -> Any:
            raise TypeError("ActiveConnection() takes 7 positional arguments")

        with (
            mock.patch.object(commands.websocket_api, "ActiveConnection", changed),
            self.assertRaises(definitions.WriteRefused) as caught,
        ):
            self.send({"type": "counter/list"})
        self.assertIn("does not fit Home Assistant 0.0.0", str(caught.exception))

    def test_schema_of_a_command_is_the_registered_one_or_none(self) -> None:
        self.assertIsNotNone(commands.command_schema(self.hass, "counter/create"))
        self.assertIsNone(commands.command_schema(self.hass, "timer/create"))


class ListTest(HelperCase):
    """The tool that lists the helpers of a kind."""

    def test_list_returns_each_helper_with_its_entity_and_its_fields(self) -> None:
        self.apply(helper_tools.SaveHelperTool, kind="counter", config={"name": "New"})
        result = self.call(helper_tools.ListHelpersTool, kind="counter")
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            result.data,
            {
                "kind": "counter",
                "helpers": [
                    {
                        "helper_id": "visits",
                        "entity_id": None,
                        "config": {"name": "Visits", "step": 2},
                    },
                    {
                        "helper_id": "new",
                        "entity_id": "counter.new",
                        "config": {"name": "New"},
                    },
                ],
            },
        )

    def test_text_that_is_no_kind_is_refused_by_each_tool(self) -> None:
        for tool, more in (
            (helper_tools.ListHelpersTool, {}),
            (helper_tools.SaveHelperTool, {"config": {"name": "A"}}),
            (helper_tools.DeleteHelperTool, {"helper_id": "a"}),
        ):
            result = self.call(tool, kind="template", **more)
            self.assertTrue(result.error)
            self.assertIn("no kind of a storage helper", result.data["error"])

    def test_kind_whose_integration_is_not_loaded_is_refused(self) -> None:
        result = self.call(helper_tools.ListHelpersTool, kind="timer")
        self.assertTrue(result.error)
        self.assertIn("Its integration timer is not loaded", result.data["error"])


class SaveTest(HelperCase):
    """The tool that makes a helper or changes one."""

    def test_dry_run_of_a_new_helper_validates_and_makes_nothing(self) -> None:
        result = self.call(
            helper_tools.SaveHelperTool, kind="input_text", config={"name": "Note"}
        )
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            (
                result.data["new_helper"],
                result.data["yaml_now"],
                result.data["changes"],
            ),
            (True, None, True),
        )
        self.assertEqual(result.data["yaml_after"], "name: Note\n")
        self.assertEqual(self.texts.items, {})
        self.assertEqual(self.record_files(), [])

    def test_save_makes_the_helper_after_the_record(self) -> None:
        result = self.apply(
            helper_tools.SaveHelperTool,
            kind="input_text",
            config={"name": "My Note", "icon": "mdi:note"},
        )
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            (result.data["done"], result.data["helper_id"], result.data["entity_id"]),
            (True, "my_note", "input_text.my_note"),
        )
        self.assertEqual(result.data["config"], {"name": "My Note", "icon": "mdi:note"})
        self.assertEqual(
            self.texts.items["my_note"],
            {"id": "my_note", "name": "My Note", "icon": "mdi:note"},
        )
        (path,) = self.record_files()
        kept = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(
            (kept["tool"], kept["user_id"], kept["kind"], kept["before"]),
            ("config_tools__save_helper", "user-1", "helper", None),
        )
        self.assertEqual(
            kept["after"],
            {"kind": "input_text", "config": {"name": "My Note", "icon": "mdi:note"}},
        )

    def test_create_that_home_assistant_refuses_leaves_no_record(self) -> None:
        # Home Assistant runs some rules of a collection only in the create (M5).
        self.texts.refuse_create = "Entity needs at least a date or a time"
        result = self.apply(
            helper_tools.SaveHelperTool, kind="input_text", config={"name": "Note"}
        )
        self.assertTrue(result.error)
        self.assertIn("Entity needs at least a date or a time", result.data["error"])
        self.assertEqual(self.record_files(), [])
        self.assertEqual(self.texts.items, {})

    def test_change_code_of_a_create_makes_one_helper_only(self) -> None:
        # A repeated apply call with the same code must not make a second helper
        # (M6).
        arguments = {"kind": "input_text", "config": {"name": "Note"}}
        dry = self.call(helper_tools.SaveHelperTool, **arguments)
        code = dry.data["change_code"]
        first = self.call(helper_tools.SaveHelperTool, **arguments, change_code=code)
        self.assertFalse(first.error, first.data)
        second = self.call(helper_tools.SaveHelperTool, **arguments, change_code=code)
        self.assertTrue(second.error)
        self.assertIn("The change code is not the code", second.data["error"])
        self.assertEqual(len(self.record_files()), 1)

    def test_save_of_some_fields_sends_the_whole_fields(self) -> None:
        dry = self.call(
            helper_tools.SaveHelperTool,
            kind="counter",
            helper_id="visits",
            config={"icon": "mdi:walk"},
        )
        self.assertEqual(dry.data["yaml_now"], "name: Visits\nstep: 2\n")
        self.assertEqual(
            dry.data["yaml_after"], "name: Visits\nstep: 2\nicon: mdi:walk\n"
        )
        self.assertEqual(self.counters.items["visits"].get("icon"), None)
        result = self.apply(
            helper_tools.SaveHelperTool,
            kind="counter",
            helper_id="visits",
            config={"icon": "mdi:walk"},
        )
        self.assertIs(result.data["done"], True)
        self.assertEqual(
            self.counters.items["visits"],
            {"id": "visits", "name": "Visits", "step": 2, "icon": "mdi:walk"},
        )

    def test_field_of_null_leaves_the_helper(self) -> None:
        result = self.apply(
            helper_tools.SaveHelperTool,
            kind="counter",
            helper_id="visits",
            config={"step": None},
        )
        self.assertEqual(result.data["config"], {"name": "Visits"})
        self.assertEqual(
            self.counters.items["visits"], {"id": "visits", "name": "Visits"}
        )

    def test_field_that_the_form_does_not_have_is_refused_in_the_dry_run(self) -> None:
        result = self.call(
            helper_tools.SaveHelperTool, kind="counter", config={"name": "A", "no": 1}
        )
        self.assertTrue(result.error)
        self.assertIn("Home Assistant refuses the fields", result.data["error"])
        self.assertEqual(sorted(self.counters.items), ["visits"])

    def test_key_of_a_command_in_the_fields_is_refused(self) -> None:
        for key in ("id", "type", "counter_id"):
            result = self.call(
                helper_tools.SaveHelperTool,
                kind="counter",
                config={"name": "A", key: "x"},
            )
            self.assertTrue(result.error, key)
            self.assertIn(f"hold no key {key}", result.data["error"])

    def test_helper_that_changed_after_the_dry_run_stays_as_it_is(self) -> None:
        arguments = {"kind": "counter", "helper_id": "visits", "config": {"step": 5}}
        code = self.call(helper_tools.SaveHelperTool, **arguments).data["change_code"]
        self.counters.items["visits"]["name"] = "Renamed"
        result = self.call(helper_tools.SaveHelperTool, **arguments, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("not the code of this change", result.data["error"])
        self.assertEqual(self.counters.items["visits"]["step"], 2)
        self.assertEqual(self.record_files(), [])

    def test_ui_change_during_the_record_write_stops_the_update(self) -> None:
        # Finding C1: the update sends the whole fields that the dry run merged, so a
        # change in the UI while the tool wrote its record went lost.
        arguments = {"kind": "counter", "helper_id": "visits", "config": {"step": 5}}
        code = self.call(helper_tools.SaveHelperTool, **arguments).data["change_code"]
        self.hass.after_executor["write_record"] = lambda: self.counters.items[
            "visits"
        ].update(name="Renamed in the UI")
        result = self.call(helper_tools.SaveHelperTool, **arguments, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("changed while", result.data["error"])
        self.assertEqual(
            self.counters.items["visits"],
            {"id": "visits", "name": "Renamed in the UI", "step": 2},
        )
        self.assertEqual(self.record_files(), [])

    def test_update_with_no_answer_keeps_its_record(self) -> None:
        # Finding C3: core's handler goes on after the tool's wait ends, so the helper
        # can change with no answer, and its record must stay.
        arguments = {"kind": "counter", "helper_id": "visits", "config": {"step": 5}}
        code = self.call(helper_tools.SaveHelperTool, **arguments).data["change_code"]
        self.counters.silent = "update"
        commands.TIMEOUT = 0.05
        self.addCleanup(setattr, commands, "TIMEOUT", 30)
        result = self.call(helper_tools.SaveHelperTool, **arguments, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("no clear result", result.data["error"])
        self.assertEqual(self.counters.items["visits"]["step"], 5)
        (path,) = self.record_files()
        self.assertIn(str(path), result.data["error"])

    def test_update_by_a_user_who_is_no_administrator_is_refused(self) -> None:
        # Core's require_admin guards the update as it guards the create (finding C10).
        self.user_id = "user-2"
        arguments = {"kind": "counter", "helper_id": "visits", "config": {"step": 5}}
        code = self.call(helper_tools.SaveHelperTool, **arguments).data["change_code"]
        result = self.call(helper_tools.SaveHelperTool, **arguments, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("refused the command counter/update", result.data["error"])
        self.assertEqual(self.counters.items["visits"]["step"], 2)
        self.assertEqual(self.record_files(), [])

    def test_helper_that_does_not_exist_is_refused(self) -> None:
        result = self.call(
            helper_tools.SaveHelperTool,
            kind="counter",
            helper_id="none",
            config={"step": 5},
        )
        self.assertTrue(result.error)
        self.assertIn(
            "holds no counter helper with the ID 'none'", result.data["error"]
        )

    def test_user_who_is_no_administrator_gets_the_refusal_of_home_assistant(
        self,
    ) -> None:
        self.user_id = "user-2"
        dry = self.call(
            helper_tools.SaveHelperTool, kind="counter", config={"name": "A"}
        )
        result = self.call(
            helper_tools.SaveHelperTool,
            kind="counter",
            config={"name": "A"},
            change_code=dry.data["change_code"],
        )
        self.assertTrue(result.error)
        self.assertIn("refused the command counter/create", result.data["error"])
        self.assertEqual(sorted(self.counters.items), ["visits"])


class DeleteTest(HelperCase):
    """The tool that deletes a helper."""

    def test_dry_run_shows_the_helper_and_changes_nothing(self) -> None:
        result = self.call(
            helper_tools.DeleteHelperTool, kind="counter", helper_id="visits"
        )
        self.assertFalse(result.error, result.data)
        self.assertEqual(result.data["config"], {"name": "Visits", "step": 2})
        self.assertTrue(result.data["next"].startswith(const.SHOW_TEXT))
        self.assertEqual(sorted(self.counters.items), ["visits"])

    def test_delete_removes_the_helper_and_keeps_its_fields_in_the_record(self) -> None:
        # Finding C9: a save makes the ID and the entity ID from the name, so the
        # record keeps the old entity ID for the automations that name it.
        self.hass.entity_registry.entries.append(
            RegistryEntry("counter.visits", "visits", "counter")
        )
        result = self.apply(
            helper_tools.DeleteHelperTool, kind="counter", helper_id="visits"
        )
        self.assertFalse(result.error, result.data)
        self.assertIs(result.data["done"], True)
        self.assertEqual(self.counters.items, {})
        (path,) = self.record_files()
        kept = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(
            kept["before"],
            {
                "helper_id": "visits",
                "entity_id": "counter.visits",
                "name": "Visits",
                "step": 2,
            },
        )
        self.assertIsNone(kept["after"])

    def test_ui_change_during_the_record_write_stops_the_delete(self) -> None:
        # Finding C1: the record would hold fields that the helper no longer had.
        arguments = {"kind": "counter", "helper_id": "visits"}
        code = self.call(helper_tools.DeleteHelperTool, **arguments).data["change_code"]
        self.hass.after_executor["write_record"] = lambda: self.counters.items[
            "visits"
        ].update(step=9)
        result = self.call(helper_tools.DeleteHelperTool, **arguments, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("changed while", result.data["error"])
        self.assertEqual(self.counters.items["visits"]["step"], 9)
        self.assertEqual(self.record_files(), [])

    def test_delete_with_no_answer_keeps_its_record(self) -> None:
        # Finding C3, for a delete.
        arguments = {"kind": "counter", "helper_id": "visits"}
        code = self.call(helper_tools.DeleteHelperTool, **arguments).data["change_code"]
        self.counters.silent = "delete"
        commands.TIMEOUT = 0.05
        self.addCleanup(setattr, commands, "TIMEOUT", 30)
        result = self.call(helper_tools.DeleteHelperTool, **arguments, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("no clear result", result.data["error"])
        self.assertEqual(self.counters.items, {})
        self.assertEqual(len(self.record_files()), 1)

    def test_delete_by_a_user_who_is_no_administrator_is_refused(self) -> None:
        self.user_id = "user-2"
        arguments = {"kind": "counter", "helper_id": "visits"}
        code = self.call(helper_tools.DeleteHelperTool, **arguments).data["change_code"]
        result = self.call(helper_tools.DeleteHelperTool, **arguments, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("refused the command counter/delete", result.data["error"])
        self.assertEqual(sorted(self.counters.items), ["visits"])
        self.assertEqual(self.record_files(), [])

    def test_helper_that_changed_after_the_dry_run_stays(self) -> None:
        arguments = {"kind": "counter", "helper_id": "visits"}
        code = self.call(helper_tools.DeleteHelperTool, **arguments).data["change_code"]
        self.counters.items["visits"]["step"] = 9
        result = self.call(helper_tools.DeleteHelperTool, **arguments, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("not the code of this removal", result.data["error"])
        self.assertEqual(sorted(self.counters.items), ["visits"])


class ToolTest(unittest.TestCase):
    """What the tools say of themselves."""

    def test_one_tool_only_reads_and_two_can_destroy(self) -> None:
        listing, save, delete = helper_tools.helper_tools()
        self.assertEqual(
            [tool.name for tool in (listing, save, delete)],
            [
                "config_tools__list_helpers",
                "config_tools__save_helper",
                "config_tools__delete_helper",
            ],
        )
        self.assertIs(listing.annotations.read_only, True)
        self.assertIs(save.annotations.read_only, False)
        self.assertIs(delete.annotations.destructive, True)


if __name__ == "__main__":
    unittest.main()
