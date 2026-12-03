"""The two blueprint tools, on a test instance of Home Assistant.

A test saves one automation blueprint with the tool, makes an automation that uses it
through the UI automation editor's endpoint, changes the blueprint, and checks that the
automation runs the new version. It then deletes the blueprint. Each test deletes its
automation and its blueprint at its end, also after a failed check.
"""

from __future__ import annotations

from typing import Any, ClassVar
import unittest

from client import Instance, ToolReply, from_environment

SAVE = "config_tools__save_blueprint"
DELETE = "config_tools__delete_blueprint"
VENDOR_GET = "blueprint__get_blueprint"
DOMAIN = "automation"
# The file lies directly in the domain's blueprint folder, so its removal leaves no
# folder that the test made.
PATH = "config_tools_test_mode.yaml"
KEY = "config_tools_test_blueprint_user"
EDITOR = f"/api/config/automation/config/{KEY}"
RECORDS = "/config_tools/records/"
BLUEPRINT = """\
blueprint:
  name: Config Tools test blueprint
  description: An integration test of ha-config-tools made this blueprint.
  domain: automation
  input:
    time:
      name: Time
      selector:
        time: {}
triggers:
- trigger: time
  at: !input time
actions:
- delay:
    seconds: 1
mode: single
"""
CHANGED = BLUEPRINT.replace("mode: single", "mode: parallel\nmax: 3")
# A version with a new input and no default for it. The test's automation gives no
# value for it, so Home Assistant cannot load the automation after the reload.
NEEDS_INPUT = CHANGED.replace(
    "  input:\n", "  input:\n    seconds:\n      name: Seconds\n"
).replace("    seconds: 1\n", "    seconds: !input seconds\n")
AUTOMATION: dict[str, Any] = {
    "alias": "Config Tools test blueprint user",
    "description": "An integration test of ha-config-tools made this automation.",
    "use_blueprint": {"path": PATH, "input": {"time": "03:21:00"}},
}


