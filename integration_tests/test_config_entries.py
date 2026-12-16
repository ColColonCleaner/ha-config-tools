"""The tools for the config entries, on a test instance of Home Assistant.

One tool deletes a config entry, and one changes its title. Each test makes a template
sensor helper through the helper form's flow, as the UI does, and reads the config
entries through the UI's endpoint. A test deletes each helper that it made.
"""

from __future__ import annotations

from typing import Any, ClassVar
import unittest

from client import DOMAIN, Instance, ToolReply, from_environment

DELETE = "config_tools__delete_config_entry"
UPDATE = "config_tools__update_config_entry"
TITLE = "Config Tools Test Entry"
NEW_TITLE = "Config Tools Test Entry Renamed"
ENTITY = "sensor.config_tools_test_entry"
RECORDS = "/config_tools/records/"


class ConfigEntryTest(unittest.TestCase):
    """Each test runs against the instance that the environment names."""

    instance: ClassVar[Instance]

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()

    def remove_test_helpers(self) -> None:
        for entry in self.instance.entries("template"):
            if entry["title"] == TITLE:
                self.instance.delete_entry(entry["entry_id"])

    def setUp(self) -> None:
        self.remove_test_helpers()
        self.addCleanup(self.remove_test_helpers)
        self.entry_id = self.instance.make_template_sensor(TITLE, "{{ 7 }}")
        state = self.instance.wait_for_state(ENTITY)
        assert state is not None
        self.assertEqual(state["state"], "7")

    def call(self, **arguments: Any) -> ToolReply:
        return self.instance.call_tool(DELETE, arguments)

    def held(self) -> bool:
        """Return True while Home Assistant holds the helper of this test."""
        return self.entry_id in [
            entry["entry_id"] for entry in self.instance.entries("template")
        ]

    def test_tool_is_in_the_set_and_says_that_it_can_destroy(self) -> None:
        tool = self.instance.tools()[DELETE]
        self.assertIs(tool["annotations"]["readOnlyHint"], False)
        self.assertIs(tool["annotations"]["destructiveHint"], True)
        self.assertEqual(tool["inputSchema"]["required"], ["entry_id"])
        self.assertNotIn(DELETE, self.instance.tools("/api/mcp/assist"))

    def test_dry_run_shows_the_helper_and_changes_nothing(self) -> None:
        reply = self.call(entry_id=self.entry_id)
        self.assertFalse(reply.error, reply.data)
        self.assertIs(reply.data["dry_run"], True)
        self.assertEqual(
            reply.data["entry"],
            {
                "entry_id": self.entry_id,
                "domain": "template",
                "title": TITLE,
                "source": "user",
                "disabled_by": None,
                "integration_type": "helper",
                "holds_setup_data": False,
                "entities": [ENTITY],
                "devices": [],
            },
        )
        self.assertEqual(reply.data["warnings"], [])
        self.assertRegex(reply.data["change_code"], r"^[0-9a-f]{16}$")
        self.assertTrue(self.held())
        self.assertIsNotNone(self.instance.state(ENTITY))

    def test_short_form_of_the_entry_id_names_the_same_entry(self) -> None:
        full = self.call(entry_id=self.entry_id)
        short = self.call(entry_id=f"template:{self.entry_id[-6:]}")
        self.assertFalse(short.error, short.data)
        self.assertEqual(short.data["entry"], full.data["entry"])
        self.assertEqual(short.data["change_code"], full.data["change_code"])

    def test_delete_with_the_code_removes_the_helper_and_its_entity(self) -> None:
        code = self.call(entry_id=self.entry_id).data["change_code"]
        reply = self.call(entry_id=self.entry_id, change_code=code)
        self.assertFalse(reply.error, reply.data)
        self.assertIs(reply.data["done"], True)
        self.assertIs(reply.data["require_restart"], False)
        self.assertEqual(reply.data["entry"]["entities"], [ENTITY])
        self.assertIn(RECORDS, reply.data["record"].replace("\\", "/"))
        self.assertIn(self.entry_id, reply.data["record"])
        self.assertFalse(self.held())
        self.assertIsNone(self.instance.wait_for_state(ENTITY, present=False))
        again = self.call(entry_id=self.entry_id, change_code=code)
        self.assertTrue(again.error)
        self.assertIn("No config entry", again.data["error"])

    def test_code_of_another_state_of_the_entry_changes_nothing(self) -> None:
        reply = self.call(entry_id=self.entry_id, change_code="0" * 16)
        self.assertTrue(reply.error)
        self.assertIn("not the code of this removal", reply.data["error"])
        self.assertTrue(self.held())

    def test_entry_of_this_integration_is_refused(self) -> None:
        (own,) = self.instance.entries(DOMAIN)
        reply = self.call(entry_id=own["entry_id"])
        self.assertTrue(reply.error)
        self.assertIn("its own integration", reply.data["error"])
        self.assertEqual(len(self.instance.entries(DOMAIN)), 1)

    def listed(self) -> list[dict[str, Any]]:
        status, entries = self.instance.request(
            "GET", "/api/config/config_entries/entry"
        )
        self.assertEqual(status, 200, entries)
        return list(entries)

    def test_entry_with_the_source_system_is_refused(self) -> None:
        # Finding C4: core makes such an entry again at each start. Home Assistant
        # OS holds two, the entries of backup and hassio.
        (system, *_) = [e for e in self.listed() if e["source"] == "system"]
        reply = self.call(entry_id=system["entry_id"])
        self.assertTrue(reply.error)
        self.assertIn("source system", reply.data["error"])
        self.assertIn("system_entry true", reply.data["error"])

    def test_entry_with_the_source_system_gets_a_dry_run_with_system_entry(
        self,
    ) -> None:
        # The dry run only: a delete would remove the backup entry or the hassio
        # entry from the test instance until its next start.
        (system, *_) = [e for e in self.listed() if e["source"] == "system"]
        reply = self.call(entry_id=system["entry_id"], system_entry=True)
        self.assertFalse(reply.error, reply.data)
        self.assertIs(reply.data["dry_run"], True)
        self.assertEqual(reply.data["entry"]["source"], "system")
        self.assertTrue(
            any("source system" in warning for warning in reply.data["warnings"]),
            reply.data["warnings"],
        )
        self.assertIn("system_entry true", reply.data["next"])
        self.assertIn(
            system["entry_id"], [entry["entry_id"] for entry in self.listed()]
        )

    def test_setup_of_an_integration_gets_a_warning_in_the_dry_run(self) -> None:
        # Each instance holds entries that are no helpers. The tool refuses an entry
        # with the source system and the mcp_server entry, so the test takes another
        # one (finding C10).
        # The UI's entry list gives no integration type, so the test takes the first
        # dry run whose entry is no helper. A refusal also ends the search, and its
        # assertion below shows it.
        candidates = (
            self.call(entry_id=entry["entry_id"])
            for entry in self.listed()
            if entry["domain"] not in ("template", DOMAIN, "mcp_server")
            and entry["source"] != "system"
        )
        reply = next(
            (
                reply
                for reply in candidates
                if reply.data.get("entry", {}).get("integration_type") != "helper"
            ),
            None,
        )
        assert reply is not None, "The instance holds no setup of an integration."
        self.assertFalse(reply.error, reply.data)
        self.assertEqual(len(reply.data["warnings"]), 1)
        self.assertIn("no helper", reply.data["warnings"][0])


