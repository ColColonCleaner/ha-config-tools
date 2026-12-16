"""The five read-only tools of 0.7.0 on a test instance of Home Assistant.

Each tool reads what the instance holds: the dashboards, core's related search, the
recorder's states, the device registry and the users. The tests make no item, so they
need no clean-up.
"""

from __future__ import annotations

import csv
import io
import unittest

from client import Instance, from_environment

READ_TOOLS = (
    "config_tools__find_dashboard_parts",
    "config_tools__find_related",
    "config_tools__get_state_history",
    "config_tools__list_devices",
    "config_tools__list_users",
)


class ReadToolsTest(unittest.TestCase):
    """Each test runs against the instance that the environment names."""

    instance: Instance

    @classmethod
    def setUpClass(cls) -> None:
        cls.instance = from_environment()
        cls.instance.wait_until_running()
        cls.instance.set_up_integration()

    # The tool's name is positional only, so a tool argument `name` reaches the tool.
    def call(self, tool: str, /, **arguments: object) -> dict:
        reply = self.instance.call_tool(tool, arguments)
        self.assertIsNone(reply.protocol_error, tool)
        self.assertFalse(reply.error, reply.data)
        data: dict = reply.data
        return data

    def test_each_tool_is_in_the_set_and_says_that_it_reads(self) -> None:
        tools = self.instance.tools()
        for name in READ_TOOLS:
            with self.subTest(tool=name):
                notes = tools[name]["annotations"]
                self.assertEqual(
                    (notes["readOnlyHint"], notes["destructiveHint"]), (True, False)
                )

    def test_device_list_counts_and_filters(self) -> None:
        every = self.call("config_tools__list_devices", limit=1000)
        self.assertEqual(every["count"], len(every["devices"]))
        self.assertGreater(every["count"], 0)
        device = every["devices"][0]
        for key in (
            "id",
            "name",
            "connections",
            "identifiers",
            "config_entry",
            "entities",
        ):
            self.assertIn(key, device)
        one = self.call("config_tools__list_devices", name=device["name"] or "")
        self.assertIn(device["id"], [row["id"] for row in one["devices"]])

    def test_user_list_holds_no_secret(self) -> None:
        users = self.call("config_tools__list_users", include_system=True)
        self.assertGreater(users["count"], 0)
        for row in users["users"]:
            self.assertEqual(
                set(row),
                {
                    "id",
                    "name",
                    "is_active",
                    "is_admin",
                    "is_owner",
                    "system_generated",
                    "local_only",
                    "groups",
                    "person",
                },
            )

    def test_related_search_for_the_integration(self) -> None:
        found = self.call(
            "config_tools__find_related",
            item_type="integration",
            item_id="config_tools",
        )
        self.assertEqual(found["item_id"], "config_tools")
        self.assertIn("config_entry", found["related"])

    def test_state_history_of_the_sun(self) -> None:
        found = self.call(
            "config_tools__get_state_history", entity_ids=["sun.sun"], newest_first=True
        )
        rows = list(csv.reader(io.StringIO(found["csv"])))
        self.assertEqual(rows[0], ["entity_id", "state", "last_changed"])
        # The count holds each row after the filters, and the rows stop at the
        # default limit of 100.
        self.assertEqual(len(rows) - 1, min(found["counts"]["sun.sun"], 100))
        self.assertTrue(all(row[0] == "sun.sun" for row in rows[1:]))

    def test_dashboard_parts_count_and_refusal(self) -> None:
        found = self.call(
            "config_tools__find_dashboard_parts", kinds=["view"], limit=500
        )
        self.assertEqual(found["count"], len(found["matches"]))
        reply = self.instance.call_tool(
            "config_tools__find_dashboard_parts", {"dashboards": ["no-such-dashboard"]}
        )
        self.assertTrue(reply.error)


if __name__ == "__main__":
    unittest.main()
