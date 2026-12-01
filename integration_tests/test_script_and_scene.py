"""The three tools for a script and the three tools for a scene.

Each test runs against a test instance of Home Assistant, over MCP. It compares what a
tool did with what the UI editor's endpoint returns, and it deletes each item
that it made.
"""

from __future__ import annotations

from typing import Any, ClassVar
import unittest

from client import Instance, from_environment

SCRIPT_KEY = "config_tools_test_script"
SCRIPT: dict[str, Any] = {
    "mode": "single",
    "sequence": [{"delay": {"seconds": 1}}],
    "alias": "Config Tools test script",
    "description": "An integration test of ha-config-tools made this script.",
}
SCENE_KEY = "config_tools_test_scene"
SCENE: dict[str, Any] = {
    "icon": "mdi:test-tube",
    "entities": {"sun.sun": {"state": "above_horizon"}},
    "name": "Config Tools test scene",
}


class KindTest(unittest.TestCase):
    """What the tests of both kinds share."""

    instance: ClassVar[Instance]
    kind: ClassVar[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()

    def make_by_the_editor(self, key: str, config: dict[str, Any]) -> str | None:
        """Make one test item through the editor's endpoint, and return its entity."""
        self.made.append(key)
        status, body = self.instance.request(
            "POST", self.instance.editor(self.kind, key), config
        )
        self.assertEqual((status, body), (200, {"result": "ok"}))
        return self.instance.entity_of(self.kind, key)

    def setUp(self) -> None:
        self.made: list[str] = []
        self.addCleanup(self._delete_test_items)

    def _delete_test_items(self) -> None:
        for key in self.made:
            self.instance.delete_if_present(self.kind, key)

    def in_editor(self, key: str) -> tuple[int, Any]:
        return self.instance.request("GET", self.instance.editor(self.kind, key))

    def tool(self, verb: str, **arguments: Any):
        return self.instance.call_tool(f"config_tools__{verb}_{self.kind}", arguments)

    def check_tools_of_the_kind(self, required_for_save: list[str]) -> None:
        tools = self.instance.tools()
        assist = self.instance.tools("/api/mcp/assist")
        # Home Assistant reads the item with its own tool, so the integration has none.
        self.assertIn(f"{self.kind}__get_config", tools)
        self.assertNotIn(f"config_tools__get_{self.kind}", tools)
        for verb, required in (
            ("save", required_for_save),
            ("delete", [self.kind]),
        ):
            name = f"config_tools__{verb}_{self.kind}"
            with self.subTest(name=name):
                notes = tools[name]["annotations"]
                self.assertIs(notes["readOnlyHint"], False)
                self.assertIs(notes["destructiveHint"], True)
                self.assertIs(notes["openWorldHint"], False)
                self.assertEqual(
                    sorted(tools[name]["inputSchema"]["required"]), sorted(required)
                )
                self.assertNotIn(name, assist)

    def check_home_assistant_reads(
        self, entity_id: str, field: tuple[str, str]
    ) -> None:
        reply = self.instance.call_tool(
            f"{self.kind}__get_config", {"entity_id": entity_id}
        )
        self.assertFalse(reply.error, reply.data)
        self.assertEqual(reply.data["entity_id"], entity_id)
        self.assertEqual(reply.data["config"][field[0]], field[1])


class ScriptTest(KindTest):
    """The tools for a script."""

    kind = "script"

    def setUp(self) -> None:
        super().setUp()
        self.entity_id = self.make_by_the_editor(SCRIPT_KEY, SCRIPT)

    def test_two_tools_are_in_the_set_and_a_save_needs_the_script(self) -> None:
        self.check_tools_of_the_kind(["config", "script"])

    def test_home_assistant_reads_the_script_with_its_own_tool(self) -> None:
        self.check_home_assistant_reads(
            self.entity_id, ("alias", "Config Tools test script")
        )

    def test_save_replaces_the_script_whole(self) -> None:
        changed = {
            "alias": "Config Tools test script",
            "sequence": [{"delay": {"seconds": 2}}],
        }
        dry = self.tool("save", script=SCRIPT_KEY, config=changed)
        self.assertIs(dry.data["dry_run"], True)
        self.assertIs(dry.data["exists"], True)
        self.assertIn("An integration test", dry.data["now"])
        self.assertEqual(self.in_editor(SCRIPT_KEY)[1], SCRIPT)
        done = self.tool(
            "save",
            script=SCRIPT_KEY,
            config=changed,
            change_code=dry.data["change_code"],
        )
        self.assertFalse(done.error, done.data)
        self.assertEqual(self.in_editor(SCRIPT_KEY)[1], changed)
        self.assertEqual(done.data["config"], changed)
        self.assertEqual(done.data["entity_id"], f"script.{SCRIPT_KEY}")
        self.assertIsNotNone(done.data["state"])

    def test_new_script_is_what_the_editor_endpoint_writes(self) -> None:
        other = SCRIPT_KEY + "_by_the_tool"
        self.made.append(other)
        dry = self.tool("save", script=other, config=SCRIPT)
        self.assertIs(dry.data["exists"], False)
        self.assertEqual(self.in_editor(other)[0], 404)
        done = self.tool(
            "save", script=other, config=SCRIPT, change_code=dry.data["change_code"]
        )
        self.assertFalse(done.error, done.data)
        by_editor = self.in_editor(SCRIPT_KEY)[1]
        by_tool = self.in_editor(other)[1]
        self.assertEqual(by_tool, by_editor)
        self.assertEqual(list(by_tool), list(by_editor))
        self.assertEqual(self.instance.entity_of("script", other), f"script.{other}")

    def test_change_code_of_one_new_script_does_not_save_another(self) -> None:
        first, second = SCRIPT_KEY + "_first", SCRIPT_KEY + "_second"
        self.made.extend([first, second])
        dry = self.tool("save", script=first, config=SCRIPT)
        refused = self.tool(
            "save", script=second, config=SCRIPT, change_code=dry.data["change_code"]
        )
        self.assertTrue(refused.error)
        self.assertIn("The change code is not the code", refused.data["error"])
        self.assertEqual(self.in_editor(second)[0], 404)

    def test_object_id_that_is_no_slug_is_refused(self) -> None:
        refused = self.tool("save", script="Config Tools Bad", config=SCRIPT)
        self.assertTrue(refused.error)
        self.assertIn("Home Assistant refuses the configuration", refused.data["error"])

    def test_configuration_that_home_assistant_refuses_changes_nothing(self) -> None:
        bad = {**SCRIPT, "sequence": [{"config_tools_no_such_action_key": 1}]}
        refused = self.tool("save", script=SCRIPT_KEY, config=bad)
        self.assertTrue(refused.error)
        self.assertEqual(self.in_editor(SCRIPT_KEY)[1], SCRIPT)

    def test_change_code_is_refused_after_a_change_in_the_editor(self) -> None:
        changed = {**SCRIPT, "description": "Written by the tool."}
        dry = self.tool("save", script=SCRIPT_KEY, config=changed)
        by_editor = {**SCRIPT, "description": "Written by the editor."}
        status, _body = self.instance.request(
            "POST", self.instance.editor("script", SCRIPT_KEY), by_editor
        )
        self.assertEqual(status, 200)
        late = self.tool(
            "save",
            script=SCRIPT_KEY,
            config=changed,
            change_code=dry.data["change_code"],
        )
        self.assertTrue(late.error)
        self.assertEqual(
            self.in_editor(SCRIPT_KEY)[1]["description"], "Written by the editor."
        )

    def test_delete_takes_the_script_and_its_entity_away(self) -> None:
        dry = self.tool("delete", script=self.entity_id)
        self.assertIs(dry.data["dry_run"], True)
        self.assertEqual(self.in_editor(SCRIPT_KEY)[0], 200)
        done = self.tool(
            "delete", script=SCRIPT_KEY, change_code=dry.data["change_code"]
        )
        self.assertFalse(done.error, done.data)
        self.assertEqual(self.in_editor(SCRIPT_KEY)[0], 404)
        self.assertIsNone(self.instance.entity_of("script", SCRIPT_KEY, present=False))


class SceneTest(KindTest):
    """The tools for a scene."""

    kind = "scene"

    def setUp(self) -> None:
        super().setUp()
        self.entity_id = self.make_by_the_editor(SCENE_KEY, SCENE)

    def test_two_tools_are_in_the_set_and_a_save_needs_only_the_configuration(
        self,
    ) -> None:
        self.check_tools_of_the_kind(["config"])

    def test_home_assistant_reads_the_scene_with_its_own_tool(self) -> None:
        self.check_home_assistant_reads(self.entity_id, ("name", SCENE["name"]))

    def test_save_replaces_the_scene(self) -> None:
        changed = {**SCENE, "icon": "mdi:flask"}
        dry = self.tool("save", scene=self.entity_id, config=changed)
        self.assertIs(dry.data["exists"], True)
        self.assertEqual(dry.data["id"], SCENE_KEY)
        done = self.tool(
            "save", scene=SCENE_KEY, config=changed, change_code=dry.data["change_code"]
        )
        self.assertFalse(done.error, done.data)
        self.assertEqual(self.in_editor(SCENE_KEY)[1]["icon"], "mdi:flask")
        self.assertEqual(done.data["entity_id"], self.entity_id)

    def test_new_scene_is_what_the_editor_endpoint_writes(self) -> None:
        config = {**SCENE, "name": "Config Tools test scene new"}
        dry = self.tool("save", config=config)
        key = dry.data["id"]
        self.made.append(key)
        self.assertIs(dry.data["exists"], False)
        done = self.tool(
            "save", scene=key, config=config, change_code=dry.data["change_code"]
        )
        self.assertFalse(done.error, done.data)
        by_tool = self.in_editor(key)[1]
        by_editor = self.in_editor(SCENE_KEY)[1]
        self.assertEqual(list(by_tool), list(by_editor))
        self.assertEqual(by_tool["entities"], by_editor["entities"])
        self.assertEqual(done.data["config"], by_tool)
        self.assertEqual(self.instance.entity_of("scene", key), done.data["entity_id"])

    def test_scene_that_home_assistant_refuses_changes_nothing(self) -> None:
        bad = {**SCENE, "entities": {"this is no entity id": "on"}}
        refused = self.tool("save", scene=SCENE_KEY, config=bad)
        self.assertTrue(refused.error)
        self.assertIn("Home Assistant refuses the configuration", refused.data["error"])
        self.assertEqual(self.in_editor(SCENE_KEY)[1]["entities"], SCENE["entities"])

    def test_delete_takes_the_scene_and_its_entity_away(self) -> None:
        dry = self.tool("delete", scene=SCENE_KEY)
        done = self.tool("delete", scene=SCENE_KEY, change_code=dry.data["change_code"])
        self.assertFalse(done.error, done.data)
        self.assertEqual(self.in_editor(SCENE_KEY)[0], 404)
        self.assertIsNone(self.instance.entity_of("scene", SCENE_KEY, present=False))

    def test_change_code_of_a_scene_does_not_fit_an_automation_tool(self) -> None:
        # Finding B10: with no automation of that key, the tool refused before its code
        # check, so the test passed with any code. An automation with the scene's key
        # makes the code check decide.
        self.addCleanup(self.instance.delete_automation_if_present, SCENE_KEY)
        config = {
            "alias": "Config Tools Code Test",
            "triggers": [],
            "conditions": [],
            "actions": [],
            "mode": "single",
        }
        arguments = {"automation": SCENE_KEY, "config": config}
        plan = self.instance.call_tool("config_tools__save_automation", arguments)
        self.assertFalse(plan.error, plan.data)
        made = self.instance.call_tool(
            "config_tools__save_automation",
            {**arguments, "change_code": plan.data["change_code"]},
        )
        self.assertFalse(made.error, made.data)
        dry = self.tool("delete", scene=SCENE_KEY)
        refused = self.instance.call_tool(
            "config_tools__delete_automation",
            {"automation": SCENE_KEY, "change_code": dry.data["change_code"]},
        )
        self.assertTrue(refused.error)
        self.assertIn("change code", refused.data["error"])
        self.assertEqual(self.in_editor(SCENE_KEY)[0], 200)


if __name__ == "__main__":
    unittest.main()
