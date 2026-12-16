"""The four tools for the dashboards, against stand-ins for Home Assistant's objects."""

from __future__ import annotations

import asyncio
import copy
import datetime
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any
import unittest
from unittest import mock

from support import (
    Context,
    Dashboard,
    Hass,
    HomeAssistantError,
    Resources,
    ToolInput,
    load,
)

const = load("const")
items = load("items")
records = load("records")
dashboards = load("dashboards")
dashboard_tools = load("dashboard_tools")

HOME = {
    "title": "Home",
    "views": [
        {"title": "Start", "path": "start", "cards": [{"type": "map"}]},
        {"title": "Energy", "type": "sections", "sections": [{"cards": []}]},
    ],
}
ENTRY = {
    "id": "house_plan",
    "url_path": "house-plan",
    "title": "House plan",
    "icon": "mdi:floor-plan",
    "show_in_sidebar": True,
    "require_admin": False,
    "mode": "storage",
}
ADD_CARD = [
    {"op": "add", "path": "/views/0/cards/-", "value": {"type": "clock"}},
    {"op": "replace", "path": "/views/1/title", "value": "Power"},
]


class DashboardCase(unittest.TestCase):
    """A Home Assistant stand-in with three dashboards and two resources."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        self.hass = Hass(self.folder)
        self.default = Dashboard(None)
        self.plan = Dashboard(copy.deepcopy(HOME), dict(ENTRY))
        self.file = Dashboard(
            copy.deepcopy(HOME),
            {"url_path": "from-file", "title": "From a file", "mode": "yaml"},
            mode="yaml",
        )
        self.resources = Resources(
            [{"id": "abc", "type": "module", "url": "/local/card.js"}]
        )
        self.hass.data["lovelace"] = SimpleNamespace(
            dashboards={
                None: self.default,
                "house-plan": self.plan,
                "from-file": self.file,
            },
            resources=self.resources,
            resource_mode="storage",
        )
        self.llm_context = SimpleNamespace(context=Context(user_id="user-1"))

    def call(self, tool: Any, **arguments: Any) -> Any:
        tool_input = ToolInput(tool.name, arguments)
        return asyncio.run(tool().async_call(self.hass, tool_input, self.llm_context))

    def record_files(self) -> list[Path]:
        folder = self.folder.joinpath(*records.RECORD_FOLDER)
        return sorted(folder.glob("*.json")) if folder.is_dir() else []


class FrameTest(unittest.TestCase):
    """What each tool declares, for all eight."""

    def test_eight_tools_have_the_prefix_and_name_the_integration(self) -> None:
        tools = dashboard_tools.dashboard_tools()
        self.assertEqual(
            [tool.name for tool in tools],
            [
                "config_tools__list_dashboards",
                "config_tools__get_dashboard",
                "config_tools__find_dashboard_parts",
                "config_tools__create_dashboard",
                "config_tools__update_dashboard",
                "config_tools__save_dashboard",
                "config_tools__delete_dashboard",
                "config_tools__list_dashboard_resources",
            ],
        )
        for tool in tools:
            self.assertEqual(tool.integration, const.DOMAIN, tool.name)
            self.assertTrue(tool.title and tool.description, tool.name)

    def test_only_the_four_write_tools_say_that_they_change_something(self) -> None:
        writes = {
            "config_tools__create_dashboard",
            "config_tools__update_dashboard",
            "config_tools__save_dashboard",
            "config_tools__delete_dashboard",
        }
        for tool in dashboard_tools.dashboard_tools():
            reads = tool.name not in writes
            self.assertIs(tool.annotations.read_only, reads, tool.name)
            self.assertIs(tool.annotations.destructive, not reads, tool.name)
            self.assertIs(tool.annotations.open_world, False, tool.name)

    def test_save_tool_needs_the_dashboard_and_the_operations(self) -> None:
        schema = dashboard_tools.SaveDashboardTool.parameters.schema
        kinds = {marker.key: type(marker).__name__ for marker in schema}
        self.assertEqual(
            kinds,
            {
                "dashboard": "Required",
                "operations": "Required",
                "change_code": "Optional",
            },
        )


class ListTest(DashboardCase):
    """The dashboard list."""

    def test_list_names_each_dashboard_with_its_entry_and_its_views(self) -> None:
        result = self.call(dashboard_tools.ListDashboardsTool)
        self.assertFalse(result.error)
        self.assertEqual(
            result.data["dashboards"],
            [
                {"dashboard": "lovelace", "mode": "storage", "generated": True},
                {
                    "dashboard": "house-plan",
                    "mode": "storage",
                    "title": "House plan",
                    "icon": "mdi:floor-plan",
                    "show_in_sidebar": True,
                    "require_admin": False,
                    "views": 2,
                },
                {
                    "dashboard": "from-file",
                    "mode": "yaml",
                    "title": "From a file",
                    "views": 2,
                },
            ],
        )

    def test_broken_yaml_dashboard_gets_its_error_and_the_list_goes_on(self) -> None:
        # Core raises the parse error of load_yaml for a YAML dashboard that does not
        # parse (M8).
        async def broken(force: bool) -> Any:
            raise HomeAssistantError("mapping values are not allowed here")

        self.file.async_load = broken  # type: ignore[method-assign]
        result = self.call(dashboard_tools.ListDashboardsTool)
        self.assertFalse(result.error, result.data)
        rows = {row["dashboard"]: row for row in result.data["dashboards"]}
        self.assertEqual(rows["house-plan"]["views"], 2)
        self.assertEqual(
            rows["from-file"]["error"],
            "Home Assistant cannot load the dashboard: "
            "mapping values are not allowed here",
        )

    def test_dashboard_with_the_url_path_lovelace_stands_for_the_default(self) -> None:
        own = Dashboard(
            copy.deepcopy(HOME), {"url_path": "lovelace", "title": "Overview"}
        )
        self.hass.data["lovelace"].dashboards["lovelace"] = own
        listed = self.call(dashboard_tools.ListDashboardsTool).data["dashboards"]
        named = [entry for entry in listed if entry["dashboard"] == "lovelace"]
        self.assertEqual(len(named), 1)
        self.assertEqual(named[0]["title"], "Overview")
        self.assertEqual(self.default.calls, [])

    def test_instance_with_no_dashboard_data_gives_an_error_of_the_tool(self) -> None:
        del self.hass.data["lovelace"]
        for tool in dashboard_tools.dashboard_tools():
            arguments = {"dashboard": "lovelace", "operations": ADD_CARD, "title": "T"}
            wanted = {key.key for key in tool.parameters.schema}
            result = self.call(
                type(tool), **{k: v for k, v in arguments.items() if k in wanted}
            )
            self.assertTrue(result.error, tool.name)
            self.assertIn("lovelace is not loaded", result.data["error"])


class GetTest(DashboardCase):
    """One dashboard, as an outline or as one part."""

    def test_outline_holds_only_what_json_can_hold(self) -> None:
        # YAML reads an unquoted 2024-05-01 as a date, and the MCP server writes the
        # answer with json.dumps and no default (L6).
        self.file.stored = {"views": [{"title": datetime.date(2024, 5, 1)}]}
        result = self.call(dashboard_tools.GetDashboardTool, dashboard="from-file")
        self.assertFalse(result.error, result.data)
        self.assertEqual(result.data["views"][0]["title"], "2024-05-01")
        json.dumps(result.data)

    def test_call_with_no_path_returns_the_outline_and_the_change_code(self) -> None:
        result = self.call(dashboard_tools.GetDashboardTool, dashboard="house-plan")
        self.assertFalse(result.error)
        self.assertEqual(result.data["keys"], ["title", "views"])
        self.assertEqual(
            [view["pointer"] for view in result.data["views"]], ["/views/0", "/views/1"]
        )
        self.assertEqual(result.data["change_code"], items.change_code(HOME))
        self.assertIs(result.data["generated"], False)
        self.assertNotIn("config", result.data)

    def test_path_returns_that_part_as_an_object_and_as_yaml_text(self) -> None:
        result = self.call(
            dashboard_tools.GetDashboardTool, dashboard="house-plan", path="/views/0"
        )
        self.assertEqual(result.data["config"], HOME["views"][0])
        self.assertIn("title: Start", result.data["yaml"])
        self.assertEqual(result.data["change_code"], items.change_code(HOME))

    def test_empty_path_returns_the_whole_configuration(self) -> None:
        result = self.call(
            dashboard_tools.GetDashboardTool, dashboard="house-plan", path=""
        )
        self.assertEqual(result.data["config"], HOME)

    def test_part_that_is_a_text_stays_a_text(self) -> None:
        result = self.call(
            dashboard_tools.GetDashboardTool, dashboard="house-plan", path="/title"
        )
        self.assertEqual((result.data["config"], result.data["yaml"]), ("Home", "Home"))

    def test_part_that_is_a_date_comes_back_as_text(self) -> None:
        # Finding C5: the yaml form of a scalar part was the date object itself, which
        # the MCP server's json.dumps refuses.
        self.file.stored = {"views": [{"title": datetime.date(2024, 5, 1)}]}
        result = self.call(
            dashboard_tools.GetDashboardTool,
            dashboard="from-file",
            path="/views/0/title",
        )
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            (result.data["config"], result.data["yaml"]), ("2024-05-01", "2024-05-01")
        )
        json.dumps(result.data)

    def test_yaml_dashboard_that_does_not_load_is_an_error_of_the_tool(self) -> None:
        # Finding C5: core's getmtime raises FileNotFoundError for a YAML file that went
        # away after a load, and a file that does not parse raises a core error.
        for fault in (
            FileNotFoundError("ui-lovelace.yaml"),
            HomeAssistantError("mapping values are not allowed here"),
        ):
            with self.subTest(fault=type(fault).__name__):

                async def broken(force: bool, fault: Exception = fault) -> Any:
                    raise fault

                self.file.async_load = broken  # type: ignore[method-assign]
                result = self.call(
                    dashboard_tools.GetDashboardTool, dashboard="from-file"
                )
                self.assertTrue(result.error)
                self.assertIn(
                    "Home Assistant cannot load the dashboard", result.data["error"]
                )

    def test_generated_dashboard_has_no_outline(self) -> None:
        result = self.call(dashboard_tools.GetDashboardTool, dashboard="lovelace")
        self.assertFalse(result.error)
        self.assertIs(result.data["generated"], True)
        self.assertNotIn("views", result.data)

    def test_unknown_dashboard_and_wrong_path_are_errors_of_the_tool(self) -> None:
        result = self.call(dashboard_tools.GetDashboardTool, dashboard="no-such")
        self.assertTrue(result.error)
        self.assertIn("No dashboard has the URL path 'no-such'", result.data["error"])
        result = self.call(
            dashboard_tools.GetDashboardTool, dashboard="house-plan", path="/views/7"
        )
        self.assertTrue(result.error)
        self.assertIn("holds 2 element", result.data["error"])


class FindPartsTest(DashboardCase):
    """The search for parts across the dashboards."""

    def setUp(self) -> None:
        super().setUp()
        self.plan.stored = {
            "views": [
                {
                    "title": "Start",
                    "cards": [
                        {
                            "type": "tile",
                            "entity": "light.porch",
                            "icon_animation": True,
                        },
                        {"type": "map", "entities": ["person.ann"]},
                    ],
                },
                {"title": "Energy", "badges": ["light.porch"]},
            ]
        }

    def test_finds_parts_across_the_dashboards(self) -> None:
        result = self.call(
            dashboard_tools.FindDashboardPartsTool, entities=["light.porch"]
        )
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            [
                (row["dashboard"], row["pointer"], row["kind"])
                for row in result.data["matches"]
            ],
            [
                ("house-plan", "/views/0/cards/0", "card"),
                ("house-plan", "/views/1/badges/0", "badge"),
            ],
        )
        self.assertEqual(result.data["count"], 2)
        self.assertEqual(result.data["matches"][0]["type"], "tile")
        self.assertEqual(result.data["matches"][0]["view_title"], "Start")
        self.assertNotIn("yaml", result.data["matches"][0])
        self.assertEqual(
            result.data["skipped"], [{"dashboard": "lovelace", "generated": True}]
        )

    def test_names_dashboards_and_views_and_shows_the_yaml(self) -> None:
        result = self.call(
            dashboard_tools.FindDashboardPartsTool,
            dashboards=["from-file"],
            views=["start"],
            types=["map"],
            include_config=True,
        )
        self.assertEqual(
            [(row["dashboard"], row["pointer"]) for row in result.data["matches"]],
            [("from-file", "/views/0/cards/0")],
        )
        self.assertEqual(result.data["matches"][0]["yaml"], "type: map\n")

    def test_key_and_value_text(self) -> None:
        result = self.call(
            dashboard_tools.FindDashboardPartsTool, key="icon_animation", value="true"
        )
        self.assertEqual(
            [row["pointer"] for row in result.data["matches"]], ["/views/0/cards/0"]
        )
        result = self.call(
            dashboard_tools.FindDashboardPartsTool, key="icon_animation", value="false"
        )
        self.assertEqual(result.data["matches"], [])

    def test_limit_keeps_the_count(self) -> None:
        result = self.call(dashboard_tools.FindDashboardPartsTool, limit=1)
        self.assertEqual(len(result.data["matches"]), 1)
        self.assertGreater(result.data["count"], 1)

    def test_refuses_an_unknown_dashboard_kind_or_a_value_with_no_key(self) -> None:
        for arguments in (
            {"dashboards": ["no-such"]},
            {"kinds": ["row"]},
            {"value": "true"},
        ):
            result = self.call(dashboard_tools.FindDashboardPartsTool, **arguments)
            self.assertTrue(result.error, arguments)

    def test_reads_only(self) -> None:
        self.call(dashboard_tools.FindDashboardPartsTool, entities=["light.porch"])
        self.assertEqual(self.plan.calls, ["load"])
        self.assertEqual(self.record_files(), [])


class SaveTest(DashboardCase):
    """A change of one dashboard: the dry run, and the change with its code."""

    def dry_run(self, name: str = "house-plan", operations: Any = None) -> Any:
        return self.call(
            dashboard_tools.SaveDashboardTool,
            dashboard=name,
            operations=ADD_CARD if operations is None else operations,
        )

    def apply(self, code: str, name: str = "house-plan", operations: Any = None) -> Any:
        return self.call(
            dashboard_tools.SaveDashboardTool,
            dashboard=name,
            operations=ADD_CARD if operations is None else operations,
            change_code=code,
        )

    def test_dry_run_changes_nothing_and_returns_each_part_and_a_code(self) -> None:
        result = self.dry_run()
        self.assertFalse(result.error)
        self.assertIs(result.data["dry_run"], True)
        self.assertEqual(self.plan.stored, HOME)
        self.assertNotIn("save", self.plan.calls)
        self.assertEqual(self.record_files(), [])
        first, second = result.data["operations"]
        self.assertEqual(
            (first["op"], first["path"], first["now"]),
            ("add", "/views/0/cards/-", None),
        )
        self.assertIn("type: clock", first["new"])
        self.assertEqual((second["now"], second["new"]), ("Energy", "Power"))
        self.assertRegex(result.data["change_code"], r"^[0-9a-f]{16}$")
        self.assertIn(result.data["change_code"], result.data["next"])
        self.assertTrue(result.data["next"].startswith(const.SHOW_TEXT))

    def test_move_into_a_section_shows_its_from_and_saves(self) -> None:
        move = [
            {
                "op": "move",
                "from": "/views/0/cards/0",
                "path": "/views/1/sections/0/cards/-",
            }
        ]
        result = self.dry_run(operations=move)
        self.assertFalse(result.error)
        (part,) = result.data["operations"]
        self.assertEqual(
            (part["op"], part["from"], part["path"], part["now"]),
            ("move", "/views/0/cards/0", "/views/1/sections/0/cards/-", None),
        )
        self.assertIn("type: map", part["new"])
        self.apply(result.data["change_code"], operations=move)
        self.assertEqual(self.plan.stored["views"][0]["cards"], [])
        self.assertEqual(
            self.plan.stored["views"][1]["sections"][0]["cards"], [{"type": "map"}]
        )

    def test_call_with_the_code_saves_the_new_whole_configuration(self) -> None:
        code = self.dry_run().data["change_code"]
        result = self.apply(code)
        self.assertFalse(result.error)
        self.assertIs(result.data["done"], True)
        self.assertEqual(
            self.plan.stored["views"][0]["cards"], [{"type": "map"}, {"type": "clock"}]
        )
        self.assertEqual(self.plan.stored["views"][1]["title"], "Power")
        self.assertEqual(self.plan.calls.count("save"), 1)
        self.assertEqual(result.data["views"][0]["cards"], 2)

    def test_record_holds_the_whole_configuration_before_and_after(self) -> None:
        result = self.apply(self.dry_run().data["change_code"])
        (path,) = self.record_files()
        self.assertEqual(result.data["record"], str(path))
        self.assertIn("-dashboard-house-plan.json", path.name)
        content = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(content["before"], HOME)
        self.assertEqual(content["after"], self.plan.stored)
        self.assertEqual(
            (content["kind"], content["id"], content["user_id"], content["tool"]),
            ("dashboard", "house-plan", "user-1", "config_tools__save_dashboard"),
        )

    def test_wrong_code_changes_nothing_and_writes_no_record(self) -> None:
        result = self.apply("0000000000000000")
        self.assertTrue(result.error)
        self.assertIn("not the code of this change", result.data["error"])
        self.assertEqual(self.plan.stored, HOME)
        self.assertEqual(self.record_files(), [])

    def test_code_is_refused_after_the_dashboard_changed(self) -> None:
        code = self.dry_run().data["change_code"]
        self.plan.stored = {**HOME, "title": "Changed in the UI"}
        result = self.apply(code)
        self.assertTrue(result.error)
        self.assertEqual(self.plan.stored["title"], "Changed in the UI")
        self.assertNotIn("save", self.plan.calls)

    def test_code_is_refused_for_other_operations_and_another_dashboard(self) -> None:
        code = self.dry_run().data["change_code"]
        other = [{"op": "remove", "path": "/views/1"}]
        self.assertTrue(self.apply(code, operations=other).error)
        twin = Dashboard(copy.deepcopy(HOME), {**ENTRY, "url_path": "twin"})
        self.hass.data["lovelace"].dashboards["twin"] = twin
        self.assertTrue(self.apply(code, name="twin").error)
        self.assertEqual(twin.stored, HOME)

    def test_code_fits_one_change_only(self) -> None:
        code = self.dry_run().data["change_code"]
        self.assertFalse(self.apply(code).error)
        self.assertTrue(self.apply(code).error)
        self.assertEqual(self.plan.calls.count("save"), 1)

    def test_dashboard_of_a_yaml_file_is_refused_at_the_dry_run(self) -> None:
        result = self.dry_run(name="from-file")
        self.assertTrue(result.error)
        self.assertIn("the UI cannot edit it", result.data["error"])
        self.assertEqual(self.file.calls, [])

    def test_operation_that_does_not_fit_is_an_error_of_the_tool(self) -> None:
        result = self.dry_run(operations=[{"op": "remove", "path": "/views/9"}])
        self.assertTrue(result.error)
        self.assertIn("Operation 1", result.data["error"])

    def test_generated_dashboard_takes_a_whole_configuration(self) -> None:
        whole = [{"op": "add", "path": "", "value": {"views": [{"title": "Mine"}]}}]
        dry = self.dry_run(name="lovelace", operations=whole)
        self.assertFalse(dry.error)
        self.assertIs(dry.data["generated"], True)
        self.assertIsNone(dry.data["operations"][0]["now"])
        result = self.apply(dry.data["change_code"], name="lovelace", operations=whole)
        self.assertFalse(result.error)
        self.assertEqual(self.default.stored, {"views": [{"title": "Mine"}]})
        self.assertIs(result.data["generated"], False)

    def test_generated_dashboard_refuses_a_path_into_it(self) -> None:
        result = self.dry_run(
            name="lovelace", operations=[{"op": "add", "path": "/views", "value": []}]
        )
        self.assertTrue(result.error)
        self.assertIn("no document exists", result.data["error"])

    def test_remove_of_the_empty_path_deletes_the_stored_configuration(self) -> None:
        whole = [{"op": "remove", "path": ""}]
        dry = self.dry_run(operations=whole)
        self.assertIsNone(dry.data["operations"][0]["new"])
        result = self.apply(dry.data["change_code"], operations=whole)
        self.assertFalse(result.error)
        self.assertIsNone(self.plan.stored)
        self.assertIn("delete", self.plan.calls)
        self.assertNotIn("save", self.plan.calls)
        self.assertIs(result.data["generated"], True)
        self.assertNotIn("views", result.data)
        (path,) = self.record_files()
        content = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual((content["before"], content["after"]), (HOME, None))

    def test_whole_configuration_that_is_no_object_is_refused(self) -> None:
        result = self.dry_run(operations=[{"op": "replace", "path": "", "value": []}])
        self.assertTrue(result.error)
        self.assertIn("is an object", result.data["error"])

    def test_record_that_does_not_reach_the_disk_stops_the_change(self) -> None:
        code = self.dry_run().data["change_code"]
        failed = records.RecordError("The record does not read back.")
        with mock.patch.object(dashboards, "write_record", side_effect=failed):
            result = self.apply(code)
        self.assertTrue(result.error)
        self.assertIn("does not read back", result.data["error"])
        self.assertEqual(self.plan.stored, HOME)
        self.assertNotIn("save", self.plan.calls)

    def test_ui_save_during_the_record_write_stops_the_change(self) -> None:
        # Finding C1: a save in the UI's dashboard editor while the tool wrote its
        # record was lost under the tool's save.
        code = self.dry_run().data["change_code"]
        by_ui = {**HOME, "title": "Saved in the UI"}
        self.hass.after_executor["write_record"] = lambda: setattr(
            self.plan, "stored", by_ui
        )
        result = self.apply(code)
        self.assertTrue(result.error)
        self.assertIn("changed while", result.data["error"])
        self.assertIs(self.plan.stored, by_ui)
        self.assertNotIn("save", self.plan.calls)
        self.assertEqual(self.record_files(), [])

    def test_result_holds_no_as_asked_field(self) -> None:
        # Finding C8: core keeps the saved object itself, so a read back always equals
        # it, and the field could never be false.
        result = self.apply(self.dry_run().data["change_code"])
        self.assertFalse(result.error)
        self.assertNotIn("as_asked", result.data)

    def test_given_operations_and_the_stored_state_do_not_change_in_a_dry_run(
        self,
    ) -> None:
        operations = copy.deepcopy(ADD_CARD)
        self.dry_run(operations=operations)
        self.assertEqual(operations, ADD_CARD)
        self.assertEqual(self.plan.stored, HOME)

    def test_change_runs_under_one_lock_of_the_integration(self) -> None:
        # Finding C10: the lock must be held while the record is written, not only
        # exist after the call.
        held: list[bool] = []
        self.hass.after_executor["write_record"] = lambda: held.append(
            self.hass.data[const.DOMAIN]["dashboard_lock"].locked()
        )
        self.apply(self.dry_run().data["change_code"])
        lock = self.hass.data[const.DOMAIN]["dashboard_lock"]
        self.assertIsInstance(lock, asyncio.Lock)
        self.assertEqual(held, [True])
        self.assertFalse(lock.locked())


class ResourcesTest(DashboardCase):
    """The resources that the dashboards load."""

    def test_collection_of_another_form_is_a_refusal_with_the_version(self) -> None:
        # Finding C2: the tool reads the collection's store, which has no public reader.
        del self.resources.store
        result = self.call(dashboard_tools.ListDashboardResourcesTool)
        self.assertTrue(result.error)
        self.assertIn("does not fit Home Assistant 0.0.0", result.data["error"])

    def test_resources_come_from_the_store_with_no_load(self) -> None:
        # The collection's first load can move resources and save two files, and
        # the tool only reads (L8).
        first = self.call(dashboard_tools.ListDashboardResourcesTool)
        second = self.call(dashboard_tools.ListDashboardResourcesTool)
        self.assertFalse(first.error)
        self.assertEqual(
            first.data,
            {
                "resource_mode": "storage",
                "resources": [{"id": "abc", "type": "module", "url": "/local/card.js"}],
            },
        )
        self.assertEqual(second.data, first.data)
        self.assertEqual(self.resources.loads, 0)

    def test_collection_with_no_store_file_has_no_resources(self) -> None:
        self.resources.stored = None
        result = self.call(dashboard_tools.ListDashboardResourcesTool)
        self.assertEqual(result.data["resources"], [])

    def test_loaded_collection_gives_its_items(self) -> None:
        self.resources.loaded = True
        self.resources.stored = None
        result = self.call(dashboard_tools.ListDashboardResourcesTool)
        self.assertEqual(len(result.data["resources"]), 1)

    def test_collection_with_no_load_state_is_read_as_it_is(self) -> None:
        self.hass.data["lovelace"].resources = SimpleNamespace(
            async_items=lambda: [{"type": "js", "url": "/local/old.js"}]
        )
        self.hass.data["lovelace"].resource_mode = "yaml"
        result = self.call(dashboard_tools.ListDashboardResourcesTool)
        self.assertEqual(result.data["resource_mode"], "yaml")
        self.assertEqual(
            result.data["resources"], [{"type": "js", "url": "/local/old.js"}]
        )


if __name__ == "__main__":
    unittest.main()
