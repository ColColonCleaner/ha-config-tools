"""The tools config_tools__save_automation and config_tools__delete_automation.

Each test runs against a test instance of Home Assistant, over MCP. It compares what a
tool did with what the UI automation editor's endpoint returns, and it deletes
each automation that it made.
"""

from __future__ import annotations

from typing import Any, ClassVar
import unittest

from client import Instance, from_environment

SAVE = "config_tools__save_automation"
DELETE = "config_tools__delete_automation"
KEY = "config_tools_test_write"
EDITOR = "/api/config/automation/config/"
CONFIG: dict[str, Any] = {
    "mode": "single",
    "actions": [{"delay": {"seconds": 1}}],
    "conditions": [],
    "alias": "Config Tools test write",
    "triggers": [{"trigger": "time", "at": "03:22:00"}],
    "description": "An integration test of ha-config-tools made this automation.",
}


class WriteAutomationTest(unittest.TestCase):
    """Each test starts with one automation that the editor's endpoint made."""

    instance: ClassVar[Instance]

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()

    def setUp(self) -> None:
        self.made = [KEY]
        self.addCleanup(self._delete_test_automations)
        status, body = self.instance.request("POST", EDITOR + KEY, CONFIG)
        self.assertEqual((status, body), (200, {"result": "ok"}))
        self.entity_id = self.instance.automation_entity(KEY)

    def _delete_test_automations(self) -> None:
        for key in self.made:
            self.instance.delete_automation_if_present(key)

    def in_editor(self, key: str) -> tuple[int, Any]:
        return self.instance.request("GET", EDITOR + key)

    def save(self, **arguments: Any):
        return self.instance.call_tool(SAVE, arguments)

    def delete(self, **arguments: Any):
        return self.instance.call_tool(DELETE, arguments)

    def test_both_tools_are_in_the_set_and_say_that_they_change_what_exists(
        self,
    ) -> None:
        tools = self.instance.tools()
        for name, required in ((SAVE, ["config"]), (DELETE, ["automation"])):
            with self.subTest(name=name):
                notes = tools[name]["annotations"]
                self.assertEqual(
                    (
                        notes["readOnlyHint"],
                        notes["destructiveHint"],
                        notes["idempotentHint"],
                        notes["openWorldHint"],
                    ),
                    (False, True, False, False),
                )
                self.assertEqual(tools[name]["inputSchema"]["required"], required)
        assist = self.instance.tools("/api/mcp/assist")
        self.assertNotIn(SAVE, assist)
        self.assertNotIn(DELETE, assist)

    def test_dry_run_of_a_new_automation_changes_nothing(self) -> None:
        dry = self.save(config=CONFIG)
        self.assertFalse(dry.error)
        self.assertIsNone(dry.protocol_error)
        self.assertIs(dry.data["dry_run"], True)
        self.assertIs(dry.data["exists"], False)
        self.assertIsNone(dry.data["now"])
        self.assertIn("alias: Config Tools test write", dry.data["new"])
        self.assertRegex(dry.data["change_code"], r"^[0-9a-f]{16}$")
        self.assertEqual(self.in_editor(dry.data["id"])[0], 404)

    def test_save_makes_a_new_automation_that_home_assistant_loads(self) -> None:
        config = {**CONFIG, "alias": "Config Tools test write new"}
        dry = self.save(config=config)
        key = dry.data["id"]
        self.made.append(key)
        done = self.save(
            config=config, automation=key, change_code=dry.data["change_code"]
        )
        self.assertFalse(done.error, done.data)
        self.assertIs(done.data["done"], True)
        self.assertEqual(done.data["id"], key)
        status, in_file = self.in_editor(key)
        self.assertEqual(status, 200)
        self.assertEqual(done.data["config"], in_file)
        self.assertEqual(done.data["yaml"], dry.data["new"])
        entity_id = self.instance.automation_entity(key)
        self.assertEqual(done.data["entity_id"], entity_id)
        self.assertEqual(done.data["state"], "on")
        self.assertIn("/config_tools/records/", done.data["record"])
        self.assertTrue(done.data["record"].endswith(".json"))

    def test_older_keys_take_their_current_names_in_the_file(self) -> None:
        # Finding B8: the description says that the validation renames older keys in
        # the file. Core's schema renames them in place, which this test proves.
        older = {
            "alias": "Config Tools test write older keys",
            "trigger": [{"platform": "time", "at": "03:23:00"}],
            "condition": [],
            "action": [
                {
                    "service": "logbook.log",
                    "data": {"name": "Config Tools", "message": "test"},
                }
            ],
            "mode": "single",
        }
        dry = self.save(config=older)
        key = dry.data["id"]
        self.made.append(key)
        done = self.save(
            config=older, automation=key, change_code=dry.data["change_code"]
        )
        self.assertFalse(done.error, done.data)
        status, in_file = self.in_editor(key)
        self.assertEqual(status, 200)
        names = ("trigger", "triggers", "condition", "conditions", "action", "actions")
        self.assertEqual(
            (
                sorted(name for name in in_file if name in names),
                in_file["actions"][0].get("action"),
                "service" in in_file["actions"][0],
            ),
            (["actions", "conditions", "triggers"], "logbook.log", False),
        )

    def test_saved_item_is_what_the_editor_endpoint_writes(self) -> None:
        other = KEY + "_by_the_tool"
        self.made.append(other)
        dry = self.save(config=CONFIG, automation=other)
        done = self.save(
            config=CONFIG, automation=other, change_code=dry.data["change_code"]
        )
        self.assertFalse(done.error, done.data)
        by_editor = self.in_editor(KEY)[1]
        by_tool = self.in_editor(other)[1]
        self.assertEqual(list(by_tool), list(by_editor))
        self.assertEqual(
            {name: value for name, value in by_tool.items() if name != "id"},
            {name: value for name, value in by_editor.items() if name != "id"},
        )
        self.assertEqual(by_tool["id"], other)

    def test_save_replaces_an_existing_automation(self) -> None:
        changed = {**CONFIG, "description": "A second text."}
        dry = self.save(config=changed, automation=self.entity_id)
        self.assertIs(dry.data["exists"], True)
        self.assertEqual(dry.data["id"], KEY)
        self.assertIn("An integration test of ha-config-tools", dry.data["now"])
        self.assertIn("A second text.", dry.data["new"])
        self.assertEqual(self.in_editor(KEY)[1]["description"], CONFIG["description"])
        done = self.save(
            config=changed, automation=KEY, change_code=dry.data["change_code"]
        )
        self.assertFalse(done.error, done.data)
        self.assertEqual(self.in_editor(KEY)[1]["description"], "A second text.")
        self.assertEqual(done.data["entity_id"], self.entity_id)

    def test_change_code_is_refused_after_a_change_in_the_editor(self) -> None:
        changed = {**CONFIG, "description": "Written by the tool."}
        dry = self.save(config=changed, automation=KEY)
        by_editor = {**CONFIG, "description": "Written by the editor."}
        status, _body = self.instance.request("POST", EDITOR + KEY, by_editor)
        self.assertEqual(status, 200)
        late = self.save(
            config=changed, automation=KEY, change_code=dry.data["change_code"]
        )
        self.assertTrue(late.error)
        self.assertIn("Make a new dry run", late.data["error"])
        self.assertEqual(
            self.in_editor(KEY)[1]["description"], "Written by the editor."
        )

    def test_change_code_fits_one_save_only(self) -> None:
        changed = {**CONFIG, "description": "A second text."}
        dry = self.save(config=changed, automation=KEY)
        first = self.save(
            config=changed, automation=KEY, change_code=dry.data["change_code"]
        )
        second = self.save(
            config=changed, automation=KEY, change_code=dry.data["change_code"]
        )
        self.assertFalse(first.error, first.data)
        self.assertTrue(second.error)

    def test_change_code_with_no_automation_is_refused(self) -> None:
        refused = self.save(config=CONFIG, change_code="0" * 16)
        self.assertTrue(refused.error)
        self.assertIn("the ID that the dry run returned", refused.data["error"])

    def test_configuration_that_home_assistant_refuses_changes_nothing(self) -> None:
        bad = {**CONFIG, "triggers": [{"trigger": "config_tools_no_such_trigger"}]}
        refused = self.save(config=bad, automation=KEY)
        self.assertTrue(refused.error)
        self.assertIsNone(refused.protocol_error)
        self.assertIn("Home Assistant refuses the configuration", refused.data["error"])
        self.assertEqual(self.in_editor(KEY)[1]["triggers"], CONFIG["triggers"])

    def test_delete_is_a_dry_run_first(self) -> None:
        dry = self.delete(automation=self.entity_id)
        self.assertFalse(dry.error, dry.data)
        self.assertIs(dry.data["dry_run"], True)
        self.assertEqual(dry.data["id"], KEY)
        self.assertIn("alias: Config Tools test write", dry.data["now"])
        self.assertIsNone(dry.data["new"])
        self.assertEqual(self.in_editor(KEY)[0], 200)

    def test_delete_takes_the_automation_and_its_entity_away(self) -> None:
        dry = self.delete(automation=KEY)
        done = self.delete(automation=KEY, change_code=dry.data["change_code"])
        self.assertFalse(done.error, done.data)
        self.assertIs(done.data["done"], True)
        self.assertIsNone(done.data["config"])
        self.assertEqual(self.in_editor(KEY)[0], 404)
        self.assertIsNone(self.instance.automation_entity(KEY, present=False))
        self.assertIn("/config_tools/records/", done.data["record"])

    def test_delete_with_a_wrong_change_code_changes_nothing(self) -> None:
        refused = self.delete(automation=KEY, change_code="0" * 16)
        self.assertTrue(refused.error)
        self.assertEqual(self.in_editor(KEY)[0], 200)

    def test_change_code_of_a_save_does_not_delete(self) -> None:
        dry = self.save(config=CONFIG, automation=KEY)
        refused = self.delete(automation=KEY, change_code=dry.data["change_code"])
        self.assertTrue(refused.error)
        self.assertEqual(self.in_editor(KEY)[0], 200)

    def test_delete_of_an_unknown_automation_is_an_error_of_the_tool(self) -> None:
        refused = self.delete(automation="config_tools_no_such_automation")
        self.assertTrue(refused.error)
        self.assertIsNone(refused.protocol_error)


if __name__ == "__main__":
    unittest.main()
