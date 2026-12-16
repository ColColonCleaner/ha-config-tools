"""The two MQTT tools, against stand-ins for core's MQTT commands.

The stand-ins answer mqtt/device/debug_info with the result form of
components/mqtt/debug_info.py, info_for_device, of core 2026.12.2, and mqtt/subscribe as
components/mqtt/__init__.py does: an administrator only, a result, then one event for
each message, with its topic, payload, QoS and retain flag.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
from pathlib import Path
import sys
import tempfile
import types
from types import SimpleNamespace
from typing import Any
import unittest

from support import WEBSOCKET_KEY, Context, Hass, Invalid, ToolInput, load

const = load("const")
mqtt_tools = load("mqtt_tools")

SECRET = "example-pass-9"
DEBUG_INFO = {
    "entities": [
        {
            "entity_id": "switch.example_plug",
            "subscriptions": [
                {
                    "topic": "example/plug/state",
                    "messages": [
                        {
                            "payload": json.dumps({"state": "ON", "password": SECRET}),
                            "qos": 0,
                            "retain": True,
                            "time": "2026-12-11T22:00:00+00:00",
                            "topic": "example/plug/state",
                        }
                    ],
                }
            ],
            "discovery_data": {
                "topic": "homeassistant/switch/example_plug/config",
                "payload": {
                    "name": "Plug",
                    "command_topic": "example/plug/set",
                    "code": "1234",
                    "device": {"name": "Example Plug"},
                },
            },
            "transmitted": [{"topic": "example/plug/set", "messages": []}],
        },
        {
            "entity_id": "sensor.example_plug_power",
            "subscriptions": [],
            "discovery_data": {"topic": "", "payload": ""},
            "transmitted": [],
        },
    ],
    "triggers": [
        {
            "discovery_data": {
                "topic": "homeassistant/device_automation/example/config",
                "payload": {"type": "button_short_press"},
            },
            "trigger_key": ["device_automation", "example"],
        }
    ],
}
MESSAGES = [
    {"topic": "example/a/status", "payload": "true", "qos": 1, "retain": True},
    {
        "topic": "example/b/info",
        "payload": json.dumps({"count": 5, "password": SECRET}),
        "qos": 0,
        "retain": False,
    },
    {"topic": "example/c/status", "payload": "x" * 50, "qos": 0, "retain": True},
]


def _install(name: str, **values: Any) -> types.ModuleType:
    parent, _, child = name.rpartition(".")
    module = sys.modules.setdefault(name, types.ModuleType(name))
    if parent:
        setattr(_install(parent), child, module)
    for key, value in values.items():
        setattr(module, key, value)
    return module


def _mask(line: str) -> str:
    """Stand-in for core's log mask: it hides the test's one secret value."""
    return line.replace(SECRET, "***")


def _rows(result: Any) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(result.data["csv"])))


class ToolCase(unittest.TestCase):
    """A Home Assistant stand-in with MQTT and two devices."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.hass = Hass(Path(temporary.name))
        self.hass.config.components = {"mqtt"}
        # The loaded MQTT entries, as core's async_loaded_entries gives them.
        self.loaded: list[Any] = [object()]
        self.hass.config_entries.async_loaded_entries = lambda domain: (
            list(self.loaded) if domain == "mqtt" else []
        )
        devices = {
            "dev-a": SimpleNamespace(
                id="dev-a", name="Example Plug", name_by_user=None
            ),
            "dev-b": SimpleNamespace(
                id="dev-b", name="Example Bulb", name_by_user="Lamp"
            ),
        }
        self.hass.device_registry = SimpleNamespace(devices=[], async_get=devices.get)
        self.llm_context = SimpleNamespace(context=Context(user_id="user-1"))
        self.sent: list[dict[str, Any]] = []
        self.ended: list[int] = []
        self.messages = list(MESSAGES)
        commands = self.hass.data.setdefault(WEBSOCKET_KEY, {})
        commands["mqtt/device/debug_info"] = (self._debug_info, self._check)
        commands["mqtt/subscribe"] = (self._subscribe, self._check)
        _install("homeassistant.components.system_log.llm", _mask_secrets=_mask)

    def _check(self, message: dict[str, Any]) -> dict[str, Any]:
        allowed = {"id", "type"} | {
            "mqtt/device/debug_info": {"device_id"},
            "mqtt/subscribe": {"topic", "qos"},
        }[message["type"]]
        extra = sorted(set(message) - allowed)
        if extra:
            raise Invalid(f"extra keys not allowed @ data['{extra[0]}']")
        self.sent.append(dict(message))
        return message

    def _debug_info(self, hass: Any, connection: Any, message: dict[str, Any]) -> None:
        if message["device_id"] == "dev-a":
            connection.send_result(message["id"], DEBUG_INFO)
        else:
            connection.send_result(message["id"], {"entities": [], "triggers": []})

    def _subscribe(self, hass: Any, connection: Any, message: dict[str, Any]) -> None:
        if not connection.user.is_admin:
            connection.send_error(message["id"], "unauthorized", "Unauthorized")
            return
        connection.subscriptions[message["id"]] = lambda: self.ended.append(
            message["id"]
        )
        connection.send_message(
            {"id": message["id"], "type": "result", "success": True}
        )
        loop = asyncio.get_running_loop()
        for index, event in enumerate(self.messages):
            loop.call_later(
                0.01 * (index + 1),
                connection.send_message,
                {"id": message["id"], "type": "event", "event": event},
            )

    def call(self, tool: Any, **arguments: Any) -> Any:
        tool_input = ToolInput(tool.name, arguments)
        return asyncio.run(tool().async_call(self.hass, tool_input, self.llm_context))


