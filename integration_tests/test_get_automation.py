"""The tool config_tools__get_automation on a test instance of Home Assistant.

The test makes one automation through the endpoint of the UI's automation editor, calls
the tool over MCP, compares the result with what that endpoint returns, and deletes the
automation at its end.
"""

from __future__ import annotations

import time
import unittest

from client import DOMAIN, TITLE, Instance, from_environment

TOOL = "config_tools__get_automation"
KEY = "config_tools_test_get"
ENTITY_ID = f"automation.{KEY}"
EDITOR = f"/api/config/automation/config/{KEY}"
CONFIG = {
    "alias": "Config Tools test get",
    "description": "An integration test of ha-config-tools made this automation.",
    "triggers": [{"trigger": "time", "at": "03:21:00"}],
    "conditions": [],
    "actions": [{"delay": {"seconds": 1}}],
    "mode": "single",
}


class GetAutomationTest(unittest.TestCase):
    """Each test runs against the instance that the environment names."""

    instance: Instance

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.entry = cls.instance.set_up_integration()

    def setUp(self) -> None:
        # The clean-up comes first, so a failed assertion leaves no automation (L23).
        self.addCleanup(self._delete_test_automation)
        status, body = self.instance.request("POST", EDITOR, CONFIG)
        self.assertEqual((status, body), (200, {"result": "ok"}))
        self._wait_for_entity()

    def _delete_test_automation(self) -> None:
        status, _body = self.instance.request("GET", EDITOR)
        if status == 200:
            self.instance.request("DELETE", EDITOR)

    def _wait_for_entity(self) -> None:
        """Wait until Home Assistant holds the entity of the test automation."""
        for _attempt in range(40):
            status, state = self.instance.request("GET", f"/api/states/{ENTITY_ID}")
            if status == 200 and state["attributes"].get("id") == KEY:
                return
            time.sleep(0.5)
        self.fail(f"Home Assistant made no entity {ENTITY_ID} in 20 s")

    def test_integration_has_one_loaded_entry(self) -> None:
        self.assertEqual(
            (self.entry["domain"], self.entry["title"], self.entry["state"]),
            (DOMAIN, TITLE, "loaded"),
        )

    def test_tool_is_in_the_set_home_assistant_and_says_that_it_only_reads(
        self,
    ) -> None:
        tool = self.instance.tools()[TOOL]
        notes = tool["annotations"]
        self.assertEqual(
            (
                notes["readOnlyHint"],
                notes["destructiveHint"],
                notes["idempotentHint"],
                notes["openWorldHint"],
            ),
            (True, False, True, False),
        )
        self.assertEqual(tool["inputSchema"]["required"], ["automation"])
        self.assertEqual(list(tool["inputSchema"]["properties"]), ["automation"])

    def test_tool_is_not_in_the_set_assist(self) -> None:
        self.assertNotIn(TOOL, self.instance.tools("/api/mcp/assist"))

    def test_result_is_what_the_editor_endpoint_returns(self) -> None:
        status, in_file = self.instance.request("GET", EDITOR)
        self.assertEqual(status, 200)
        for asked in (KEY, ENTITY_ID):
            with self.subTest(asked=asked):
                reply = self.instance.call_tool(TOOL, {"automation": asked})
                self.assertFalse(reply.error)
                self.assertIsNone(reply.protocol_error)
                self.assertEqual(reply.data["id"], KEY)
                self.assertEqual(reply.data["entity_id"], ENTITY_ID)
                self.assertEqual(reply.data["config"], in_file)
                self.assertIn("alias: Config Tools test get", reply.data["yaml"])
                self.assertRegex(reply.data["content_code"], r"^[0-9a-f]{16}$")
                self.assertNotIn("change_code", reply.data)

    def test_change_in_the_editor_gives_another_content_code(self) -> None:
        first = self.instance.call_tool(TOOL, {"automation": KEY}).data
        changed = {**CONFIG, "description": "A second text."}
        status, body = self.instance.request("POST", EDITOR, changed)
        self.assertEqual((status, body), (200, {"result": "ok"}))
        second = self.instance.call_tool(TOOL, {"automation": KEY}).data
        self.assertNotEqual(second["content_code"], first["content_code"])
        self.assertEqual(second["config"]["description"], "A second text.")

    def test_same_content_gives_the_same_content_code(self) -> None:
        first = self.instance.call_tool(TOOL, {"automation": KEY}).data
        second = self.instance.call_tool(TOOL, {"automation": ENTITY_ID}).data
        self.assertEqual(second["content_code"], first["content_code"])

    def test_unknown_automation_is_an_error_of_the_tool(self) -> None:
        asked = "automation.config_tools_no_such_entity"
        reply = self.instance.call_tool(TOOL, {"automation": asked})
        self.assertTrue(reply.error)
        self.assertIsNone(reply.protocol_error)
        self.assertIn(asked, reply.data["error"])

    def test_call_with_no_argument_is_an_error_of_the_tool(self) -> None:
        reply = self.instance.call_tool(TOOL, {})
        self.assertTrue(reply.error)
        self.assertIsNone(reply.protocol_error)
        self.assertEqual(
            reply.data["error"],
            "The arguments do not fit this tool: "
            "required key not provided at 'automation'",
        )

    def test_argument_of_the_wrong_type_is_an_error_of_the_tool(self) -> None:
        reply = self.instance.call_tool(TOOL, {"automation": 123})
        self.assertTrue(reply.error)
        self.assertIsNone(reply.protocol_error)
        self.assertIn("expected str at 'automation'", reply.data["error"])

    def test_argument_that_the_schema_does_not_hold_is_an_error_of_the_tool(
        self,
    ) -> None:
        reply = self.instance.call_tool(TOOL, {"automation": "x", "extra": 1})
        self.assertTrue(reply.error)
        self.assertIsNone(reply.protocol_error)
        self.assertIn("extra", reply.data["error"])

    def test_deleted_automation_is_no_longer_found(self) -> None:
        status, body = self.instance.request("DELETE", EDITOR)
        self.assertEqual((status, body), (200, {"result": "ok"}))
        reply = self.instance.call_tool(TOOL, {"automation": KEY})
        self.assertTrue(reply.error)


if __name__ == "__main__":
    unittest.main()
