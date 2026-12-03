"""The three tools for a dashboard's settings: create, update and delete.

The stand-in for Home Assistant holds three dashboards and the UI's four commands for
the dashboard list. A stand-in for a WebSocket API connection runs each command.
"""

from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any, ClassVar
import unittest
from unittest import mock

from support import (
    PANELS_KEY,
    Context,
    Dashboard,
    DashboardEntries,
    Hass,
    HomeAssistantError,
    Resources,
    ToolInput,
    load,
)

commands = load("commands")
const = load("const")
records = load("records")
dashboards = load("dashboards")
dashboard_tools = load("dashboard_tools")
FAILED_RECORD = records.RecordError("The record does not read back.")

HOME = {"title": "Home", "views": [{"title": "Start", "cards": [{"type": "map"}]}]}
ENTRY = {
    "id": "house_plan",
    "url_path": "house-plan",
    "title": "House plan",
    "icon": "mdi:floor-plan",
    "show_in_sidebar": True,
    "require_admin": False,
    "mode": "storage",
}
SETTINGS = {key: value for key, value in ENTRY.items() if key != "id"}
CREATE = dashboard_tools.CreateDashboardTool
UPDATE = dashboard_tools.UpdateDashboardTool
DELETE = dashboard_tools.DeleteDashboardTool


class SettingsCase(unittest.TestCase):
    """A stand-in with a default dashboard, a storage dashboard and a YAML one."""

    user_id: str | None = "user-1"

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.hass = Hass(self.folder)
        self.default = Dashboard(None)
        self.plan = Dashboard(copy.deepcopy(HOME), dict(ENTRY))
        self.file = Dashboard(
            copy.deepcopy(HOME),
            {"url_path": "from-file", "title": "From a file", "mode": "yaml"},
            mode="yaml",
        )
        self.hass.data["lovelace"] = SimpleNamespace(
            dashboards={
                None: self.default,
                "house-plan": self.plan,
                "from-file": self.file,
            },
            resources=Resources([]),
            resource_mode="storage",
        )
        self.entries = DashboardEntries(self.hass)
        # A page of Home Assistant that is no dashboard has a panel too.
        self.hass.data[PANELS_KEY]["energy"] = True

    def call(self, tool: Any, **arguments: Any) -> Any:
        made = tool()
        context = SimpleNamespace(context=Context(user_id=self.user_id))
        return asyncio.run(
            made.async_call(self.hass, ToolInput(made.name, arguments), context)
        )

    def apply(self, tool: Any, **arguments: Any) -> Any:
        dry = self.call(tool, **arguments)
        self.assertFalse(dry.error, dry.data)
        return self.call(tool, **arguments, change_code=dry.data["change_code"])

    def dashboards(self) -> dict[Any, Any]:
        found: dict[Any, Any] = self.hass.data["lovelace"].dashboards
        return found

    def record_files(self) -> list[Path]:
        folder = self.folder.joinpath(*records.RECORD_FOLDER)
        return sorted(folder.glob("*.json")) if folder.is_dir() else []

    def record(self) -> dict[str, Any]:
        (path,) = self.record_files()
        content: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return content


class FrameTest(unittest.TestCase):
    """What the three tools declare."""

    def test_each_tool_writes_and_shows_its_dry_run(self) -> None:
        for tool in (CREATE, UPDATE, DELETE):
            with self.subTest(tool=tool.name):
                notes = tool.annotations
                self.assertEqual(
                    (notes.read_only, notes.destructive, notes.open_world),
                    (False, True, False),
                )
                self.assertIn(const.SHOW_TEXT, tool.description)
                self.assertEqual(tool.integration, const.DOMAIN)

    def test_each_tool_takes_the_arguments_of_its_ui_dialog(self) -> None:
        def keys(tool: Any) -> dict[str, str]:
            return {m.key: type(m).__name__ for m in tool.parameters.schema}

        self.assertEqual(
            keys(CREATE),
            {
                "dashboard": "Required",
                "title": "Required",
                "icon": "Optional",
                "require_admin": "Optional",
                "show_in_sidebar": "Optional",
                "change_code": "Optional",
            },
        )
        self.assertEqual(
            keys(UPDATE),
            {
                "dashboard": "Required",
                "title": "Optional",
                "icon": "Optional",
                "require_admin": "Optional",
                "show_in_sidebar": "Optional",
                "change_code": "Optional",
            },
        )
        self.assertEqual(
            keys(DELETE), {"dashboard": "Required", "change_code": "Optional"}
        )

    def test_update_takes_no_url_path(self) -> None:
        # Core's update command takes no URL path (components/lovelace/const.py).
        self.assertNotIn("url_path", {m.key for m in UPDATE.parameters.schema})


