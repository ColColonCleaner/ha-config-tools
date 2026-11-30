"""A YAML entity with a trigger becomes three parts, on a test instance of Home Assistant.

The helper form of a template entity has no trigger. So an entity with a trigger becomes
a helper that stores its value, an automation with its trigger that writes the value,
and a template helper that shows it. The test makes the first two with the tools for a
storage helper and for an automation, and the third with the converter. It measures the
behaviour of the YAML entity first, and then the same behaviour of the three parts.
"""

from __future__ import annotations

from pathlib import Path
import time
from typing import Any, ClassVar
import unittest

from client import Instance, ToolReply, from_environment, put_package, remove_package

PLAN = "config_tools__plan_conversion"
CONVERT = "config_tools__convert_entities"
SAVE_HELPER = "config_tools__save_helper"
SAVE_AUTOMATION = "config_tools__save_automation"

PACKAGE = "config_tools_trigger"
FILE = Path(__file__).parent / "fixtures" / "config_tools_trigger.yaml"
SOURCE = "binary_sensor.config_tools_trigger_source"
HELD = "binary_sensor.config_tools_trigger_held"
HELD_TITLE = "Config Tools Trigger Held"
TIMER_ID = "config_tools_trigger_held_hold"
TIMER = f"timer.{TIMER_ID}"
AUTOMATION = "config_tools_trigger_hold"
# The auto_off time of the YAML entity, in seconds, which is the duration of the timer.
HOLD = 3
STATE = f"{{{{ is_state('{TIMER}', 'active') }}}}"
AUTOMATION_CONFIG: dict[str, Any] = {
    "alias": "Config Tools Trigger Held - hold",
    "description": "An integration test of ha-config-tools made this automation.",
    "triggers": [{"trigger": "state", "entity_id": SOURCE}],
    "conditions": [],
    "actions": [
        {
            "if": [{"condition": "state", "entity_id": SOURCE, "state": "on"}],
            "then": [{"action": "timer.start", "target": {"entity_id": TIMER}}],
            "else": [{"action": "timer.cancel", "target": {"entity_id": TIMER}}],
        }
    ],
    "mode": "queued",
}


class TriggerConversionTest(unittest.TestCase):
    """The test runs against the instance that the environment names."""

    instance: ClassVar[Instance]

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()

    def clean(self) -> None:
        """Take each thing of this test off the instance."""
        remove_package(PACKAGE)
        self.instance.reload_yaml("template")
        self.instance.delete_automation_if_present(AUTOMATION)
        for helper in self.instance.storage_helpers("timer"):
            if helper["id"] == TIMER_ID:
                self.instance.change_storage_helper("timer", "delete", TIMER_ID)
        for entry in self.instance.entries("template"):
            if entry["title"] == HELD_TITLE:
                self.instance.delete_entry(entry["entry_id"])
        for entry in self.instance.registry_entities():
            if entry["entity_id"] == HELD:
                self.instance.remove_registry_entry(HELD)
        self.instance.delete_state(SOURCE)

    def apply(self, tool: str, **arguments: Any) -> ToolReply:
        dry = self.instance.call_tool(tool, arguments)
        self.assertFalse(dry.error, dry.data)
        done = self.instance.call_tool(
            tool, {**arguments, "change_code": dry.data["change_code"]}
        )
        self.assertFalse(done.error, done.data)
        return done

    def seconds_until(self, wanted: str, limit: float) -> float:
        """Wait until the entity has the state, and return the seconds that it took."""
        start = time.monotonic()
        state: dict[str, Any] | None = None
        while time.monotonic() - start < limit:
            state = self.instance.state(HELD)
            if state is not None and state["state"] == wanted:
                return time.monotonic() - start
            time.sleep(0.1)
        self.fail(f"After {limit} s, {HELD} has the state {state}, and not {wanted!r}")

    def source(self, state: str) -> None:
        self.instance.set_state(SOURCE, state)

    def check_behaviour(self) -> None:
        """Measure what the entity does at each change of its source.

        The YAML entity and the three parts must pass the same checks.
        """
        self.source("off")
        self.seconds_until("off", 5)
        # The source turns on and stays on: the entity turns on, and off after the time.
        self.source("on")
        self.seconds_until("on", 3)
        held = self.seconds_until("off", HOLD + 4)
        self.assertGreater(held, HOLD - 1.5)
        # The source leaves on before the time ends: the entity turns off at once.
        self.source("off")
        self.source("on")
        self.seconds_until("on", 3)
        self.source("off")
        self.assertLess(self.seconds_until("off", 3), HOLD - 1)

    def test_entity_with_a_trigger_becomes_a_timer_an_automation_and_a_helper(
        self,
    ) -> None:
        self.clean()
        self.addCleanup(self.clean)

        # The YAML entity, and its behaviour.
        put_package(PACKAGE, FILE)
        self.instance.reload_yaml("template")
        self.check_behaviour()
        (yaml_entry,) = [
            entry
            for entry in self.instance.registry_entities()
            if entry["entity_id"] == HELD
        ]
        self.assertIsNone(yaml_entry["config_entry_id"])

        # The storing helper and the automation, each with its tool.
        timer = self.apply(
            SAVE_HELPER,
            kind="timer",
            config={
                "name": f"{HELD_TITLE} Hold",
                "duration": f"00:00:0{HOLD}",
                "restore": True,
            },
        )
        self.assertEqual(
            (timer.data["helper_id"], timer.data["entity_id"]), (TIMER_ID, TIMER)
        )
        automation = self.apply(
            SAVE_AUTOMATION, automation=AUTOMATION, config=AUTOMATION_CONFIG
        )
        self.assertEqual(automation.data["id"], AUTOMATION)

        # The plan refuses the entity with no state template, and takes it with one.
        refused = self.instance.call_tool(PLAN, {"entity_ids": [HELD]})
        self.assertIn("state_templates", refused.data["entities"][0]["reason"])
        plan = self.instance.call_tool(
            PLAN, {"entity_ids": [HELD], "state_templates": {HELD: STATE}}
        )
        self.assertFalse(plan.error, plan.data)
        row = plan.data["entities"][0]
        self.assertEqual(
            (row["status"], row["helpers"], row["lost"]),
            ("ready", [f"template: {HELD_TITLE}"], ["auto_off", "trigger"]),
        )

        # The YAML definition leaves its file, and the conversion makes the helper.
        remove_package(PACKAGE)
        self.instance.reload_yaml("template")
        self.seconds_until("unavailable", 15)
        done = self.instance.call_tool(
            CONVERT, {"entity_ids": [HELD], "batch": plan.data["batch"], "timeout": 30}
        )
        self.assertFalse(done.error, done.data)
        (result,) = done.data["converted"]
        self.assertEqual(result["helpers"], [HELD])
        self.assertEqual(set(result["steps"].values()), {"ok"})
        (entry,) = [
            entry
            for entry in self.instance.registry_entities()
            if entry["entity_id"] == HELD
        ]
        self.assertEqual(entry["platform"], "template")
        self.assertIsNotNone(entry["config_entry_id"])

        # The three parts do what the YAML entity did.
        self.check_behaviour()


if __name__ == "__main__":
    unittest.main()
