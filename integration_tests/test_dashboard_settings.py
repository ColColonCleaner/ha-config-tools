"""The three tools for a dashboard's settings, on a test instance of Home Assistant.

A test makes one dashboard with the tool, compares it with what the UI's dashboard list
holds over the WebSocket API, changes its settings, and deletes it with the tool. Each
test deletes its dashboard at its end, also after a failed check.
"""

from __future__ import annotations

from typing import Any, ClassVar
import unittest

from client import Instance, ToolReply, from_environment

CREATE = "config_tools__create_dashboard"
UPDATE = "config_tools__update_dashboard"
DELETE = "config_tools__delete_dashboard"
SAVE = "config_tools__save_dashboard"
URL_PATH = "config-tools-settings-test"
TITLE = "Config Tools settings test"
CONFIG: dict[str, Any] = {
    "title": TITLE,
    "views": [
        {
            "title": "First",
            "cards": [
                {"type": "markdown", "content": "An integration test made this card."}
            ],
        }
    ],
}
RECORDS = "/config_tools/records/"


class DashboardSettingsTest(unittest.TestCase):
    """Each test runs against the instance that the environment names."""

    instance: ClassVar[Instance]

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()

    def setUp(self) -> None:
        self.instance.delete_dashboard_if_present(URL_PATH)
        self.addCleanup(self.instance.delete_dashboard_if_present, URL_PATH)

    def call(self, tool: str, **arguments: Any) -> ToolReply:
        return self.instance.call_tool(tool, arguments)

    def apply(self, tool: str, **arguments: Any) -> ToolReply:
        dry = self.call(tool, **arguments)
        self.assertFalse(dry.error, dry.data)
        return self.call(tool, **arguments, change_code=dry.data["change_code"])

    def test_three_tools_are_in_the_set_and_say_that_they_write(self) -> None:
        tools = self.instance.tools()
        for name, required in (
            (CREATE, ["dashboard", "title"]),
            (UPDATE, ["dashboard"]),
            (DELETE, ["dashboard"]),
        ):
            with self.subTest(tool=name):
                self.assertIs(tools[name]["annotations"]["readOnlyHint"], False)
                self.assertEqual(
                    sorted(tools[name]["inputSchema"]["required"]), required
                )
        properties = tools[UPDATE]["inputSchema"]["properties"]
        self.assertNotIn("url_path", properties)
        self.assertEqual(properties["show_in_sidebar"]["type"], "boolean")
        self.assertNotIn(CREATE, self.instance.tools("/api/mcp/assist"))

    def test_dashboard_from_its_creation_to_its_removal(self) -> None:
        dry = self.call(CREATE, dashboard=URL_PATH, title=TITLE)
        self.assertFalse(dry.error, dry.data)
        self.assertEqual(
            dry.data["new"],
            {
                "url_path": URL_PATH,
                "title": TITLE,
                "require_admin": False,
                "show_in_sidebar": True,
                "mode": "storage",
            },
        )
        self.assertIsNone(self.instance.dashboard_entry(URL_PATH))

        made = self.apply(
            CREATE,
            dashboard=URL_PATH,
            title=TITLE,
            icon="mdi:test-tube",
            show_in_sidebar=False,
            require_admin=True,
        )
        self.assertFalse(made.error, made.data)
        self.assertIs(made.data["done"], True)
        self.assertIn(RECORDS, made.data["record"].replace("\\", "/"))
        entry = self.instance.dashboard_entry(URL_PATH)
        assert entry is not None
        self.assertEqual(
            {key: entry[key] for key in made.data["settings"]}, made.data["settings"]
        )
        self.assertEqual(
            (entry["icon"], entry["show_in_sidebar"], entry["require_admin"]),
            ("mdi:test-tube", False, True),
        )
        self.assertIsNone(self.instance.dashboard_config(URL_PATH))

        saved = self.apply(
            SAVE,
            dashboard=URL_PATH,
            operations=[{"op": "add", "path": "", "value": CONFIG}],
        )
        self.assertFalse(saved.error, saved.data)

        changed = self.apply(UPDATE, dashboard=URL_PATH, title="Changed", icon="")
        self.assertFalse(changed.error, changed.data)
        entry = self.instance.dashboard_entry(URL_PATH)
        assert entry is not None
        self.assertEqual(entry["title"], "Changed")
        self.assertNotIn("icon", entry)
        self.assertEqual(changed.data["settings"]["title"], "Changed")
        self.assertEqual(self.instance.dashboard_config(URL_PATH), CONFIG)

        stale = self.call(UPDATE, dashboard=URL_PATH, require_admin=False)
        self.instance.update_dashboard_entry(URL_PATH, title="Saved in the UI")
        refused = self.call(
            UPDATE,
            dashboard=URL_PATH,
            require_admin=False,
            change_code=stale.data["change_code"],
        )
        self.assertTrue(refused.error)
        self.assertIn("not the code of this change", refused.data["error"])
        entry = self.instance.dashboard_entry(URL_PATH)
        assert entry is not None
        self.assertIs(entry["require_admin"], True)

        planned = self.call(DELETE, dashboard=URL_PATH)
        self.assertFalse(planned.error, planned.data)
        self.assertIs(planned.data["generated"], False)
        self.assertEqual(planned.data["views"][0]["pointer"], "/views/0")
        gone = self.call(
            DELETE, dashboard=URL_PATH, change_code=planned.data["change_code"]
        )
        self.assertFalse(gone.error, gone.data)
        self.assertIs(gone.data["done"], True)
        self.assertIn(f"-dashboard-{URL_PATH}.json", gone.data["record"])
        self.assertIsNone(self.instance.dashboard_entry(URL_PATH))

    def test_url_path_in_use_or_of_a_wrong_form_is_refused(self) -> None:
        for url_path, wanted in (
            ("config", "does not fit"),
            ("lovelace", "does not fit"),
            ("map-x y", "does not fit"),
        ):
            with self.subTest(url_path=url_path):
                reply = self.call(CREATE, dashboard=url_path, title="T")
                self.assertTrue(reply.error)
                self.assertIn(wanted, reply.data["error"])
        self.apply(CREATE, dashboard=URL_PATH, title=TITLE)
        reply = self.call(CREATE, dashboard=URL_PATH, title=TITLE)
        self.assertTrue(reply.error)
        self.assertIn("in use already", reply.data["error"])

    def test_delete_warns_for_a_url_path_that_a_creation_cannot_take(self) -> None:
        # Core makes such a dashboard for onboarding's map, with allow_single_word
        # (components/lovelace/__init__.py lines 293 to 312). The test makes one the
        # same way, and the tool's dry run of a delete changes nothing.
        single = "configtoolstest"
        self.instance.delete_dashboard_if_present(single)
        self.addCleanup(self.instance.delete_dashboard_if_present, single)
        (reply,) = self.instance.websocket(
            {
                "type": "lovelace/dashboards/create",
                "url_path": single,
                "title": TITLE,
                "allow_single_word": True,
                "show_in_sidebar": False,
                "require_admin": True,
            }
        )
        self.assertTrue(reply["success"], reply)
        planned = self.call(DELETE, dashboard=single)
        self.assertFalse(planned.error, planned.data)
        (warning,) = planned.data["warnings"]
        self.assertIn("config_tools__create_dashboard", warning)
        self.assertIsNotNone(self.instance.dashboard_entry(single))

    def test_default_dashboard_is_refused(self) -> None:
        reply = self.call(DELETE, dashboard="lovelace")
        self.assertTrue(reply.error)
        self.assertIn("default dashboard", reply.data["error"])


if __name__ == "__main__":
    unittest.main()
