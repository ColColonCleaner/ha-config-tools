"""The four dashboard tools on a test instance of Home Assistant.

Each test makes one dashboard of its own over the WebSocket API of Home Assistant, as the
UI does, calls a tool over MCP, compares the result with what the WebSocket API returns,
and deletes the dashboard at its end.
"""

from __future__ import annotations

import copy
from typing import Any
import unittest

from client import Instance, from_environment

LIST = "config_tools__list_dashboards"
GET = "config_tools__get_dashboard"
SAVE = "config_tools__save_dashboard"
RESOURCES = "config_tools__list_dashboard_resources"
URL_PATH = "config-tools-test"
TITLE = "Config Tools test"
CONFIG: dict[str, Any] = {
    "title": "Config Tools test",
    "views": [
        {
            "title": "First",
            "path": "first",
            "cards": [
                {"type": "markdown", "content": "An integration test made this card."},
                {"type": "entities", "entities": ["sun.sun"]},
            ],
        },
        {
            "title": "Second",
            "type": "sections",
            "sections": [{"type": "grid", "cards": [{"type": "clock"}]}],
        },
    ],
}
OPERATIONS = [
    {"op": "add", "path": "/views/0/cards/-", "value": {"type": "clock"}},
    {"op": "replace", "path": "/views/1/title", "value": "Changed"},
    {"op": "remove", "path": "/views/0/cards/0"},
]