class FrameTest(unittest.TestCase):
    def test_tools_read_only_and_name_the_integration(self) -> None:
        tools = mqtt_tools.mqtt_tools()
        self.assertEqual(
            [tool.name for tool in tools],
            ["config_tools__get_mqtt_debug_info", "config_tools__read_mqtt_messages"],
        )
        for tool in tools:
            self.assertEqual(tool.integration, const.DOMAIN)
            self.assertIs(tool.annotations.read_only, True)
            self.assertIs(tool.annotations.destructive, False)
        self.assertIn("30", mqtt_tools.ReadMqttMessagesTool.description)


class DebugInfoTest(ToolCase):
    TOOL = mqtt_tools.GetMqttDebugInfoTool

    def test_each_entity_with_its_discovery_data_and_topics(self) -> None:
        result = self.call(self.TOOL, device_ids=["dev-a", "dev-b"])
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            self.sent,
            [
                {"id": 1, "type": "mqtt/device/debug_info", "device_id": "dev-a"},
                {"id": 1, "type": "mqtt/device/debug_info", "device_id": "dev-b"},
            ],
        )
        self.assertEqual(
            result.data["devices"],
            [
                {
                    "device_id": "dev-a",
                    "name": "Example Plug",
                    "entities": 2,
                    "triggers": 1,
                },
                {"device_id": "dev-b", "name": "Lamp", "entities": 0, "triggers": 0},
            ],
        )
        first = result.data["entities"][0]
        self.assertEqual(first["device_id"], "dev-a")
        self.assertEqual(first["entity_id"], "switch.example_plug")
        self.assertEqual(
            first["discovery_topic"], "homeassistant/switch/example_plug/config"
        )
        payload = first["discovery_payload"]
        self.assertEqual(payload["command_topic"], "example/plug/set")
        self.assertEqual(payload["code"], "***")
        self.assertEqual(
            first["subscriptions"],
            [{"topic": "example/plug/state", "message_count": 1}],
        )
        self.assertEqual(
            first["transmitted"], [{"topic": "example/plug/set", "message_count": 0}]
        )
        self.assertEqual(
            result.data["triggers"],
            [
                {
                    "device_id": "dev-a",
                    "trigger_key": ["device_automation", "example"],
                    "discovery_topic": "homeassistant/device_automation/example/config",
                    "discovery_payload": {"type": "button_short_press"},
                }
            ],
        )
        self.assertEqual((result.data["count"], result.data["limited"]), (2, False))
        self.assertNotIn(SECRET, json.dumps(result.data))

    def test_messages_on_request_with_the_mask(self) -> None:
        result = self.call(self.TOOL, device_ids=["dev-a"], include_messages=True)
        (message,) = result.data["entities"][0]["subscriptions"][0]["messages"]
        self.assertEqual(message["topic"], "example/plug/state")
        self.assertIs(message["retain"], True)
        self.assertEqual(json.loads(message["payload"])["password"], "***")
        self.assertNotIn(SECRET, json.dumps(result.data))

    def test_the_limit_cuts_the_entities(self) -> None:
        result = self.call(self.TOOL, device_ids=["dev-a"], limit=1)
        self.assertEqual(len(result.data["entities"]), 1)
        self.assertEqual((result.data["count"], result.data["limited"]), (2, True))

    def test_refusals(self) -> None:
        result = self.call(self.TOOL, device_ids=["dev-a", "no-such-device"])
        self.assertTrue(result.error)
        self.assertIn("no-such-device", result.data["error"])
        self.hass.config.components = set()
        self.assertTrue(self.call(self.TOOL, device_ids=["dev-a"]).error)
        self.assertEqual(self.sent, [])

    def test_no_loaded_mqtt_entry_is_refused(self) -> None:
        self.loaded.clear()
        result = self.call(self.TOOL, device_ids=["dev-a"])
        self.assertTrue(result.error)
        self.assertIn("no loaded MQTT entry", result.data["error"])
        self.assertEqual(self.sent, [])


