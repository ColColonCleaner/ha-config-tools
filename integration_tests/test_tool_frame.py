"""The frame of the tools on a test instance of Home Assistant.

The test makes one automation through the endpoint of the UI's automation editor, calls
the tool config_tools__delete_automation over MCP for its frame and its dry run, reads
the automation with Home Assistant's own tool automation__get_config, and deletes the
automation at its end.
"""

from __future__ import annotations

import time
import unittest

from client import DOMAIN, TITLE, Instance, from_environment

TOOL = "config_tools__delete_automation"
VENDOR_GET = "automation__get_config"
KEY = "config_tools_test_frame"
ENTITY_ID = f"automation.{KEY}"
EDITOR = f"/api/config/automation/config/{KEY}"
CONFIG = {
    "alias": "Config Tools test frame",
    "description": "An integration test of ha-config-tools made this automation.",
    "triggers": [{"trigger": "time", "at": "03:21:00"}],
    "conditions": [],
    "actions": [{"delay": {"seconds": 1}}],
    "mode": "single",
}


class ToolFrameTest(unittest.TestCase):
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

    def test_tool_is_in_the_set_home_assistant_and_says_that_it_writes(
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
            (False, True, False, False),
        )
        self.assertEqual(tool["inputSchema"]["required"], ["automation"])
        self.assertEqual(
            list(tool["inputSchema"]["properties"]), ["automation", "change_code"]
        )

    def test_tool_is_not_in_the_set_assist(self) -> None:
        self.assertNotIn(TOOL, self.instance.tools("/api/mcp/assist"))

    def test_home_assistant_reads_the_automation_with_its_own_tool(self) -> None:
        # The integration has no get tool, because Home Assistant has its own one.
        self.assertNotIn("config_tools__get_automation", self.instance.tools())
        reply = self.instance.call_tool(VENDOR_GET, {"entity_id": ENTITY_ID})
        self.assertFalse(reply.error)
        self.assertIsNone(reply.protocol_error)
        self.assertEqual(reply.data["entity_id"], ENTITY_ID)
        self.assertEqual(reply.data["config"]["alias"], CONFIG["alias"])
        self.assertEqual(reply.data["config"]["description"], CONFIG["description"])

    def test_dry_run_of_the_delete_changes_nothing(self) -> None:
        reply = self.instance.call_tool(TOOL, {"automation": ENTITY_ID})
        self.assertFalse(reply.error)
        self.assertIsNone(reply.protocol_error)
        self.assertIs(reply.data["dry_run"], True)
        self.assertRegex(reply.data["change_code"], r"^[0-9a-f]{16}$")
        status, _body = self.instance.request("GET", EDITOR)
        self.assertEqual(status, 200)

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


if __name__ == "__main__":
    unittest.main()
