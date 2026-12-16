"""The MQTT, Bluetooth and app tools on a test instance of Home Assistant.

Each tool sends a command of core, so each test proves the command's name, its schema
and its answer on a real instance. A test instance need not hold a broker, a Bluetooth
scanner or an installed app, and these tests install and set up none:

- With no loaded MQTT entry, both MQTT tools refuse before their command. The test then
  sends mqtt/subscribe itself, as the UI does, and core refuses it too. With a loaded
  entry, the tests read a topic filter for 1 second and one MQTT device's debug info.
- The Bluetooth read subscribes for 2 seconds. Core sends its result with or without a
  scanner, and the rows are the advertisements that the instance holds.
- The app tool reads an app that does not exist, and the Supervisor's refusal comes
  back. With an installed app, a test also reads that app's options. No test changes
  an app.
"""

from __future__ import annotations

import csv
import io
from typing import Any, ClassVar
import unittest

from client import Instance, ToolReply, from_environment

DEBUG = "config_tools__get_mqtt_debug_info"
MESSAGES = "config_tools__read_mqtt_messages"
ADVERTISEMENTS = "config_tools__read_bluetooth_advertisements"
APP = "config_tools__app_options"
NO_APP = "config_tools_test_no_such_app"


def _rows(data: dict[str, Any]) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(data["csv"])))


class ListeningAndAppTest(unittest.TestCase):
    """Each test runs against the instance that the environment names."""

    instance: ClassVar[Instance]
    mqtt_loaded: ClassVar[bool]

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()
        cls.mqtt_loaded = any(
            entry.get("state") == "loaded" for entry in cls.instance.entries("mqtt")
        )

    # The tool's name is positional only, so a tool argument `name` reaches the tool.
    def call(self, tool: str, /, **arguments: object) -> ToolReply:
        reply = self.instance.call_tool(tool, arguments)
        self.assertIsNone(reply.protocol_error, tool)
        return reply

    def test_the_four_tools_are_in_the_set(self) -> None:
        tools = self.instance.tools()
        for name in (DEBUG, MESSAGES, ADVERTISEMENTS):
            with self.subTest(tool=name):
                notes = tools[name]["annotations"]
                self.assertEqual(
                    (notes["readOnlyHint"], notes["destructiveHint"]), (True, False)
                )
        notes = tools[APP]["annotations"]
        self.assertEqual(
            (notes["readOnlyHint"], notes["destructiveHint"]), (False, True)
        )
        self.assertEqual(tools[APP]["inputSchema"]["required"], ["app"])
        self.assertEqual(tools[MESSAGES]["inputSchema"]["required"], ["topic"])

    def test_mqtt_messages(self) -> None:
        reply = self.call(MESSAGES, topic="config_tools_test/#", seconds=1)
        if not self.mqtt_loaded:
            self.assertTrue(reply.error)
            self.assertIn("no loaded MQTT entry", reply.data["error"])
            (answer,) = self.instance.websocket(
                {"type": "mqtt/subscribe", "topic": "config_tools_test/#"}
            )
            self.assertFalse(answer["success"], answer)
            return
        self.assertFalse(reply.error, reply.data)
        self.assertEqual(reply.data["seconds"], 1)
        self.assertEqual(len(_rows(reply.data)), reply.data["count"])

    def test_mqtt_debug_info(self) -> None:
        (answer,) = self.instance.websocket({"type": "config/device_registry/list"})
        entries = {entry["entry_id"] for entry in self.instance.entries("mqtt")}
        devices = [
            device["id"]
            for device in answer["result"]
            if entries & set(device.get("config_entries") or [])
        ]
        if not devices:
            reply = self.call(DEBUG, device_ids=["config_tools_test_no_device"])
            self.assertTrue(reply.error)
            return
        reply = self.call(DEBUG, device_ids=devices[:1])
        if not self.mqtt_loaded:
            self.assertTrue(reply.error)
            self.assertIn("no loaded MQTT entry", reply.data["error"])
            return
        self.assertFalse(reply.error, reply.data)
        self.assertEqual(reply.data["devices"][0]["device_id"], devices[0])

    def test_bluetooth_advertisements(self) -> None:
        reply = self.call(ADVERTISEMENTS, seconds=2)
        self.assertFalse(reply.error, reply.data)
        rows = _rows(reply.data)
        self.assertEqual(len(rows), min(reply.data["count"], 200))
        self.assertTrue(reply.data["csv"].startswith("address,name,source,rssi,"))
        grouped = self.call(ADVERTISEMENTS, seconds=1, group_by_source=True)
        self.assertFalse(grouped.error, grouped.data)
        self.assertTrue(
            grouped.data["csv"].startswith("source,addresses,advertisements")
        )
        refused = self.call(ADVERTISEMENTS, data_prefix="0215")
        self.assertTrue(refused.error)

    def test_an_app_that_does_not_exist_gives_the_supervisor_reason(self) -> None:
        reply = self.call(APP, app=NO_APP)
        self.assertTrue(reply.error)
        self.assertIn("supervisor/api", reply.data["error"])
        self.assertIn(NO_APP, reply.data["error"])
        dry = self.call(APP, app=NO_APP, restart=True)
        self.assertTrue(dry.error)

    def test_an_installed_app_reads(self) -> None:
        (answer,) = self.instance.websocket(
            {"type": "supervisor/api", "endpoint": "/addons", "method": "get"}
        )
        self.assertTrue(answer["success"], answer)
        apps = answer["result"].get("addons") or []
        if not apps:
            self.skipTest("The test instance holds no installed app.")
        slug = apps[0]["slug"]
        reply = self.call(APP, app=slug)
        self.assertFalse(reply.error, reply.data)
        self.assertEqual(reply.data["app"], slug)
        self.assertIsInstance(reply.data["options"], dict)


if __name__ == "__main__":
    unittest.main()
