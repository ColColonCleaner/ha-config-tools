"""The delay report on a test instance, from a real automation run and a manual action.

The test makes an input_boolean helper, a state that no integration holds as the
trigger, and an automation that turns the helper on when the trigger's state becomes
`go`. It writes the trigger's state, and later turns the helper off through the REST
API as a user does. The recorder then holds one automation run and one manual action,
and the tool joins each with its call and with the helper's state change. The test
removes what it made.
"""

from __future__ import annotations

import csv
import io
import time
from typing import Any, ClassVar
import unittest

from client import Instance, from_environment

REPORT = "config_tools__get_delay_report"
TRIGGER = "sensor.config_tools_delay_trigger"
HELPER_NAME = "Config Tools Delay Test"
TARGET = "input_boolean.config_tools_delay_test"
KEY = "config_tools_test_delay"
EDITOR = "/api/config/automation/config/"
CONFIG: dict[str, Any] = {
    "mode": "single",
    "alias": "Config Tools delay test",
    "description": "An integration test of ha-config-tools made this automation.",
    "triggers": [{"trigger": "state", "entity_id": TRIGGER, "to": "go"}],
    "conditions": [],
    "actions": [{"action": "input_boolean.turn_on", "target": {"entity_id": TARGET}}],
}
# How long a test waits for the recorder to write its rows, in seconds.
WAIT = 30


def _rows(data: dict[str, Any], key: str = "csv") -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(data[key])))


class DelayReportTest(unittest.TestCase):
    instance: ClassVar[Instance]

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()

    def setUp(self) -> None:
        self.addCleanup(self.instance.delete_state, TRIGGER)
        self.addCleanup(self.instance.delete_automation_if_present, KEY)
        (reply,) = self.instance.websocket(
            {"type": "input_boolean/create", "name": HELPER_NAME}
        )
        self.assertTrue(reply["success"], reply)
        self.addCleanup(
            self.instance.change_storage_helper,
            "input_boolean",
            "delete",
            reply["result"]["id"],
        )
        status, body = self.instance.request("POST", EDITOR + KEY, CONFIG)
        self.assertEqual((status, body), (200, {"result": "ok"}))
        automation = self.instance.automation_entity(KEY)
        assert automation is not None
        self.automation = automation
        self.instance.set_state(TRIGGER, "idle")

    def report(self, **arguments: object) -> dict[str, Any]:
        reply = self.instance.call_tool(REPORT, arguments)
        self.assertIsNone(reply.protocol_error)
        self.assertFalse(reply.error, reply.data)
        data: dict[str, Any] = reply.data
        return data

    def wait_for_value(self, value: str) -> None:
        """Wait until the helper has a state, for at most WAIT seconds."""
        end = time.monotonic() + WAIT
        while True:
            state = self.instance.state(TARGET)
            if state is not None and state["state"] == value:
                return
            self.assertLess(time.monotonic(), end, f"{TARGET} did not become {value}")
            time.sleep(0.5)

    def wait_for_rows(self, count: int, **arguments: object) -> dict[str, Any]:
        """Call the tool until its CSV holds `count` rows, for at most WAIT seconds."""
        end = time.monotonic() + WAIT
        while True:
            data = self.report(**arguments)
            if len(_rows(data)) >= count or time.monotonic() > end:
                return data
            time.sleep(1)

    def test_a_run_and_a_manual_action_each_have_a_row(self) -> None:
        start = self.instance.now()
        self.instance.set_state(TRIGGER, "go")
        self.wait_for_value("on")
        status, body = self.instance.request(
            "POST", "/api/services/input_boolean/turn_off", {"entity_id": TARGET}
        )
        self.assertEqual(status, 200, body)
        self.wait_for_value("off")
        data = self.wait_for_rows(2, start=start, target_ids=[TARGET])
        rows = {row["automation"]: row for row in _rows(data)}
        self.assertEqual(sorted(rows), [self.automation, "manual"])
        run = rows[self.automation]
        self.assertEqual(
            (run["source"], run["target"], run["runs"]), (TRIGGER, TARGET, "1")
        )
        self.assertEqual(run["unchanged"], "0")
        manual = rows["manual"]
        self.assertTrue(manual["source"].startswith("user "), manual)
        self.assertEqual((manual["target"], manual["runs"]), (TARGET, "1"))
        for row in (run, manual):
            p90, ha, device = (
                int(row["p90_ms"]),
                int(row["ha_p90_ms"]),
                int(row["device_p90_ms"]),
            )
            # One sample: the parts add up to the total, and the total is a short time.
            self.assertEqual(int(row["p50_ms"]), p90)
            self.assertLessEqual(abs(ha + device - p90), 1, row)
            self.assertLess(p90, 10_000, row)
        slowest = _rows(data, "slowest_csv")
        self.assertEqual(len(slowest), 2)
        self.assertEqual(data["manual_runs"], 1)
        self.assertEqual(data["unchanged_targets"], 0)

    def test_named_automations_leave_out_the_manual_actions(self) -> None:
        start = self.instance.now()
        self.instance.set_state(TRIGGER, "go")
        self.wait_for_value("on")
        data = self.wait_for_rows(
            1, start=start, automation_ids=[self.automation], target_ids=[TARGET]
        )
        self.assertEqual([row["automation"] for row in _rows(data)], [self.automation])
        self.assertEqual(data["manual_runs"], 0)

    def test_a_span_over_the_limit_refuses(self) -> None:
        reply = self.instance.call_tool(
            REPORT, {"start": "2020-01-01T00:00:00Z", "end": "2020-02-01T00:00:00Z"}
        )
        self.assertTrue(reply.error)
        self.assertIn("allow_long_span", str(reply.data["error"]))


if __name__ == "__main__":
    unittest.main()
