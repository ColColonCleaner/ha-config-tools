"""The MQTT, Bluetooth and app tools on a test instance of Home Assistant.

Each tool sends a command of core, so each test proves the command's name, its schema
and its answer on a real instance. A test instance need not hold a broker, a Bluetooth
scanner or an installed app. Each case that needs one of them skips itself with its
reason when the instance holds none, and the cases below prove the paths that remain:

- With a loaded MQTT entry, the tests publish through the action mqtt.publish. The
  message read takes a retained message, which arrives at once with its retain flag,
  and a message that arrives during the subscription. The debug info read takes a
  sensor that a discovery message makes, with its device, and an empty discovery
  message then removes both. Each topic starts with TOPIC_ROOT and a new key.
- With no loaded MQTT entry, both MQTT tools refuse before their command. The test then
  sends mqtt/subscribe itself, as the UI does, and core refuses it too.
- The Bluetooth read subscribes for 2 seconds. Core sends its result with or without a
  scanner, and the rows are the advertisements that the instance holds.
- The app tool reads an app that does not exist, and the Supervisor's refusal comes
  back. With an installed app that offers the MQTT service and has the option
  log_type, such as the broker app of the Home Assistant app store, a test changes that
  option with a dry run and a change code, and restores the options from the change's
  record. log_type sets the broker's log categories. The app reads its options only at
  its start, and the test does not restart it, so the running broker does not change.
  A cleanup restores the old value also after a failure.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import csv
import io
import json
import time
from typing import Any, ClassVar
import unittest
import uuid

from broker_gate import need_broker
from client import Instance, ToolReply, from_environment

DEBUG = "config_tools__get_mqtt_debug_info"
MESSAGES = "config_tools__read_mqtt_messages"
ADVERTISEMENTS = "config_tools__read_bluetooth_advertisements"
APP = "config_tools__app_options"
NO_APP = "config_tools_test_no_such_app"
# The option that a test changes in an installed app that offers the MQTT service. The
# app reads it only at its start.
BROKER_OPTION = "log_type"
TOPIC_ROOT = "config_tools_test"
# MQTT discovery's default prefix, which a new MQTT entry uses.
DISCOVERY_PREFIX = "homeassistant"
# How long a test waits for a change on the instance, in seconds.
WAIT = 20


def _rows(data: dict[str, Any]) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(data["csv"])))


def _key() -> str:
    """Return a new key for one test's topics and unique IDs."""
    return f"{TOPIC_ROOT}_{uuid.uuid4().hex[:8]}"


