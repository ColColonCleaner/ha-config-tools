"""The tool that sets entities' exposure, on a test instance of Home Assistant.

Each test makes a template sensor helper, and reads and writes the exposure over
Home Assistant's WebSocket API, as the voice assistants page does. A test
deletes the helper that it made.
"""

from __future__ import annotations

from typing import Any, ClassVar
import unittest

from client import Instance, ToolReply, from_environment

TOOL = "config_tools__set_exposure"
TITLE = "Config Tools Test Exposure"
ENTITY = "sensor.config_tools_test_exposure"
# A state that no integration holds, so the entity has no registry entry.
NO_ENTRY = "sensor.config_tools_test_no_registry_entry"
ASSIST = "conversation"
RECORDS = "/config_tools/records/"


class ExposureTest(unittest.TestCase):
    """Each test runs against the instance that the environment names."""

    instance: ClassVar[Instance]

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()

    def remove_test_helpers(self) -> None:
        for entry in self.instance.entries("template"):
            if entry["title"] == TITLE:
                self.instance.delete_entry(entry["entry_id"])

    def setUp(self) -> None:
        self.remove_test_helpers()
        self.addCleanup(self.remove_test_helpers)
        self.instance.make_template_sensor(TITLE, "{{ 3 }}")
        self.instance.wait_for_state(ENTITY)

    def call(self, expose: bool, **more: Any) -> ToolReply:
        arguments = {"assistant": ASSIST, "entity_ids": [ENTITY], "expose": expose}
        return self.instance.call_tool(TOOL, {**arguments, **more})

    def exposed(self) -> bool:
        """Return whether Home Assistant holds the test entity as exposed to Assist."""
        return bool(self.instance.exposed_entities().get(ENTITY, {}).get(ASSIST))

    def test_tool_is_in_the_set_with_its_three_necessary_arguments(self) -> None:
        tool = self.instance.tools()[TOOL]
        self.assertIs(tool["annotations"]["readOnlyHint"], False)
        self.assertEqual(
            sorted(tool["inputSchema"]["required"]),
            ["assistant", "entity_ids", "expose"],
        )
        self.assertNotIn(TOOL, self.instance.tools("/api/mcp/assist"))

    def test_dry_run_reads_the_exposure_and_changes_nothing(self) -> None:
        self.assertFalse(self.exposed())
        reply = self.call(True)
        self.assertFalse(reply.error, reply.data)
        self.assertEqual(
            reply.data["entities"],
            [{"entity_id": ENTITY, "exposed_now": False, "changes": True}],
        )
        self.assertFalse(self.exposed())
        self.instance.expose(ASSIST, ENTITY, True)
        reply = self.call(True)
        self.assertEqual(
            reply.data["entities"],
            [{"entity_id": ENTITY, "exposed_now": True, "changes": False}],
        )

    def test_change_exposes_the_entity_and_a_second_change_hides_it(self) -> None:
        for expose in (True, False):
            with self.subTest(expose=expose):
                code = self.call(expose).data["change_code"]
                reply = self.call(expose, change_code=code)
                self.assertFalse(reply.error, reply.data)
                self.assertIs(reply.data["done"], True)
                self.assertEqual(
                    reply.data["entities"], [{"entity_id": ENTITY, "exposed": expose}]
                )
                self.assertIn(RECORDS, reply.data["record"].replace("\\", "/"))
                self.assertIs(self.exposed(), expose)

    def test_entity_with_no_registry_entry_takes_and_loses_its_exposure(self) -> None:
        # Finding C10: core keeps the exposure of an entity with no registry entry in
        # its own store (exposed_entities.py), and only the stand-in covered that path.
        self.instance.set_state(NO_ENTRY, "1")
        self.addCleanup(self.instance.delete_state, NO_ENTRY)
        for expose in (True, False):
            with self.subTest(expose=expose):
                arguments = {
                    "assistant": ASSIST,
                    "entity_ids": [NO_ENTRY],
                    "expose": expose,
                }
                dry = self.instance.call_tool(TOOL, arguments)
                self.assertFalse(dry.error, dry.data)
                reply = self.instance.call_tool(
                    TOOL, {**arguments, "change_code": dry.data["change_code"]}
                )
                self.assertFalse(reply.error, reply.data)
                held = self.instance.exposed_entities().get(NO_ENTRY, {}).get(ASSIST)
                self.assertIs(bool(held), expose)

    def test_exposure_that_changed_after_the_dry_run_stops_the_change(self) -> None:
        code = self.call(False).data["change_code"]
        self.instance.expose(ASSIST, ENTITY, True)
        reply = self.call(False, change_code=code)
        self.assertTrue(reply.error)
        self.assertIn("not the code of this change", reply.data["error"])
        self.assertTrue(self.exposed())

    def test_entity_that_does_not_exist_is_refused(self) -> None:
        missing = "sensor.config_tools_test_no_such_entity"
        reply = self.instance.call_tool(
            TOOL, {"assistant": ASSIST, "entity_ids": [missing], "expose": True}
        )
        self.assertTrue(reply.error)
        self.assertIn(f"holds no entity {missing}", reply.data["error"])
        self.assertNotIn(missing, self.instance.exposed_entities())

    def test_unknown_assistant_is_refused(self) -> None:
        reply = self.instance.call_tool(
            TOOL, {"assistant": "assist", "entity_ids": [ENTITY], "expose": True}
        )
        self.assertTrue(reply.error)
        self.assertIn("no assistant", reply.data["error"])

    def test_value_that_is_no_boolean_is_refused_and_changes_nothing(self) -> None:
        # Each call is a dry run. Home Assistant stores an exposure value as it gets
        # it, so the text "false" would read as true.
        values: list[Any] = ["false", "true", 0, 1]
        for value in values:
            with self.subTest(value=value):
                reply = self.instance.call_tool(
                    TOOL,
                    {"assistant": ASSIST, "entity_ids": [ENTITY], "expose": value},
                )
                self.assertTrue(reply.error, reply.data)
                self.assertIsNone(reply.protocol_error)
                self.assertIn("expose", reply.data["error"])
                self.assertFalse(self.exposed())


if __name__ == "__main__":
    unittest.main()