class CreateTest(SettingsCase):
    """A new dashboard."""

    ARGUMENTS: ClassVar[dict[str, Any]] = {
        "dashboard": "kitchen-tablet",
        "title": "Kitchen",
    }

    def test_dry_run_shows_the_settings_with_defaults_and_changes_nothing(
        self,
    ) -> None:
        result = self.call(CREATE, **self.ARGUMENTS)
        self.assertFalse(result.error, result.data)
        self.assertIs(result.data["dry_run"], True)
        self.assertIsNone(result.data["now"])
        self.assertEqual(
            result.data["new"],
            {
                "url_path": "kitchen-tablet",
                "title": "Kitchen",
                "require_admin": False,
                "show_in_sidebar": True,
                "mode": "storage",
            },
        )
        self.assertRegex(result.data["change_code"], r"^[0-9a-f]{16}$")
        self.assertTrue(result.data["next"].startswith(const.SHOW_TEXT))
        self.assertNotIn("kitchen-tablet", self.dashboards())
        self.assertEqual(self.record_files(), [])

    def test_change_makes_the_dashboard_with_no_configuration(self) -> None:
        result = self.apply(
            CREATE, **self.ARGUMENTS, icon="mdi:tablet", require_admin=True
        )
        self.assertFalse(result.error, result.data)
        self.assertIs(result.data["done"], True)
        self.assertIs(result.data["generated"], True)
        made = self.dashboards()["kitchen-tablet"]
        self.assertEqual(made.config["id"], "kitchen_tablet")
        self.assertIsNone(made.stored)
        self.assertEqual(
            result.data["settings"],
            {
                "url_path": "kitchen-tablet",
                "title": "Kitchen",
                "icon": "mdi:tablet",
                "require_admin": True,
                "show_in_sidebar": True,
                "mode": "storage",
            },
        )
        self.assertIn("config_tools__save_dashboard", result.data["next"])

    def test_record_holds_no_settings_before_and_the_new_ones_after(self) -> None:
        result = self.apply(CREATE, **self.ARGUMENTS)
        content = self.record()
        self.assertEqual(result.data["record"], str(self.record_files()[0]))
        self.assertIn("-dashboard_settings-kitchen-tablet.json", result.data["record"])
        self.assertEqual(
            (content["kind"], content["id"], content["tool"], content["user_id"]),
            (
                "dashboard_settings",
                "kitchen-tablet",
                "config_tools__create_dashboard",
                "user-1",
            ),
        )
        self.assertIsNone(content["before"])
        self.assertEqual(content["after"]["title"], "Kitchen")

    def test_code_fits_one_creation_only(self) -> None:
        code = self.call(CREATE, **self.ARGUMENTS).data["change_code"]
        self.assertFalse(self.call(CREATE, **self.ARGUMENTS, change_code=code).error)
        again = self.call(CREATE, **self.ARGUMENTS, change_code=code)
        self.assertTrue(again.error)
        self.assertIn("already", again.data["error"])
        self.assertEqual(len(self.record_files()), 1)

    def test_url_path_that_a_panel_has_is_refused(self) -> None:
        for url_path in ("house-plan", "energy"):
            with self.subTest(url_path=url_path):
                result = self.call(CREATE, dashboard=url_path, title="T")
                self.assertTrue(result.error)
                self.assertIn(url_path, result.data["error"])

    def test_url_path_that_the_ui_dialog_refuses_is_refused(self) -> None:
        result = self.call(CREATE, dashboard="kitchen", title="Kitchen")
        self.assertTrue(result.error)
        self.assertIn("URL path 'kitchen' does not fit", result.data["error"])

    def test_icon_that_the_command_schema_refuses_is_refused(self) -> None:
        result = self.call(CREATE, **self.ARGUMENTS, icon="tablet")
        self.assertTrue(result.error)
        self.assertIn("Home Assistant refuses the settings", result.data["error"])
        self.assertIn("prefix:name", result.data["error"])

    def test_blank_title_is_refused(self) -> None:
        result = self.call(CREATE, dashboard="kitchen-tablet", title="  ")
        self.assertTrue(result.error)
        self.assertIn("title", result.data["error"])

    def test_wrong_code_changes_nothing_and_writes_no_record(self) -> None:
        result = self.call(CREATE, **self.ARGUMENTS, change_code="0" * 16)
        self.assertTrue(result.error)
        self.assertIn("not the code of this change", result.data["error"])
        self.assertNotIn("kitchen-tablet", self.dashboards())
        self.assertEqual(self.record_files(), [])

    def test_user_who_is_no_administrator_gets_the_refusal(self) -> None:
        code = self.call(CREATE, **self.ARGUMENTS).data["change_code"]
        self.user_id = "user-2"
        result = self.call(CREATE, **self.ARGUMENTS, change_code=code)
        self.assertTrue(result.error)
        self.assertIn(
            "refused the command lovelace/dashboards/create", result.data["error"]
        )
        self.assertNotIn("kitchen-tablet", self.dashboards())
        self.assertEqual(self.record_files(), [])

    def test_record_that_does_not_reach_the_disk_stops_the_creation(self) -> None:
        code = self.call(CREATE, **self.ARGUMENTS).data["change_code"]
        with mock.patch.object(dashboards, "write_record", side_effect=FAILED_RECORD):
            result = self.call(CREATE, **self.ARGUMENTS, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("does not read back", result.data["error"])
        self.assertNotIn("kitchen-tablet", self.dashboards())

    def test_create_with_no_answer_keeps_its_record(self) -> None:
        # Finding C3: core's handler goes on after the tool's wait ends.
        code = self.call(CREATE, **self.ARGUMENTS).data["change_code"]
        self.entries.silent = "create"
        commands.TIMEOUT = 0.05
        self.addCleanup(setattr, commands, "TIMEOUT", 30)
        result = self.call(CREATE, **self.ARGUMENTS, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("no clear result", result.data["error"])
        self.assertIn("list the dashboards", result.data["error"])
        self.assertIn("kitchen-tablet", self.dashboards())
        self.assertEqual(len(self.record_files()), 1)

    def test_core_error_after_the_schema_keeps_the_record(self) -> None:
        code = self.call(CREATE, **self.ARGUMENTS).data["change_code"]
        self.entries.create_fault = "This url is already in use"
        result = self.call(CREATE, **self.ARGUMENTS, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("no clear result", result.data["error"])
        self.assertEqual(len(self.record_files()), 1)

    def test_instance_with_no_dashboard_data_gives_an_error_of_the_tool(self) -> None:
        del self.hass.data["lovelace"]
        result = self.call(CREATE, **self.ARGUMENTS)
        self.assertTrue(result.error)
        self.assertIn("lovelace is not loaded", result.data["error"])

    def test_instance_with_no_command_gives_an_error_of_the_tool(self) -> None:
        # Core registers no dashboard command in its recovery mode.
        del self.hass.data["websocket_api"]["lovelace/dashboards/create"]
        result = self.call(CREATE, **self.ARGUMENTS)
        self.assertTrue(result.error)
        self.assertIn("no command lovelace/dashboards/create", result.data["error"])


class UpdateTest(SettingsCase):
    """A change to an existing dashboard's settings."""

    def test_dry_run_shows_the_settings_now_and_after_and_changes_nothing(
        self,
    ) -> None:
        result = self.call(
            UPDATE, dashboard="house-plan", title="Plan", show_in_sidebar=False
        )
        self.assertFalse(result.error, result.data)
        self.assertEqual(result.data["now"], SETTINGS)
        self.assertEqual(
            result.data["new"], {**SETTINGS, "title": "Plan", "show_in_sidebar": False}
        )
        self.assertTrue(result.data["next"].startswith(const.SHOW_TEXT))
        self.assertEqual(self.plan.config, ENTRY)
        self.assertEqual(self.record_files(), [])

    def test_change_sets_the_given_settings_and_keeps_the_others(self) -> None:
        result = self.apply(UPDATE, dashboard="house-plan", require_admin=True)
        self.assertFalse(result.error, result.data)
        self.assertIs(result.data["done"], True)
        self.assertEqual(self.plan.config, {**ENTRY, "require_admin": True})
        self.assertEqual(result.data["settings"], {**SETTINGS, "require_admin": True})
        self.assertEqual(self.plan.stored, HOME)
        content = self.record()
        self.assertEqual(content["kind"], "dashboard_settings")
        self.assertEqual(content["before"], ENTRY)
        self.assertEqual(content["after"], {**ENTRY, "require_admin": True})

    def test_empty_icon_removes_the_icon(self) -> None:
        result = self.apply(UPDATE, dashboard="house-plan", icon="")
        self.assertFalse(result.error, result.data)
        self.assertNotIn("icon", self.plan.config)
        self.assertNotIn("icon", result.data["settings"])

    def test_call_with_no_setting_is_refused(self) -> None:
        result = self.call(UPDATE, dashboard="house-plan")
        self.assertTrue(result.error)
        self.assertIn("at least one setting", result.data["error"])

    def test_dashboard_with_no_settings_that_the_ui_edits_is_refused(self) -> None:
        for name, wanted in (
            ("from-file", "a YAML file holds it"),
            ("lovelace", "Home Assistant holds"),
            ("no-such", "No dashboard has the URL path"),
        ):
            with self.subTest(name=name):
                result = self.call(UPDATE, dashboard=name, title="T")
                self.assertTrue(result.error)
                self.assertIn(wanted, result.data["error"])

    def test_code_is_refused_after_a_change_in_the_ui(self) -> None:
        code = self.call(UPDATE, dashboard="house-plan", title="Plan").data[
            "change_code"
        ]
        self.plan.config = {**ENTRY, "icon": "mdi:home"}
        result = self.call(
            UPDATE, dashboard="house-plan", title="Plan", change_code=code
        )
        self.assertTrue(result.error)
        self.assertIn("not the code of this change", result.data["error"])
        self.assertEqual(self.plan.config["title"], "House plan")

    def test_ui_change_during_the_record_write_stops_the_change(self) -> None:
        # Finding C1, for a dashboard's settings.
        code = self.call(UPDATE, dashboard="house-plan", title="Plan").data[
            "change_code"
        ]
        self.hass.after_executor["write_record"] = lambda: setattr(
            self.plan, "config", {**ENTRY, "icon": "mdi:home"}
        )
        result = self.call(
            UPDATE, dashboard="house-plan", title="Plan", change_code=code
        )
        self.assertTrue(result.error)
        self.assertIn("changed while", result.data["error"])
        self.assertEqual(self.plan.config["title"], "House plan")
        self.assertEqual(self.record_files(), [])

    def test_icon_that_the_command_schema_refuses_is_refused(self) -> None:
        result = self.call(UPDATE, dashboard="house-plan", icon="home")
        self.assertTrue(result.error)
        self.assertIn("Home Assistant refuses the settings", result.data["error"])

    def test_change_runs_under_the_dashboard_lock(self) -> None:
        held: list[bool] = []
        self.hass.after_executor["write_record"] = lambda: held.append(
            self.hass.data[const.DOMAIN]["dashboard_lock"].locked()
        )
        self.apply(UPDATE, dashboard="house-plan", title="Plan")
        self.assertEqual(held, [True])

    def test_record_that_does_not_reach_the_disk_stops_the_change(self) -> None:
        arguments = {"dashboard": "house-plan", "title": "Plan"}
        code = self.call(UPDATE, **arguments).data["change_code"]
        with mock.patch.object(dashboards, "write_record", side_effect=FAILED_RECORD):
            result = self.call(UPDATE, **arguments, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("does not read back", result.data["error"])
        self.assertEqual(self.plan.config, ENTRY)


class DeleteTest(SettingsCase):
    """A dashboard's removal, with its configuration."""

    def test_dry_run_shows_the_settings_and_the_outline_and_changes_nothing(
        self,
    ) -> None:
        result = self.call(DELETE, dashboard="house-plan")
        self.assertFalse(result.error, result.data)
        self.assertEqual(result.data["settings"], SETTINGS)
        self.assertIs(result.data["generated"], False)
        self.assertEqual(result.data["views"][0]["pointer"], "/views/0")
        self.assertTrue(result.data["next"].startswith(const.SHOW_TEXT))
        self.assertIn("house-plan", self.dashboards())
        self.assertEqual(self.record_files(), [])

    def test_delete_removes_the_dashboard_and_the_record_keeps_both_parts(
        self,
    ) -> None:
        result = self.apply(DELETE, dashboard="house-plan")
        self.assertFalse(result.error, result.data)
        self.assertIs(result.data["done"], True)
        self.assertNotIn("house-plan", self.dashboards())
        self.assertNotIn("house-plan", self.hass.data[PANELS_KEY])
        self.assertIsNone(self.plan.stored)
        content = self.record()
        self.assertEqual(content["kind"], "dashboard")
        self.assertEqual(content["before"], {"settings": ENTRY, "config": HOME})
        self.assertIsNone(content["after"])
        self.assertIn("-dashboard-house-plan.json", result.data["record"])

    def test_generated_dashboard_has_no_configuration_in_its_record(self) -> None:
        self.plan.stored = None
        result = self.apply(DELETE, dashboard="house-plan")
        self.assertFalse(result.error, result.data)
        self.assertEqual(self.record()["before"], {"settings": ENTRY, "config": None})

    def test_default_dashboard_is_refused_with_and_with_no_entry(self) -> None:
        result = self.call(DELETE, dashboard="lovelace")
        self.assertTrue(result.error)
        self.assertIn("default dashboard", result.data["error"])
        own = Dashboard(
            copy.deepcopy(HOME), {**ENTRY, "id": "lovelace", "url_path": "lovelace"}
        )
        self.dashboards()["lovelace"] = own
        result = self.call(DELETE, dashboard="lovelace")
        self.assertTrue(result.error)
        self.assertIn("default dashboard", result.data["error"])
        self.assertIn("lovelace", self.dashboards())

    def test_dashboard_of_a_yaml_file_is_refused(self) -> None:
        result = self.call(DELETE, dashboard="from-file")
        self.assertTrue(result.error)
        self.assertIn("a YAML file holds it", result.data["error"])

    def test_code_is_refused_after_a_save_in_the_ui(self) -> None:
        code = self.call(DELETE, dashboard="house-plan").data["change_code"]
        self.plan.stored = {**HOME, "title": "Saved in the UI"}
        result = self.call(DELETE, dashboard="house-plan", change_code=code)
        self.assertTrue(result.error)
        self.assertIn("not the code of this removal", result.data["error"])
        self.assertIn("house-plan", self.dashboards())

    def test_ui_save_during_the_record_write_stops_the_delete(self) -> None:
        code = self.call(DELETE, dashboard="house-plan").data["change_code"]
        self.hass.after_executor["write_record"] = lambda: setattr(
            self.plan, "stored", {**HOME, "title": "Saved in the UI"}
        )
        result = self.call(DELETE, dashboard="house-plan", change_code=code)
        self.assertTrue(result.error)
        self.assertIn("changed while", result.data["error"])
        self.assertIn("house-plan", self.dashboards())
        self.assertEqual(self.record_files(), [])

    def test_user_who_is_no_administrator_gets_the_refusal(self) -> None:
        code = self.call(DELETE, dashboard="house-plan").data["change_code"]
        self.user_id = "user-2"
        result = self.call(DELETE, dashboard="house-plan", change_code=code)
        self.assertTrue(result.error)
        self.assertIn(
            "refused the command lovelace/dashboards/delete", result.data["error"]
        )
        self.assertIn("house-plan", self.dashboards())
        self.assertEqual(self.record_files(), [])

    def test_dry_run_warns_when_the_creation_tool_cannot_make_it_again(self) -> None:
        # Onboarding makes the dashboard map, whose URL path has no hyphen.
        entry = {**ENTRY, "id": "map", "url_path": "map", "title": "Map"}
        self.dashboards()["map"] = Dashboard(None, dict(entry))
        self.hass.data[PANELS_KEY]["map"] = True
        warned = self.call(DELETE, dashboard="map")
        self.assertFalse(warned.error, warned.data)
        (warning,) = warned.data["warnings"]
        self.assertIn("config_tools__create_dashboard", warning)
        self.assertIn("'map'", warning)
        plain = self.call(DELETE, dashboard="house-plan")
        self.assertEqual(plain.data["warnings"], [])

    def test_description_names_the_url_path_that_cannot_come_back(self) -> None:
        self.assertIn("hyphen", DELETE.description)

    def test_configuration_that_does_not_load_is_refused_in_the_dry_run(self) -> None:
        async def broken(force: bool) -> Any:
            raise HomeAssistantError("the storage file does not parse")

        self.plan.async_load = broken  # type: ignore[method-assign]
        result = self.call(DELETE, dashboard="house-plan")
        self.assertTrue(result.error)
        self.assertIn("cannot load the dashboard", result.data["error"])
        self.assertIn("does not parse", result.data["error"])

    def test_code_is_refused_after_a_settings_change(self) -> None:
        code = self.call(DELETE, dashboard="house-plan").data["change_code"]
        self.plan.config = {**ENTRY, "title": "Changed in the UI"}
        result = self.call(DELETE, dashboard="house-plan", change_code=code)
        self.assertTrue(result.error)
        self.assertIn("not the code of this removal", result.data["error"])
        self.assertIn("house-plan", self.dashboards())

    def test_record_that_does_not_reach_the_disk_stops_the_delete(self) -> None:
        code = self.call(DELETE, dashboard="house-plan").data["change_code"]
        with mock.patch.object(dashboards, "write_record", side_effect=FAILED_RECORD):
            result = self.call(DELETE, dashboard="house-plan", change_code=code)
        self.assertTrue(result.error)
        self.assertIn("does not read back", result.data["error"])
        self.assertIn("house-plan", self.dashboards())
        self.assertEqual(self.plan.stored, HOME)


if __name__ == "__main__":
    unittest.main()
