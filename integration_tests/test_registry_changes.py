"""The registry field clear and the device delete on a test instance of Home Assistant.

The clear test makes a template sensor helper, gives its entity a name and an icon
through the UI's command, clears both with the tool, and deletes the helper again. The
delete test asks for the Sun integration's device, whose integration has no device
removal in core 2026.12.2, so the dry run refuses it and nothing changes.
"""

from __future__ import annotations

from typing import Any, ClassVar
import unittest

from client import Instance, ToolReply, from_environment

CLEAR = "config_tools__clear_registry_fields"
DELETE = "config_tools__delete_device"
NAME = "Config Tools Test Clear"


class RegistryChangeTest(unittest.TestCase):
    """Each test runs against the instance that the environment names."""

    instance: ClassVar[Instance]

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()

    def call(self, tool: str, **arguments: Any) -> ToolReply:
        return self.instance.call_tool(tool, arguments)

    def test_both_tools_are_in_the_set(self) -> None:
        tools = self.instance.tools()
        self.assertIn(CLEAR, tools)
        self.assertIn(DELETE, tools)

    def test_a_cleared_name_and_icon_leave_the_entity(self) -> None:
        entry_id = self.instance.make_template_sensor(NAME, "1")
        self.addCleanup(self.instance.delete_entry, entry_id)
        (entity_id,) = [
            entry["entity_id"]
            for entry in self.instance.registry_entities()
            if entry.get("config_entry_id") == entry_id
        ]
        self.instance.update_registry(entity_id, name="Bench", icon="mdi:flash")
        arguments: dict[str, Any] = {
            "entity_ids": [entity_id],
            "fields": ["name", "icon"],
        }
        dry = self.call(CLEAR, **arguments)
        self.assertFalse(dry.error, dry.data)
        self.assertEqual(
            dry.data["items"][0]["now"], {"icon": "mdi:flash", "name": "Bench"}
        )
        done = self.call(CLEAR, **arguments, change_code=dry.data["change_code"])
        self.assertFalse(done.error, done.data)
        entry = self.instance.registry_entry(entity_id)
        self.assertEqual((entry["name"], entry["icon"]), (None, None))
        again = self.call(CLEAR, **arguments)
        self.assertTrue(again.error)
        self.assertIn("nothing to clear", again.data["error"])

    def test_a_device_whose_integration_has_no_removal_is_refused(self) -> None:
        found = self.call("config_tools__list_devices", integration="sun")
        self.assertFalse(found.error, found.data)
        self.assertGreater(found.data["count"], 0)
        device_id = found.data["devices"][0]["id"]
        dry = self.call(DELETE, device_ids=[device_id])
        self.assertTrue(dry.error)
        self.assertIn("sun", dry.data["error"])
        again = self.call("config_tools__list_devices", integration="sun")
        self.assertIn(device_id, [row["id"] for row in again.data["devices"]])


if __name__ == "__main__":
    unittest.main()