class ListeningAndAppTest(unittest.TestCase):
    """Each test runs against the instance that the environment names."""

    instance: ClassVar[Instance]
    mqtt_loaded: ClassVar[bool]
    mqtt_entry_ids: ClassVar[set[str]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()
        entries = cls.instance.entries("mqtt")
        cls.mqtt_entry_ids = {entry["entry_id"] for entry in entries}
        cls.mqtt_loaded = any(entry.get("state") == "loaded" for entry in entries)

    def need_broker(self) -> None:
        """Skip, or fail when the environment requires a broker, if no MQTT entry is loaded."""
        need_broker(self, self.mqtt_loaded)

    # The tool's name is positional only, so a tool argument `name` reaches the tool.
    def call(self, tool: str, /, **arguments: object) -> ToolReply:
        reply = self.instance.call_tool(tool, arguments)
        self.assertIsNone(reply.protocol_error, tool)
        return reply

    def publish(self, topic: str, payload: str, retain: bool = False) -> None:
        """Publish one message through the action mqtt.publish, with QoS 1."""
        status, body = self.instance.request(
            "POST",
            "/api/services/mqtt/publish",
            {"topic": topic, "payload": payload, "qos": 1, "retain": retain},
        )
        self.assertEqual(status, 200, body)

    def supervisor(
        self, endpoint: str, method: str = "get", data: Any = None
    ) -> dict[str, Any]:
        """Send one Supervisor call through core's command supervisor/api."""
        command: dict[str, Any] = {
            "type": "supervisor/api",
            "endpoint": endpoint,
            "method": method,
        }
        if data is not None:
            command["data"] = data
        (answer,) = self.instance.websocket(command)
        self.assertTrue(answer["success"], answer)
        result: dict[str, Any] = answer["result"] or {}
        return result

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

    def test_mqtt_tools_refuse_without_a_broker(self) -> None:
        if self.mqtt_loaded:
            self.skipTest(
                "The test instance holds a loaded MQTT entry, so the refusal without "
                "a broker cannot run."
            )
        reply = self.call(MESSAGES, topic=f"{TOPIC_ROOT}/#", seconds=1)
        self.assertTrue(reply.error)
        self.assertIn("no loaded MQTT entry", reply.data["error"])
        (answer,) = self.instance.websocket(
            {"type": "mqtt/subscribe", "topic": f"{TOPIC_ROOT}/#"}
        )
        self.assertFalse(answer["success"], answer)
        debug = self.call(DEBUG, device_ids=[f"{TOPIC_ROOT}_no_device"])
        self.assertTrue(debug.error)
        self.assertIn("no loaded MQTT entry", debug.data["error"])

    def test_mqtt_debug_info_refuses_an_unknown_device(self) -> None:
        reply = self.call(DEBUG, device_ids=[f"{TOPIC_ROOT}_no_device"])
        self.assertTrue(reply.error)
        if self.mqtt_loaded:
            self.assertIn(f"{TOPIC_ROOT}_no_device", reply.data["error"])

    def test_mqtt_messages_arrive_with_their_retain_flag(self) -> None:
        self.need_broker()
        base = f"{TOPIC_ROOT}/{_key()}"
        retained = f"{base}/retained"
        live = f"{base}/live"
        # An empty retained message removes the broker's retained message.
        self.addCleanup(self.publish, retained, "", True)
        self.publish(retained, "config tools test retained", retain=True)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                self.instance.call_tool, MESSAGES, {"topic": f"{base}/#", "seconds": 8}
            )
            # The subscription starts while the call runs, and the second message
            # must arrive after that start.
            time.sleep(3)
            self.publish(live, "config tools test live")
            reply = future.result(timeout=60)
        self.assertIsNone(reply.protocol_error)
        self.assertFalse(reply.error, reply.data)
        self.assertEqual(reply.data["seconds"], 8)
        rows = {row["topic"]: row for row in _rows(reply.data)}
        self.assertEqual(set(rows), {retained, live}, reply.data)
        self.assertEqual(reply.data["count"], 2)
        self.assertEqual(
            (rows[retained]["retain"], rows[retained]["payload"]),
            ("True", "config tools test retained"),
        )
        self.assertEqual(
            (rows[live]["retain"], rows[live]["payload"]),
            ("False", "config tools test live"),
        )
        self.assertEqual(rows[retained]["qos"], "0")
        only = self.call(MESSAGES, topic=f"{base}/#", seconds=2, retained_only=True)
        self.assertFalse(only.error, only.data)
        self.assertEqual([row["topic"] for row in _rows(only.data)], [retained])
        short = self.call(MESSAGES, topic=f"{base}/#", seconds=2, payload_chars=6)
        self.assertFalse(short.error, short.data)
        self.assertEqual(_rows(short.data)[0]["payload"], "config[cut]")
        self.assertEqual(short.data["cut_payloads"], 1)

    def _mqtt_device(self, key: str) -> str | None:
        """Return the ID of the device whose MQTT identifier is the key, or None."""
        (answer,) = self.instance.websocket({"type": "config/device_registry/list"})
        self.assertTrue(answer["success"], answer)
        return next(
            (
                device["id"]
                for device in answer["result"]
                if ["mqtt", key] in device.get("identifiers", [])
            ),
            None,
        )

    def _wait_for_device(self, key: str, present: bool = True) -> str | None:
        """Wait until the device of the key exists, or none, and return its ID."""
        found: str | None = None
        end = time.monotonic() + WAIT
        while time.monotonic() < end:
            found = self._mqtt_device(key)
            if (found is not None) == present:
                return found
            time.sleep(0.5)
        self.fail(
            f"After {WAIT} s, the MQTT device {key} has the ID {found!r}, and the test "
            f"waits for {'a' if present else 'no'} device."
        )

    def _remove_device(self, config_topic: str, key: str) -> None:
        """Remove the test's discovered device, when it still exists.

        An empty discovery message removes the sensor, and MQTT then removes the device
        that holds no entity. When the device stays, core's removal of the MQTT entry
        from the device removes it, as the UI's device page does.
        """
        device_id = self._mqtt_device(key)
        if device_id is None:
            return
        self.publish(config_topic, "")
        end = time.monotonic() + WAIT
        while device_id is not None and time.monotonic() < end:
            time.sleep(0.5)
            device_id = self._mqtt_device(key)
        if device_id is None:
            return
        for entry_id in self.mqtt_entry_ids:
            self.instance.websocket(
                {
                    "type": "config/device_registry/remove_config_entry",
                    "config_entry_id": entry_id,
                    "device_id": device_id,
                }
            )

    def test_mqtt_debug_info_of_a_discovered_device(self) -> None:
        self.need_broker()
        key = _key()
        config_topic = f"{DISCOVERY_PREFIX}/sensor/{key}/config"
        state_topic = f"{TOPIC_ROOT}/{key}/state"
        config = {
            "name": "Probe Reading",
            "unique_id": key,
            "state_topic": state_topic,
            "device": {"identifiers": [key], "name": "Config Tools Test Probe"},
        }
        self.addCleanup(self._remove_device, config_topic, key)
        self.publish(config_topic, json.dumps(config))
        device_id = self._wait_for_device(key)
        assert device_id is not None
        # Core sends an entity's subscription to the broker some time after the debug
        # info shows it, and a message before that time reaches no entity. A retained
        # state reaches the sensor at its subscription, or at once after it.
        self.addCleanup(self.publish, state_topic, "", True)
        self.publish(state_topic, "21.5", retain=True)
        entity: dict[str, Any] = {}
        end = time.monotonic() + WAIT
        while time.monotonic() < end:
            reply = self.call(DEBUG, device_ids=[device_id], include_messages=True)
            self.assertFalse(reply.error, reply.data)
            entity = reply.data["entities"][0] if reply.data["entities"] else {}
            topics = {item["topic"]: item for item in entity.get("subscriptions", [])}
            if topics.get(state_topic, {}).get("message_count"):
                break
            time.sleep(0.5)
        self.assertEqual(
            reply.data["devices"],
            [
                {
                    "device_id": device_id,
                    "name": "Config Tools Test Probe",
                    "entities": 1,
                    "triggers": 0,
                }
            ],
        )
        self.assertEqual((reply.data["count"], reply.data["limited"]), (1, False))
        self.assertEqual(entity["discovery_topic"], config_topic)
        payload = entity["discovery_payload"]
        self.assertIsInstance(payload, dict)
        self.assertEqual(
            (payload["unique_id"], payload["state_topic"]), (key, state_topic)
        )
        topics = {item["topic"]: item for item in entity["subscriptions"]}
        self.assertIn(state_topic, topics, entity)
        self.assertEqual(
            [message["payload"] for message in topics[state_topic]["messages"]],
            ["21.5"],
        )
        self.assertTrue(entity["entity_id"].startswith("sensor."), entity)
        # An empty discovery message removes the sensor and then its device.
        self.publish(config_topic, "")
        self._wait_for_device(key, present=False)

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
        apps = self.supervisor("/addons").get("addons") or []
        if not apps:
            self.skipTest("The test instance holds no installed app.")
        slug = apps[0]["slug"]
        reply = self.call(APP, app=slug)
        self.assertFalse(reply.error, reply.data)
        self.assertEqual(reply.data["app"], slug)
        self.assertIsInstance(reply.data["options"], dict)

    def _broker_app(self) -> str | None:
        """Return the slug of an installed app that offers MQTT and has the option.

        The Supervisor's /discovery lists, for each service, the apps that offer it
        (docs/api/supervisor/endpoints.md of the developer documents).
        """
        installed = {
            app["slug"] for app in self.supervisor("/addons").get("addons") or []
        }
        offering = self.supervisor("/discovery").get("services", {}).get("mqtt", [])
        for slug in sorted(installed.intersection(offering)):
            schema = self.supervisor(f"/addons/{slug}/info").get("schema") or []
            if BROKER_OPTION in {item.get("name") for item in schema}:
                return slug
        return None

    def _option(self, slug: str) -> Any:
        """Return the app's option value now, as the Supervisor holds it."""
        return self.supervisor(f"/addons/{slug}/info")["options"].get(BROKER_OPTION)

    def _restore_option(self, slug: str, old: Any) -> None:
        """Set the app's option back to its old value, when it differs."""
        if self._option(slug) == old:
            return
        dry = self.call(APP, app=slug, options={BROKER_OPTION: old})
        self.assertFalse(dry.error, dry.data)
        done = self.call(
            APP,
            app=slug,
            options={BROKER_OPTION: old},
            change_code=dry.data["change_code"],
        )
        self.assertFalse(done.error, done.data)

    def test_the_broker_app_option_changes_and_comes_back(self) -> None:
        slug = self._broker_app()
        if slug is None:
            self.skipTest(
                f"The test instance holds no installed app that offers MQTT and has "
                f"the option {BROKER_OPTION}."
            )
        read = self.call(APP, app=slug)
        self.assertFalse(read.error, read.data)
        before = read.data["options"]
        old = before.get(BROKER_OPTION)
        new = ["warning"] if old == ["error"] else ["error"]
        self.addCleanup(self._restore_option, slug, old)

        refused = self.call(
            APP, app=slug, options={BROKER_OPTION: [f"{TOPIC_ROOT}_no_type"]}
        )
        self.assertTrue(refused.error)
        self.assertIn("The Supervisor refused the new options", refused.data["error"])

        dry = self.call(APP, app=slug, options={BROKER_OPTION: new})
        self.assertFalse(dry.error, dry.data)
        self.assertEqual(
            (dry.data["dry_run"], dry.data["changed_keys"], dry.data["restart"]),
            (True, [BROKER_OPTION], False),
        )
        self.assertEqual(dry.data["now"], before)
        self.assertEqual(dry.data["new"][BROKER_OPTION], new)
        self.assertEqual(self._option(slug), old)

        done = self.call(
            APP,
            app=slug,
            options={BROKER_OPTION: new},
            change_code=dry.data["change_code"],
        )
        self.assertFalse(done.error, done.data)
        self.assertEqual((done.data["done"], done.data["restarted"]), (True, False))
        self.assertEqual(done.data["after"][BROKER_OPTION], new)
        self.assertEqual(self._option(slug), new)
        self.assertTrue(done.data["record"])

        stale = self.call(
            APP,
            app=slug,
            options={BROKER_OPTION: new},
            change_code=dry.data["change_code"],
        )
        self.assertTrue(stale.error)

        back = self.call(APP, app=slug, restore_record=done.data["record"])
        self.assertFalse(back.error, back.data)
        self.assertEqual(back.data["changed_keys"], [BROKER_OPTION])
        restored = self.call(
            APP,
            app=slug,
            restore_record=done.data["record"],
            change_code=back.data["change_code"],
        )
        self.assertFalse(restored.error, restored.data)
        self.assertEqual(self._option(slug), old)
        self.assertEqual(self.call(APP, app=slug).data["options"], before)

    def test_config_entry_data_masks_the_broker_login(self) -> None:
        self.need_broker()
        reply = self.call("config_tools__get_config_entry_data", domains=["mqtt"])
        self.assertFalse(reply.error, reply.data)
        entries = reply.data["entries"]
        self.assertEqual({entry["entry_id"] for entry in entries}, self.mqtt_entry_ids)
        loaded = next(entry for entry in entries if entry["state"] == "loaded")
        self.assertIn("broker", loaded["data"])
        for key, value in loaded["data"].items():
            if key == "password" and value:
                self.assertEqual(value, "***")
        self.assertIsInstance(loaded["device_count"], int)

    def _watchdog(self, slug: str) -> Any:
        """Return the app's watchdog setting now, as the Supervisor holds it."""
        return self.supervisor(f"/addons/{slug}/info").get("watchdog")

    def _restore_watchdog(self, slug: str, old: Any) -> None:
        """Set the app's watchdog back to its old value, when it differs."""
        if self._watchdog(slug) == old:
            return
        dry = self.call(APP, app=slug, settings={"watchdog": old})
        self.assertFalse(dry.error, dry.data)
        done = self.call(
            APP,
            app=slug,
            settings={"watchdog": old},
            change_code=dry.data["change_code"],
        )
        self.assertFalse(done.error, done.data)

    def test_the_broker_app_watchdog_changes_and_comes_back(self) -> None:
        # The watchdog setting decides whether the Supervisor restarts the app after a
        # failure, so a change of it restarts nothing.
        slug = self._broker_app()
        if slug is None:
            self.skipTest("The test instance holds no installed app that offers MQTT.")
        read = self.call(APP, app=slug)
        self.assertFalse(read.error, read.data)
        old = read.data["settings"]["watchdog"]
        self.assertIsInstance(old, bool)
        self.addCleanup(self._restore_watchdog, slug, old)
        options = read.data["options"]

        dry = self.call(APP, app=slug, settings={"watchdog": not old})
        self.assertFalse(dry.error, dry.data)
        self.assertEqual(
            (dry.data["changed_settings"], dry.data["changed_keys"]),
            (["watchdog"], []),
        )
        self.assertEqual(self._watchdog(slug), old)
        done = self.call(
            APP,
            app=slug,
            settings={"watchdog": not old},
            change_code=dry.data["change_code"],
        )
        self.assertFalse(done.error, done.data)
        self.assertEqual(done.data["settings_after"]["watchdog"], not old)
        self.assertEqual(self._watchdog(slug), not old)

        back = self.call(APP, app=slug, restore_record=done.data["record"])
        self.assertFalse(back.error, back.data)
        self.assertEqual(back.data["changed_settings"], ["watchdog"])
        restored = self.call(
            APP,
            app=slug,
            restore_record=done.data["record"],
            change_code=back.data["change_code"],
        )
        self.assertFalse(restored.error, restored.data)
        self.assertEqual(self._watchdog(slug), old)
        self.assertEqual(self.call(APP, app=slug).data["options"], options)


if __name__ == "__main__":
    unittest.main()
