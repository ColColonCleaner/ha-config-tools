"""The search for configuration parts and the trace step read, on a test instance.

The test class makes one automation through the UI automation editor's endpoint, as the
UI does, finds its parts by action, entity, key and item, and runs it through its event
trigger. It then reads the run's steps through the trace step tool and compares them
with Home Assistant's own tool trace__get_trace. One test reads the inputs of an
automation blueprint that the instance holds. The class deletes its automation.
"""

from __future__ import annotations

import time
from typing import Any, ClassVar
import unittest

from client import Instance, from_environment

FIND = "config_tools__find_config_parts"
STEPS = "config_tools__get_trace_steps"
KEY = "config_tools_test_parts"
EDITOR = "/api/config/automation/config/"
EVENT = "config_tools_test_parts"
VARIABLE = "config_tools_level"
CONFIG: dict[str, Any] = {
    "alias": "Config Tools test parts",
    "description": "An integration test of ha-config-tools made this automation.",
    "mode": "queued",
    "triggers": [{"trigger": "event", "event_type": EVENT}],
    "conditions": [],
    "actions": [
        {"variables": {VARIABLE: 7}},
        {
            "action": "logbook.log",
            "data": {
                "name": "Config Tools test parts",
                "message": "level {{ config_tools_level }}",
                "entity_id": "sun.sun",
            },
        },
    ],
}
# How long the test waits for the automation's run to end, in seconds.
WAIT = 30


class ConfigPartsTest(unittest.TestCase):
    """Each test runs against the instance that the environment names."""

    instance: ClassVar[Instance]
    entity_id: ClassVar[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()
        cls.instance.delete_automation_if_present(KEY)
        status, body = cls.instance.request("POST", EDITOR + KEY, CONFIG)
        if status != 200:
            raise RuntimeError(f"The automation editor gave {status}: {body}")
        found = cls.instance.automation_entity(KEY)
        assert found is not None
        cls.entity_id = found

    @classmethod
    def tearDownClass(cls) -> None:
        cls.instance.delete_automation_if_present(KEY)

    # The tool's name is positional only, so a tool argument `name` reaches the tool.
    def call(self, tool: str, /, **arguments: object) -> dict[str, Any]:
        reply = self.instance.call_tool(tool, arguments)
        self.assertIsNone(reply.protocol_error, tool)
        self.assertFalse(reply.error, reply.data)
        data: dict[str, Any] = reply.data
        return data

    def test_both_tools_are_in_the_set_and_say_that_they_read(self) -> None:
        tools = self.instance.tools()
        for name in (FIND, STEPS):
            with self.subTest(tool=name):
                notes = tools[name]["annotations"]
                self.assertEqual(
                    (notes["readOnlyHint"], notes["destructiveHint"]), (True, False)
                )
        self.assertEqual(tools[STEPS]["inputSchema"]["required"], ["trace_id"])
        self.assertNotIn("required", tools[FIND]["inputSchema"])

    def test_action_entity_and_key_find_the_parts_of_the_automation(self) -> None:
        found = self.call(
            FIND, items=[KEY], actions=["logbook.log"], include_config=True
        )
        (row,) = found["matches"]
        self.assertEqual(
            {key: row[key] for key in ("kind", "id", "entity_id", "name")},
            {
                "kind": "automation",
                "id": KEY,
                "entity_id": self.entity_id,
                "name": "Config Tools test parts",
            },
        )
        self.assertEqual(
            (row["pointer"], row["part"], row["type"]),
            ("/actions/1", "action", "logbook.log"),
        )
        self.assertIn("action: logbook.log", row["yaml"])
        by_entity = self.call(FIND, items=[self.entity_id], entities=["sun.sun"])
        self.assertEqual(
            [match["pointer"] for match in by_entity["matches"]], ["/actions/1"]
        )
        by_key = self.call(FIND, items=[KEY], key="mode", value="queued")
        self.assertEqual(
            [(match["pointer"], match["part"]) for match in by_key["matches"]],
            [("", "item")],
        )
        each = self.call(FIND, items=[KEY])
        self.assertEqual(
            [match["part"] for match in each["matches"]],
            ["item", "trigger", "action", "action"],
        )
        self.assertEqual((each["count"], each["limited"]), (4, False))

    def test_inputs_of_an_automation_blueprint(self) -> None:
        listed = self.instance.blueprints("automation")
        loaded = sorted(path for path, value in listed.items() if "error" not in value)
        self.assertTrue(loaded, "The test instance holds no automation blueprint.")
        path = loaded[0]
        inputs = listed[path]["metadata"].get("input") or {}
        found = self.call(FIND, items=[f"automation/{path}"], parts=["input"])
        pointers = {match["pointer"] for match in found["matches"]}
        for name in inputs:
            with self.subTest(input=name):
                escaped = name.replace("~", "~0").replace("/", "~1")
                self.assertIn(f"/blueprint/input/{escaped}", pointers)
        self.assertTrue(all(match["path"] == path for match in found["matches"]), found)

    def test_trace_steps_by_path_and_by_variable(self) -> None:
        status, body = self.instance.request("POST", f"/api/events/{EVENT}", {})
        self.assertEqual(status, 200, body)
        end = time.monotonic() + WAIT
        while True:
            traces = self.call("trace__list_traces", entity_id=self.entity_id)
            done = [t for t in traces["traces"] if t.get("state") == "stopped"]
            if done or time.monotonic() > end:
                break
            time.sleep(1)
        self.assertTrue(done, traces)
        trace_id = done[0]["trace_id"]
        whole = self.call("trace__get_trace", trace_id=trace_id)
        every = self.call(STEPS, trace_id=trace_id)
        self.assertEqual(every["steps"], whole["steps"])
        self.assertEqual(every["total_steps"], len(whole["steps"]))
        self.assertEqual(every["entity_id"], self.entity_id)
        at_path = self.call(STEPS, trace_id=trace_id, paths=["action/1"])
        self.assertTrue(at_path["steps"], at_path)
        self.assertTrue(
            all(
                step["path"] == "action/1" or step["path"].startswith("action/1/")
                for step in at_path["steps"]
            )
        )
        by_variable = self.call(STEPS, trace_id=trace_id, variables=[VARIABLE])
        self.assertEqual(
            [step["changed_variables"] for step in by_variable["steps"]],
            [{VARIABLE: 7}],
        )
        self.assertEqual(by_variable["steps"][0]["path"], "action/0")


if __name__ == "__main__":
    unittest.main()