class ConfigEntryTitleTest(unittest.TestCase):
    """The title tool, against the instance that the environment names.

    Each test makes a template sensor helper, and deletes it with either title.
    """

    instance: ClassVar[Instance]

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()

    def remove_test_helpers(self) -> None:
        for entry in self.instance.entries("template"):
            if entry["title"] in (TITLE, NEW_TITLE):
                self.instance.delete_entry(entry["entry_id"])

    def setUp(self) -> None:
        self.remove_test_helpers()
        self.addCleanup(self.remove_test_helpers)
        self.entry_id = self.instance.make_template_sensor(TITLE, "{{ 7 }}")
        state = self.instance.wait_for_state(ENTITY)
        assert state is not None
        self.assertEqual(state["state"], "7")

    def call(self, **arguments: Any) -> ToolReply:
        return self.instance.call_tool(UPDATE, arguments)

    def title(self) -> str:
        """Return the title that Home Assistant holds for this test's entry."""
        (entry,) = [
            entry
            for entry in self.instance.entries("template")
            if entry["entry_id"] == self.entry_id
        ]
        title: str = entry["title"]
        return title

    def test_tool_is_in_the_set_and_says_that_it_writes(self) -> None:
        tool = self.instance.tools()[UPDATE]
        self.assertIs(tool["annotations"]["readOnlyHint"], False)
        self.assertEqual(tool["inputSchema"]["required"], ["entry_id"])
        for key in ("title", "pref_disable_polling", "pref_disable_new_entities"):
            self.assertIn(key, tool["inputSchema"]["properties"])
        self.assertNotIn(UPDATE, self.instance.tools("/api/mcp/assist"))

    def test_dry_run_shows_both_titles_and_changes_nothing(self) -> None:
        reply = self.call(entry_id=self.entry_id, title=NEW_TITLE)
        self.assertFalse(reply.error, reply.data)
        self.assertIs(reply.data["dry_run"], True)
        self.assertEqual(reply.data["entry_id"], self.entry_id)
        self.assertEqual(reply.data["domain"], "template")
        self.assertEqual(reply.data["now"], {"title": TITLE})
        self.assertEqual(reply.data["new"], {"title": NEW_TITLE})
        self.assertIs(reply.data["reloads"], False)
        self.assertRegex(reply.data["change_code"], r"^[0-9a-f]{16}$")
        self.assertEqual(self.title(), TITLE)

    def entry(self) -> dict[str, Any]:
        """Return this test's entry as the UI's endpoint lists it."""
        (entry,) = [
            entry
            for entry in self.instance.entries("template")
            if entry["entry_id"] == self.entry_id
        ]
        return entry

    def test_system_options_change_and_polling_reloads_the_entry(self) -> None:
        held = self.entry()
        self.assertEqual(
            (held["pref_disable_polling"], held["pref_disable_new_entities"]),
            (False, False),
        )
        dry = self.call(entry_id=self.entry_id, pref_disable_polling=True)
        self.assertFalse(dry.error, dry.data)
        self.assertEqual(dry.data["now"], {"pref_disable_polling": False})
        self.assertIs(dry.data["reloads"], True)
        self.assertIs(self.entry()["pref_disable_polling"], False)
        done = self.call(
            entry_id=self.entry_id,
            pref_disable_polling=True,
            change_code=dry.data["change_code"],
        )
        self.assertFalse(done.error, done.data)
        self.assertEqual(
            (
                done.data["done"],
                done.data["after"],
                done.data["reloaded"],
                done.data["require_restart"],
            ),
            (True, {"pref_disable_polling": True}, True, False),
        )
        self.assertIs(self.entry()["pref_disable_polling"], True)
        state = self.instance.wait_for_state(ENTITY)
        assert state is not None
        self.assertEqual(state["state"], "7")
        new_entities = self.call(entry_id=self.entry_id, pref_disable_new_entities=True)
        self.assertIs(new_entities.data["reloads"], False)
        changed = self.call(
            entry_id=self.entry_id,
            pref_disable_new_entities=True,
            change_code=new_entities.data["change_code"],
        )
        self.assertFalse(changed.error, changed.data)
        self.assertIs(changed.data["reloaded"], False)
        self.assertIs(self.entry()["pref_disable_new_entities"], True)
        again = self.call(entry_id=self.entry_id, pref_disable_polling=True)
        self.assertTrue(again.error)
        self.assertIn("already", again.data["error"])

    def test_change_sets_the_title_and_keeps_the_entity(self) -> None:
        registered = self.instance.registry_entry(ENTITY)
        short = f"template:{self.entry_id[-6:]}"
        code = self.call(entry_id=short, title=NEW_TITLE).data["change_code"]
        reply = self.call(entry_id=short, title=NEW_TITLE, change_code=code)
        self.assertFalse(reply.error, reply.data)
        self.assertIs(reply.data["done"], True)
        self.assertEqual(reply.data["entry_id"], self.entry_id)
        self.assertEqual(reply.data["before"], {"title": TITLE})
        self.assertEqual(reply.data["after"], {"title": NEW_TITLE})
        self.assertIn(RECORDS, reply.data["record"].replace("\\", "/"))
        self.assertIn(self.entry_id, reply.data["record"])
        self.assertEqual(self.title(), NEW_TITLE)
        # The entity keeps its entity ID, its names and its state.
        after = self.instance.registry_entry(ENTITY)
        for key in ("entity_id", "name", "original_name", "config_entry_id"):
            with self.subTest(key=key):
                self.assertEqual(after[key], registered[key])
        state = self.instance.state(ENTITY)
        assert state is not None
        self.assertEqual(state["state"], "7")
        self.assertEqual(state["attributes"]["friendly_name"], TITLE)
        again = self.call(entry_id=self.entry_id, title=NEW_TITLE, change_code=code)
        self.assertTrue(again.error)
        self.assertIn("already", again.data["error"])

    def test_empty_title_and_another_code_change_nothing(self) -> None:
        empty = self.call(entry_id=self.entry_id, title=" ")
        self.assertTrue(empty.error)
        self.assertIn("a character other than a space", empty.data["error"])
        other = self.call(entry_id=self.entry_id, title=NEW_TITLE, change_code="0" * 16)
        self.assertTrue(other.error)
        self.assertIn("not the code of this change", other.data["error"])
        self.assertEqual(self.title(), TITLE)


if __name__ == "__main__":
    unittest.main()
