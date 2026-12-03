"""The settings of a dashboard, with no Home Assistant: the checks and the commands."""

from __future__ import annotations

import unittest

from support import load

settings = load("dashboard_settings")

ENTRY = {
    "id": "house_plan",
    "url_path": "house-plan",
    "title": "House plan",
    "icon": "mdi:floor-plan",
    "show_in_sidebar": True,
    "require_admin": False,
    "mode": "storage",
}


class UrlPathTest(unittest.TestCase):
    """The URL path of a new dashboard."""

    def test_url_path_with_a_hyphen_between_two_runs_passes(self) -> None:
        for url_path in ("house-plan", "a-b", "Kitchen_Tablet-2", "x-y-z", "a--b"):
            with self.subTest(url_path=url_path):
                self.assertEqual(settings.check_url_path(url_path), url_path)

    def test_url_path_that_the_ui_dialog_refuses_is_refused(self) -> None:
        # Core refuses a URL path with no hyphen, and the UI's dialog also refuses
        # another character and a hyphen at either end.
        for url_path in (
            "",
            "lovelace",
            "house",
            "-house",
            "house-",
            "house plan-x",
            "house/plan-x",
            "house.plan-x",
            "häuser-plan",
            "--house",
            "house--",
            "---",
            "-",
        ):
            with (
                self.subTest(url_path=url_path),
                self.assertRaises(settings.SettingRefused) as caught,
            ):
                settings.check_url_path(url_path)
            self.assertIn("URL path", str(caught.exception))


class RemakeWarningTest(unittest.TestCase):
    """The warning before a delete that the creation tool cannot undo."""

    def test_url_path_that_a_creation_takes_gives_no_warning(self) -> None:
        self.assertIsNone(settings.remake_warning("house-plan"))

    def test_url_path_with_no_hyphen_gets_a_warning(self) -> None:
        # Onboarding makes the dashboard map with allow_single_word
        # (components/lovelace/__init__.py lines 293 to 312).
        warning = settings.remake_warning("map")
        assert warning is not None
        self.assertIn("config_tools__create_dashboard", warning)
        self.assertIn("'map'", warning)


class CreateFieldsTest(unittest.TestCase):
    """The command fields for a new dashboard."""

    def test_fields_hold_the_url_path_the_given_settings_and_the_mode(self) -> None:
        fields = settings.create_fields(
            "house-plan",
            {"title": "House plan", "icon": "mdi:floor-plan", "require_admin": True},
        )
        self.assertEqual(
            fields,
            {
                "url_path": "house-plan",
                "title": "House plan",
                "icon": "mdi:floor-plan",
                "require_admin": True,
                "mode": "storage",
            },
        )

    def test_empty_icon_sends_no_icon_as_the_ui_dialog_does(self) -> None:
        fields = settings.create_fields("house-plan", {"title": "Plan", "icon": ""})
        self.assertNotIn("icon", fields)

    def test_new_dashboard_needs_a_title_with_a_character(self) -> None:
        for given in ({}, {"title": ""}, {"title": "   "}):
            with (
                self.subTest(given=given),
                self.assertRaises(settings.SettingRefused) as caught,
            ):
                settings.create_fields("house-plan", given)
            self.assertIn("title", str(caught.exception))

    def test_wrong_url_path_is_refused_before_the_title(self) -> None:
        with self.assertRaises(settings.SettingRefused) as caught:
            settings.create_fields("house", {})
        self.assertIn("URL path", str(caught.exception))


class UpdateFieldsTest(unittest.TestCase):
    """The command fields for a change to a dashboard's settings."""

    def test_fields_are_the_given_settings(self) -> None:
        self.assertEqual(
            settings.update_fields({"title": "New", "show_in_sidebar": False}),
            {"title": "New", "show_in_sidebar": False},
        )

    def test_empty_icon_sends_the_icon_none_which_removes_it(self) -> None:
        self.assertEqual(settings.update_fields({"icon": ""}), {"icon": None})

    def test_call_with_no_setting_is_refused(self) -> None:
        with self.assertRaises(settings.SettingRefused) as caught:
            settings.update_fields({})
        self.assertIn("at least one setting", str(caught.exception))

    def test_blank_title_is_refused(self) -> None:
        with self.assertRaises(settings.SettingRefused):
            settings.update_fields({"title": " "})


class UpdatedTest(unittest.TestCase):
    """A dashboard's entry after a change, as core makes it."""

    def test_given_fields_replace_their_settings_and_the_rest_stays(self) -> None:
        after = settings.updated(ENTRY, {"title": "Plan", "require_admin": True})
        self.assertEqual(after, {**ENTRY, "title": "Plan", "require_admin": True})
        self.assertEqual(ENTRY["title"], "House plan")

    def test_icon_none_removes_the_icon(self) -> None:
        after = settings.updated(ENTRY, {"icon": None})
        self.assertNotIn("icon", after)
        self.assertEqual(after["title"], "House plan")


class SettingsOfTest(unittest.TestCase):
    """What a tool shows of a dashboard's entry."""

    def test_settings_have_the_dialog_order_and_no_id(self) -> None:
        shown = settings.settings_of({**ENTRY, "extra": 1})
        self.assertEqual(
            list(shown),
            ["url_path", "title", "icon", "require_admin", "show_in_sidebar", "mode"],
        )
        self.assertNotIn("id", shown)

    def test_setting_that_the_entry_lacks_is_not_shown(self) -> None:
        entry = {key: value for key, value in ENTRY.items() if key != "icon"}
        self.assertNotIn("icon", settings.settings_of(entry))

    def test_no_entry_gives_none(self) -> None:
        self.assertIsNone(settings.settings_of(None))


class CommandTest(unittest.TestCase):
    """The UI's four commands for its dashboard list."""

    def test_each_command_has_the_type_and_names_its_dashboard(self) -> None:
        self.assertEqual(settings.command("list"), {"type": "lovelace/dashboards/list"})
        self.assertEqual(
            settings.command("create", fields={"url_path": "a-b"}),
            {"type": "lovelace/dashboards/create", "url_path": "a-b"},
        )
        self.assertEqual(
            settings.command("update", "a_b", {"title": "T"}),
            {"type": "lovelace/dashboards/update", "dashboard_id": "a_b", "title": "T"},
        )
        self.assertEqual(
            settings.command("delete", "a_b"),
            {"type": "lovelace/dashboards/delete", "dashboard_id": "a_b"},
        )

    def test_entry_is_found_by_its_url_path(self) -> None:
        other = {**ENTRY, "id": "other", "url_path": "other-plan"}
        self.assertIs(settings.find_entry([other, ENTRY], "house-plan"), ENTRY)
        self.assertIsNone(settings.find_entry([other], "house-plan"))


if __name__ == "__main__":
    unittest.main()