class BlueprintTest(unittest.TestCase):
    """Each test runs against the instance that the environment names."""

    instance: ClassVar[Instance]

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()

    def setUp(self) -> None:
        self.clean()
        self.addCleanup(self.clean)

    def clean(self) -> None:
        self.instance.delete_automation_if_present(KEY)
        self.instance.automation_entity(KEY, present=False)
        self.instance.delete_blueprint_if_present(DOMAIN, PATH)

    def call(self, tool: str, **arguments: Any) -> ToolReply:
        return self.instance.call_tool(tool, arguments)

    def apply(self, tool: str, **arguments: Any) -> ToolReply:
        dry = self.call(tool, **arguments)
        self.assertFalse(dry.error, dry.data)
        return self.call(tool, **arguments, change_code=dry.data["change_code"])

    def mode(self, entity_id: str) -> str:
        state = self.instance.state(entity_id)
        assert state is not None
        mode: str = state["attributes"]["mode"]
        return mode

    def test_two_tools_are_in_the_set_and_say_that_they_write(self) -> None:
        tools = self.instance.tools()
        for name, required in (
            (SAVE, ["domain", "path", "yaml"]),
            (DELETE, ["domain", "path"]),
        ):
            with self.subTest(tool=name):
                self.assertIs(tools[name]["annotations"]["readOnlyHint"], False)
                self.assertEqual(
                    sorted(tools[name]["inputSchema"]["required"]), required
                )
        self.assertNotIn(SAVE, self.instance.tools("/api/mcp/assist"))

    def test_blueprint_from_its_creation_to_its_removal(self) -> None:
        dry = self.call(SAVE, domain=DOMAIN, path=PATH, yaml=BLUEPRINT)
        self.assertFalse(dry.error, dry.data)
        self.assertEqual(
            (dry.data["exists"], dry.data["now"], dry.data["used_by"]),
            (False, None, []),
        )
        self.assertIn("at: !input time\n", dry.data["new"])
        self.assertNotIn(PATH, self.instance.blueprints(DOMAIN))

        made = self.call(
            SAVE,
            domain=DOMAIN,
            path=PATH,
            yaml=BLUEPRINT,
            change_code=dry.data["change_code"],
        )
        self.assertFalse(made.error, made.data)
        self.assertIs(made.data["done"], True)
        self.assertIn(RECORDS, made.data["record"].replace("\\", "/"))
        listed = self.instance.blueprints(DOMAIN)
        self.assertEqual(
            listed[PATH]["metadata"]["name"], "Config Tools test blueprint"
        )
        # Home Assistant's own tool reads the file in the form that the save wrote.
        read = self.call(VENDOR_GET, domain=DOMAIN, path=PATH)
        self.assertFalse(read.error, read.data)
        self.assertEqual(read.data["yaml"], made.data["yaml"])

        status, body = self.instance.request("POST", EDITOR, AUTOMATION)
        self.assertEqual((status, body), (200, {"result": "ok"}))
        entity_id = self.instance.automation_entity(KEY)
        assert entity_id is not None
        self.assertEqual(self.mode(entity_id), "single")

        planned = self.call(SAVE, domain=DOMAIN, path=PATH, yaml=CHANGED)
        self.assertFalse(planned.error, planned.data)
        self.assertEqual(planned.data["used_by"], [entity_id])
        self.assertIs(planned.data["reload"], True)
        self.assertEqual(planned.data["now"], made.data["yaml"])
        changed = self.call(
            SAVE,
            domain=DOMAIN,
            path=PATH,
            yaml=CHANGED,
            change_code=planned.data["change_code"],
        )
        self.assertFalse(changed.error, changed.data)
        self.assertIs(changed.data["reloaded"], True)
        # The tool waits for the reload, so the automation runs the new version now.
        self.assertEqual(self.mode(entity_id), "parallel")
        self.assertEqual(
            [user["entity_id"] for user in changed.data["used_by"]], [entity_id]
        )
        self.assertEqual(changed.data["made_unavailable"], [])

        # When the file holds the text already, a save writes no record and reloads
        # nothing.
        same = self.call(SAVE, domain=DOMAIN, path=PATH, yaml=CHANGED)
        self.assertIs(same.data["changes"], False)
        unchanged = self.call(
            SAVE,
            domain=DOMAIN,
            path=PATH,
            yaml=CHANGED,
            change_code=same.data["change_code"],
        )
        self.assertFalse(unchanged.error, unchanged.data)
        self.assertEqual(
            (unchanged.data["changed"], unchanged.data["record"]), (False, None)
        )

        # A version that the automation cannot load makes it unavailable, and the
        # result says so as an error.
        broken = self.apply(SAVE, domain=DOMAIN, path=PATH, yaml=NEEDS_INPUT)
        self.assertTrue(broken.error)
        self.assertIs(broken.data["done"], True)
        self.assertEqual(broken.data["made_unavailable"], [entity_id])
        self.assertIn(entity_id, broken.data["error"])
        state = self.instance.state(entity_id)
        assert state is not None
        self.assertEqual(state["state"], "unavailable")

        used = self.call(DELETE, domain=DOMAIN, path=PATH)
        self.assertTrue(used.error)
        self.assertEqual(used.data["used_by"], [entity_id])
        self.assertIn(entity_id, used.data["error"])
        self.assertIn(PATH, self.instance.blueprints(DOMAIN))

        self.instance.delete_automation_if_present(KEY)
        self.instance.automation_entity(KEY, present=False)
        gone = self.apply(DELETE, domain=DOMAIN, path=PATH)
        self.assertFalse(gone.error, gone.data)
        self.assertIs(gone.data["done"], True)
        self.assertNotIn(PATH, self.instance.blueprints(DOMAIN))

    def test_text_that_home_assistant_refuses_changes_nothing(self) -> None:
        for text, wanted in (
            ("blueprint: [", "does not parse as YAML"),
            (BLUEPRINT.replace("domain: automation", "domain: script"), "incorrect"),
            (BLUEPRINT.replace("at: !input time", "at: !input other"), "Missing input"),
            (
                BLUEPRINT.replace("triggers:\n", "trigger: []\ntriggers:\n"),
                "Cannot specify both 'trigger' and 'triggers'",
            ),
        ):
            with self.subTest(wanted=wanted):
                reply = self.call(SAVE, domain=DOMAIN, path=PATH, yaml=text)
                self.assertTrue(reply.error)
                self.assertIn(wanted, reply.data["error"])
        self.assertNotIn(PATH, self.instance.blueprints(DOMAIN))

    def test_tag_that_core_runs_while_it_parses_is_refused(self) -> None:
        # Home Assistant's loader would read secrets.yaml, an environment variable or
        # a folder for these tags, and the dry run would show the value.
        for tag in (
            "!include secrets.yaml",
            "!include_dir_named packages",
            "!env_var SUPERVISOR_TOKEN",
            "!secret config_tools_test",
            "!custom value",
        ):
            with self.subTest(tag=tag):
                reply = self.call(
                    SAVE, domain=DOMAIN, path=PATH, yaml=f"{BLUEPRINT}extra: {tag}\n"
                )
                self.assertTrue(reply.error)
                self.assertIn(f"tag {tag.split()[0]}", reply.data["error"])
                self.assertNotIn("new", reply.data)
        self.assertNotIn(PATH, self.instance.blueprints(DOMAIN))

    def test_path_that_leaves_the_folder_and_a_missing_file_are_refused(
        self,
    ) -> None:
        reply = self.call(SAVE, domain=DOMAIN, path="../x.yaml", yaml=BLUEPRINT)
        self.assertTrue(reply.error)
        self.assertIn("names no file", reply.data["error"])
        reply = self.call(DELETE, domain=DOMAIN, path=PATH)
        self.assertTrue(reply.error)
        self.assertIn("holds no blueprint file", reply.data["error"])


if __name__ == "__main__":
    unittest.main()