class MessagesTest(ToolCase):
    TOOL = mqtt_tools.ReadMqttMessagesTool

    def test_each_message_in_the_time_and_the_end_of_the_subscription(self) -> None:
        result = self.call(self.TOOL, topic="example/#", seconds=1)
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            self.sent, [{"id": 1, "type": "mqtt/subscribe", "topic": "example/#"}]
        )
        rows = _rows(result)
        self.assertEqual(list(rows[0]), ["time", "topic", "qos", "retain", "payload"])
        self.assertEqual(
            [(row["topic"], row["qos"], row["retain"]) for row in rows],
            [
                ("example/a/status", "1", "True"),
                ("example/b/info", "0", "False"),
                ("example/c/status", "0", "True"),
            ],
        )
        self.assertEqual(rows[0]["payload"], "true")
        self.assertEqual(json.loads(rows[1]["payload"])["password"], "***")
        self.assertNotIn(SECRET, result.data["csv"])
        self.assertTrue(rows[0]["time"].endswith("+00:00"))
        self.assertEqual(
            (result.data["count"], result.data["limited"], result.data["seconds"]),
            (3, False, 1),
        )
        self.assertEqual(self.ended, [1])
        self.assertTrue(self.hass.connections[-1].closed)

    def test_the_limit_ends_the_subscription_early(self) -> None:
        result = self.call(self.TOOL, topic="example/#", seconds=30, limit=2)
        self.assertEqual(len(_rows(result)), 2)
        self.assertEqual((result.data["count"], result.data["limited"]), (2, True))
        self.assertEqual(self.ended, [1])

    def test_retained_only_and_qos(self) -> None:
        result = self.call(
            self.TOOL, topic="example/+/status", qos=1, seconds=1, retained_only=True
        )
        self.assertEqual(self.sent[0]["qos"], 1)
        self.assertEqual(
            [row["topic"] for row in _rows(result)],
            ["example/a/status", "example/c/status"],
        )

    def test_a_long_payload_is_cut_and_counted(self) -> None:
        result = self.call(
            self.TOOL, topic="example/#", seconds=30, limit=3, payload_chars=10
        )
        rows = _rows(result)
        self.assertEqual(rows[2]["payload"], "x" * 10 + mqtt_tools.CUT)
        self.assertEqual(result.data["cut_payloads"], 2)

    def test_refusals(self) -> None:
        self.llm_context = SimpleNamespace(context=Context(user_id="user-2"))
        result = self.call(self.TOOL, topic="example/#", seconds=1)
        self.assertTrue(result.error)
        self.assertIn("mqtt/subscribe", result.data["error"])
        self.llm_context = SimpleNamespace(context=Context(user_id="user-1"))
        for arguments in ({"seconds": 31}, {"seconds": 0}, {"qos": 3}):
            with self.subTest(arguments=arguments):
                self.assertTrue(self.call(self.TOOL, topic="x", **arguments).error)
        self.hass.config.components = set()
        self.assertTrue(self.call(self.TOOL, topic="example/#").error)

    def test_no_loaded_mqtt_entry_is_refused(self) -> None:
        self.loaded.clear()
        result = self.call(self.TOOL, topic="example/#", seconds=1)
        self.assertTrue(result.error)
        self.assertIn("no loaded MQTT entry", result.data["error"])
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