class DashboardTest(unittest.TestCase):
    """Each test runs against the instance that the environment names."""

    instance: Instance

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()

    def setUp(self) -> None:
        self.instance.delete_dashboard_if_present(URL_PATH)
        self.instance.make_dashboard(URL_PATH, TITLE)
        self.addCleanup(self.instance.delete_dashboard_if_present, URL_PATH)

    def stored(self) -> dict[str, Any] | None:
        return self.instance.dashboard_config(URL_PATH)

    def with_config(self) -> None:
        self.instance.save_dashboard_config(URL_PATH, CONFIG)
        self.assertEqual(self.stored(), CONFIG)

    def save(self, operations: list[dict[str, Any]], code: str | None = None) -> Any:
        arguments: dict[str, Any] = {"dashboard": URL_PATH, "operations": operations}
        if code is not None:
            arguments["change_code"] = code
        return self.instance.call_tool(SAVE, arguments)

    def test_four_tools_are_in_the_set_and_three_say_that_they_only_read(self) -> None:
        tools = self.instance.tools()
        for name in (LIST, GET, SAVE, RESOURCES):
            self.assertIn(name, tools)
            reads = tools[name]["annotations"]["readOnlyHint"]
            self.assertIs(reads, name != SAVE, name)
        schema = tools[SAVE]["inputSchema"]
        self.assertEqual(sorted(schema["required"]), ["dashboard", "operations"])
        self.assertEqual(schema["properties"]["operations"]["type"], "array")
        self.assertNotIn(SAVE, self.instance.tools("/api/mcp/assist"))

    def test_list_holds_the_new_dashboard_as_generated(self) -> None:
        reply = self.instance.call_tool(LIST, {})
        self.assertFalse(reply.error, reply.data)
        mine = [d for d in reply.data["dashboards"] if d["dashboard"] == URL_PATH]
        self.assertEqual(
            mine,
            [
                {
                    "dashboard": URL_PATH,
                    "mode": "storage",
                    "title": TITLE,
                    "show_in_sidebar": False,
                    "require_admin": True,
                    "generated": True,
                }
            ],
        )
        names = [d["dashboard"] for d in reply.data["dashboards"]]
        self.assertIn("lovelace", names)

    def test_list_counts_the_views_of_a_stored_configuration(self) -> None:
        self.with_config()
        reply = self.instance.call_tool(LIST, {})
        mine = [d for d in reply.data["dashboards"] if d["dashboard"] == URL_PATH]
        self.assertEqual(mine[0]["views"], 2)
        self.assertNotIn("generated", mine[0])

    def test_get_returns_the_outline_and_a_part_of_what_the_ui_reads(self) -> None:
        self.with_config()
        outline = self.instance.call_tool(GET, {"dashboard": URL_PATH})
        self.assertFalse(outline.error, outline.data)
        self.assertEqual(outline.data["keys"], ["title", "views"])
        self.assertEqual(
            [(view["pointer"], view["title"]) for view in outline.data["views"]],
            [("/views/0", "First"), ("/views/1", "Second")],
        )
        self.assertEqual(
            (outline.data["views"][0]["cards"], outline.data["views"][1]["sections"]),
            (2, 1),
        )
        part = self.instance.call_tool(
            GET, {"dashboard": URL_PATH, "path": "/views/1/sections/0"}
        )
        self.assertEqual(part.data["config"], CONFIG["views"][1]["sections"][0])
        self.assertIn("type: clock", part.data["yaml"])
        self.assertEqual(part.data["change_code"], outline.data["change_code"])
        whole = self.instance.call_tool(GET, {"dashboard": URL_PATH, "path": ""})
        self.assertEqual(whole.data["config"], self.stored())

    def test_get_of_an_unknown_dashboard_and_of_a_wrong_path_is_an_error(self) -> None:
        self.with_config()
        reply = self.instance.call_tool(GET, {"dashboard": "config-tools-no-such"})
        self.assertTrue(reply.error)
        self.assertIn("No dashboard has the URL path", reply.data["error"])
        reply = self.instance.call_tool(
            GET, {"dashboard": URL_PATH, "path": "/views/9"}
        )
        self.assertTrue(reply.error)
        self.assertIn("holds 2 element", reply.data["error"])

    def test_dry_run_changes_nothing(self) -> None:
        self.with_config()
        reply = self.save(OPERATIONS)
        self.assertFalse(reply.error, reply.data)
        self.assertIs(reply.data["dry_run"], True)
        self.assertEqual(len(reply.data["operations"]), 3)
        self.assertIn("type: clock", reply.data["operations"][0]["new"])
        self.assertEqual(
            (reply.data["operations"][1]["now"], reply.data["operations"][1]["new"]),
            ("Second", "Changed"),
        )
        self.assertIn("type: markdown", reply.data["operations"][2]["now"])
        self.assertEqual(self.stored(), CONFIG)

    def test_change_with_the_code_is_what_the_ui_then_reads(self) -> None:
        self.with_config()
        code = self.save(OPERATIONS).data["change_code"]
        reply = self.save(OPERATIONS, code)
        self.assertFalse(reply.error, reply.data)
        self.assertIs(reply.data["done"], True)
        self.assertNotIn("as_asked", reply.data)
        expected = copy.deepcopy(CONFIG)
        expected["views"][0]["cards"] = [
            {"type": "entities", "entities": ["sun.sun"]},
            {"type": "clock"},
        ]
        expected["views"][1]["title"] = "Changed"
        self.assertEqual(self.stored(), expected)
        self.assertIn("-dashboard-config-tools-test.json", reply.data["record"])
        self.assertEqual(reply.data["views"][1]["title"], "Changed")

    def test_code_is_refused_after_a_save_in_the_ui(self) -> None:
        self.with_config()
        code = self.save(OPERATIONS).data["change_code"]
        changed = {**CONFIG, "title": "Saved in the UI"}
        self.instance.save_dashboard_config(URL_PATH, changed)
        reply = self.save(OPERATIONS, code)
        self.assertTrue(reply.error)
        self.assertIn("not the code of this change", reply.data["error"])
        self.assertEqual(self.stored(), changed)

    def test_code_fits_one_change_only_and_no_other_operations(self) -> None:
        self.with_config()
        code = self.save(OPERATIONS).data["change_code"]
        other = [{"op": "remove", "path": "/views/1"}]
        self.assertTrue(self.save(other, code).error)
        self.assertEqual(self.stored(), CONFIG)
        self.assertFalse(self.save(OPERATIONS, code).error)
        after = self.stored()
        self.assertTrue(self.save(OPERATIONS, code).error)
        self.assertEqual(self.stored(), after)

    def test_operation_that_does_not_fit_changes_nothing(self) -> None:
        self.with_config()
        reply = self.save([{"op": "replace", "path": "/views/5/title", "value": "x"}])
        self.assertTrue(reply.error)
        self.assertIn("Operation 1", reply.data["error"])
        reply = self.save([{"op": "test", "path": "/views/0/title", "value": "First"}])
        self.assertTrue(reply.error)
        self.assertIn("kinds are add, remove, replace, move, copy", reply.data["error"])
        reply = self.save(
            [{"op": "move", "from": "/views/0", "path": "/views/0/cards/0"}]
        )
        self.assertTrue(reply.error)
        self.assertIn("its own part", reply.data["error"])
        self.assertEqual(self.stored(), CONFIG)

    def test_move_takes_each_card_into_a_section(self) -> None:
        # The steps that make a masonry view into a sections view, with no card repeated.
        self.with_config()
        moves = [
            {
                "op": "add",
                "path": "/views/0/sections",
                "value": [{"type": "grid", "cards": []}],
            },
            {
                "op": "move",
                "from": "/views/0/cards/0",
                "path": "/views/0/sections/0/cards/-",
            },
            {
                "op": "move",
                "from": "/views/0/cards/0",
                "path": "/views/0/sections/0/cards/-",
            },
            {"op": "remove", "path": "/views/0/cards"},
            {"op": "add", "path": "/views/0/type", "value": "sections"},
            {
                "op": "copy",
                "from": "/views/1/sections/0/cards/0",
                "path": "/views/0/sections/0/cards/-",
            },
        ]
        dry = self.save(moves)
        self.assertFalse(dry.error, dry.data)
        self.assertEqual(dry.data["operations"][1]["from"], "/views/0/cards/0")
        self.assertEqual(self.stored(), CONFIG)
        self.assertFalse(self.save(moves, dry.data["change_code"]).error)
        view = self.stored()["views"][0]
        self.assertEqual(view["type"], "sections")
        self.assertNotIn("cards", view)
        self.assertEqual(
            view["sections"][0]["cards"],
            CONFIG["views"][0]["cards"] + CONFIG["views"][1]["sections"][0]["cards"],
        )

    def test_generated_dashboard_takes_a_whole_configuration(self) -> None:
        self.assertIsNone(self.stored())
        whole = [{"op": "add", "path": "", "value": CONFIG}]
        dry = self.save(whole)
        self.assertFalse(dry.error, dry.data)
        self.assertIs(dry.data["generated"], True)
        self.assertIsNone(self.stored())
        reply = self.save(whole, dry.data["change_code"])
        self.assertFalse(reply.error, reply.data)
        self.assertEqual(self.stored(), CONFIG)
        refused = self.instance.call_tool(GET, {"dashboard": URL_PATH})
        self.assertIs(refused.data["generated"], False)

    def test_generated_dashboard_refuses_a_path_into_it(self) -> None:
        reply = self.save([{"op": "add", "path": "/views", "value": []}])
        self.assertTrue(reply.error)
        self.assertIn("no document exists", reply.data["error"])
        self.assertIsNone(self.stored())

    def test_remove_of_the_empty_path_leaves_a_generated_dashboard(self) -> None:
        self.with_config()
        whole = [{"op": "remove", "path": ""}]
        reply = self.save(whole, self.save(whole).data["change_code"])
        self.assertFalse(reply.error, reply.data)
        self.assertIs(reply.data["generated"], True)
        self.assertIsNone(self.stored())

    def test_resources_are_what_the_ui_reads(self) -> None:
        reply = self.instance.call_tool(RESOURCES, {})
        self.assertFalse(reply.error, reply.data)
        self.assertEqual(reply.data["resource_mode"], "storage")
        self.assertEqual(reply.data["resources"], self.instance.dashboard_resources())


if __name__ == "__main__":
    unittest.main()
