"""The app options tool, against a stand-in for core's command supervisor/api.

The stand-in answers supervisor/api as components/hassio/websocket_api.py of core
2026.12.2 does: an administrator only, and the Supervisor's `data`, or an error with the
code unknown_error and the Supervisor's message. It serves the Supervisor's app
endpoints that the developer documents give in docs/api/supervisor/endpoints.md, with
the forms of supervisor/api/apps.py of Supervisor 2026.11.1: `info` holds `options`,
`options/validate` takes the options themselves and answers with `valid`, `message`
and `pwned`, and `options` takes `{"options": ...}`.
"""

from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
import re
import sys
import tempfile
import types
from types import SimpleNamespace
from typing import Any
import unittest

from support import WEBSOCKET_KEY, Context, Hass, Invalid, ToolInput, load

const = load("const")
app_tools = load("app_tools")

TOOL = app_tools.AppOptionsTool
SLUG = "example_app"
SECRET = "example-pass-1"
OPTIONS: dict[str, Any] = {
    "login": "example_user",
    "password": SECRET,
    "port": 1883,
    "wake_words": ["ok example"],
    "users": [{"username": "ann", "password": "example-pass-2"}],
}
ENDPOINT = re.compile(r"^/addons/([^/]+)/(info|options/validate|options|restart)$")


def _install(name: str, **values: Any) -> types.ModuleType:
    parent, _, child = name.rpartition(".")
    module = sys.modules.setdefault(name, types.ModuleType(name))
    if parent:
        setattr(_install(parent), child, module)
    for key, value in values.items():
        setattr(module, key, value)
    return module


class AppCase(unittest.TestCase):
    """A stand-in with the Supervisor and one installed app."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.hass = Hass(self.folder)
        self.hass.config.components = {"hassio"}
        self.llm_context = SimpleNamespace(context=Context(user_id="user-1"))
        self.app: dict[str, Any] = {
            "name": "Example App",
            "slug": SLUG,
            "state": "started",
            "version": "1.2.0",
            "options": copy.deepcopy(OPTIONS),
            "schema": [{"name": "port", "type": "integer", "required": True}],
            "boot": "auto",
            "boot_config": "auto",
            "auto_update": False,
            "watchdog": True,
            "ingress": True,
            "ingress_panel": True,
        }
        self.sent: list[dict[str, Any]] = []
        self.validated: list[Any] = []
        self.saved: list[Any] = []
        self.restarts: list[str] = []
        self.restart_fault: str | None = None
        self.hass.data.setdefault(WEBSOCKET_KEY, {})["supervisor/api"] = (
            self._api,
            self._check,
        )
        _install(
            "homeassistant.components.system_log.llm",
            _mask_secrets=lambda line: line,
        )

    def _check(self, message: dict[str, Any]) -> dict[str, Any]:
        allowed = {"id", "type", "endpoint", "method", "data", "params", "timeout"}
        extra = sorted(set(message) - allowed)
        if extra:
            raise Invalid(f"extra keys not allowed @ data['{extra[0]}']")
        self.sent.append(copy.deepcopy(message))
        return message

    def _validate(self, data: dict[str, Any]) -> dict[str, Any]:
        self.validated.append(copy.deepcopy(data))
        if not isinstance(data.get("port"), int):
            return {
                "valid": False,
                "message": "expected int for dictionary value @ data['port']. "
                f"Got {data.get('port')!r}",
                "pwned": None,
            }
        if data.get("password") == "bad-pass-1":
            return {
                "valid": False,
                "message": "length of value must be at least 12 for "
                "dictionary value @ data['password']. Got 'bad-pass-1'",
                "pwned": None,
            }
        return {"valid": True, "message": "", "pwned": False}

    def _api(self, hass: Any, connection: Any, message: dict[str, Any]) -> None:
        number = message["id"]
        if not connection.user.is_admin:
            connection.send_error(number, "unauthorized", "Unauthorized")
            return
        found = ENDPOINT.match(message["endpoint"])
        assert found is not None, message["endpoint"]
        slug, action = found.groups()
        if slug != SLUG:
            connection.send_error(number, "unknown_error", f"App {slug} does not exist")
            return
        expected = "get" if action == "info" else "post"
        assert message["method"] == expected, message
        data = message.get("data", {})
        if action == "info":
            connection.send_result(number, copy.deepcopy(self.app))
        elif action == "options/validate":
            connection.send_result(number, self._validate(data))
        elif action == "options":
            self.saved.append(copy.deepcopy(data))
            for key, value in data.items():
                self.app[key] = copy.deepcopy(value)
            connection.send_result(number, {})
        elif self.restart_fault is not None:
            connection.send_error(number, "unknown_error", self.restart_fault)
        else:
            self.restarts.append(slug)
            self.app["state"] = "started"
            connection.send_result(number, {})

    def call(self, **arguments: Any) -> Any:
        tool = TOOL()
        tool_input = ToolInput(tool.name, {"app": SLUG, **arguments})
        return asyncio.run(tool.async_call(self.hass, tool_input, self.llm_context))

    def change(self, **arguments: Any) -> Any:
        """Make the dry run, then the change with its code."""
        planned = self.call(**arguments)
        self.assertFalse(planned.error, planned.data)
        return self.call(**arguments, change_code=planned.data["change_code"])

    def endpoints(self) -> list[tuple[str, str]]:
        return [(message["endpoint"], message["method"]) for message in self.sent]


class FrameTest(unittest.TestCase):
    def test_tool_writes_and_asks_to_show_its_dry_run(self) -> None:
        tool = TOOL()
        self.assertEqual(tool.name, "config_tools__app_options")
        self.assertEqual(tool.integration, const.DOMAIN)
        self.assertIs(tool.annotations.read_only, False)
        self.assertIn(const.SHOW_TEXT, tool.description)
        self.assertIn("***", tool.description)
        self.assertEqual([item.name for item in app_tools.app_tools()], [tool.name])


class ReadTest(AppCase):
    def test_read_gives_the_masked_options(self) -> None:
        result = self.call()
        self.assertFalse(result.error, result.data)
        self.assertEqual(self.endpoints(), [(f"/addons/{SLUG}/info", "get")])
        data = result.data
        self.assertEqual(
            (data["app"], data["name"], data["state"], data["version"]),
            (SLUG, "Example App", "started", "1.2.0"),
        )
        self.assertEqual(data["options"]["password"], "***")
        self.assertEqual(
            data["options"]["users"][0], {"username": "ann", "password": "***"}
        )
        self.assertEqual(data["options"]["port"], 1883)
        self.assertEqual(data["schema"], self.app["schema"])
        self.assertNotIn("example-pass", json.dumps(data))


class ChangeTest(AppCase):
    def test_dry_run_merges_validates_and_changes_nothing(self) -> None:
        result = self.call(options={"port": 1884})
        self.assertFalse(result.error, result.data)
        data = result.data
        self.assertIs(data["dry_run"], True)
        self.assertEqual(data["changed_keys"], ["port"])
        self.assertEqual((data["now"]["port"], data["new"]["port"]), (1883, 1884))
        self.assertEqual(data["new"]["password"], "***")
        self.assertIs(data["restart"], False)
        self.assertIn(data["change_code"], data["next"])
        self.assertIn(const.SHOW_TEXT, data["next"])
        self.assertEqual(self.validated, [{**OPTIONS, "port": 1884}])
        self.assertEqual(self.saved, [])
        self.assertNotIn("example-pass", json.dumps(data))

    def test_change_saves_the_whole_options_after_a_record(self) -> None:
        words = ["ok example", "hey example"]
        result = self.change(options={"port": 1884, "wake_words": words})
        self.assertFalse(result.error, result.data)
        new = {**OPTIONS, "port": 1884, "wake_words": words}
        self.assertEqual(self.saved, [{"options": new}])
        data = result.data
        self.assertIs(data["done"], True)
        self.assertEqual(data["changed_keys"], ["port", "wake_words"])
        self.assertEqual(data["after"]["port"], 1884)
        self.assertEqual(data["after"]["password"], "***")
        record = json.loads(Path(data["record"]).read_text(encoding="utf-8"))
        self.assertEqual(record["kind"], "app_options")
        self.assertEqual(record["id"], SLUG)
        self.assertEqual(record["before"], {"options": OPTIONS})
        self.assertEqual(record["after"], {"options": new})
        self.assertEqual(self.restarts, [])
        self.assertNotIn("example-pass", json.dumps(data))

    def test_a_masked_value_keeps_its_value_now(self) -> None:
        shown_users = [{"username": "ann", "password": "***"}]
        self.change(options={"password": "***", "users": shown_users, "port": 1885})
        self.assertEqual(self.saved, [{"options": {**OPTIONS, "port": 1885}}])

    def test_a_new_credential_replaces_the_value_now(self) -> None:
        self.change(options={"password": "new-pass-3"})
        self.assertEqual(self.saved[0]["options"]["password"], "new-pass-3")

    def test_a_mask_where_no_masked_value_is_held_is_refused(self) -> None:
        result = self.call(options={"login": "***"})
        self.assertTrue(result.error)
        self.assertIn("/login", result.data["error"])
        self.assertEqual(self.validated, [])

    def test_the_supervisor_validation_refuses_and_shows_no_value(self) -> None:
        result = self.call(options={"port": "abc"})
        self.assertTrue(result.error)
        self.assertIn("data['port']", result.data["error"])
        self.assertNotIn("abc", result.data["error"])
        result = self.call(options={"password": "bad-pass-1"})
        self.assertTrue(result.error)
        self.assertNotIn("bad-pass-1", result.data["error"])
        self.assertEqual(self.saved, [])

    def test_options_that_changed_after_the_dry_run_are_refused(self) -> None:
        planned = self.call(options={"port": 1884})
        self.app["options"]["login"] = "other_user"
        result = self.call(
            options={"port": 1884}, change_code=planned.data["change_code"]
        )
        self.assertTrue(result.error)
        self.assertIn("dry run", result.data["error"])
        self.assertEqual(self.saved, [])

    def test_no_change_is_refused(self) -> None:
        result = self.call(options={"port": 1883})
        self.assertTrue(result.error)
        self.assertEqual(self.validated, [])


class RestartTest(AppCase):
    def test_restart_after_the_change(self) -> None:
        planned = self.call(options={"port": 1884}, restart=True)
        self.assertIs(planned.data["restart"], True)
        result = self.call(
            options={"port": 1884},
            restart=True,
            change_code=planned.data["change_code"],
        )
        self.assertFalse(result.error, result.data)
        self.assertIs(result.data["restarted"], True)
        self.assertEqual(
            self.endpoints()[-3:],
            [
                (f"/addons/{SLUG}/options", "post"),
                (f"/addons/{SLUG}/info", "get"),
                (f"/addons/{SLUG}/restart", "post"),
            ],
        )

    def test_a_restart_alone_writes_no_record(self) -> None:
        result = self.change(restart=True)
        self.assertFalse(result.error, result.data)
        self.assertEqual((self.saved, self.restarts), ([], [SLUG]))
        self.assertIsNone(result.data["record"])
        self.assertEqual(self.validated, [])

    def test_a_restart_code_does_not_fit_a_call_without_restart(self) -> None:
        planned = self.call(options={"port": 1884}, restart=True)
        result = self.call(
            options={"port": 1884}, change_code=planned.data["change_code"]
        )
        self.assertTrue(result.error)
        self.assertEqual(self.saved, [])

    def test_a_failed_restart_keeps_the_change_and_says_so(self) -> None:
        self.restart_fault = "Example restart fault"
        result = self.change(options={"port": 1884}, restart=True)
        self.assertTrue(result.error)
        self.assertIn("Example restart fault", result.data["error"])
        self.assertEqual(self.saved, [{"options": {**OPTIONS, "port": 1884}}])
        self.assertIs(result.data["restarted"], False)

    def test_a_stopped_app_warns_that_a_restart_starts_it(self) -> None:
        self.app["state"] = "stopped"
        result = self.call(restart=True)
        self.assertTrue(any("stopped" in text for text in result.data["warnings"]))


class RecordTest(AppCase):
    def test_a_record_restores_the_options_from_before(self) -> None:
        changed = self.change(options={"password": "new-pass-3", "port": 1890})
        record = changed.data["record"]
        planned = self.call(restore_record=Path(record).name)
        self.assertFalse(planned.error, planned.data)
        self.assertEqual(planned.data["changed_keys"], ["password", "port"])
        self.assertNotIn("example-pass", json.dumps(planned.data))
        restored = self.call(
            restore_record=record, change_code=planned.data["change_code"]
        )
        self.assertFalse(restored.error, restored.data)
        self.assertEqual(self.app["options"], OPTIONS)

    def test_a_record_outside_the_folder_or_of_another_app_is_refused(self) -> None:
        outside = self.folder / "example-app_options-x.json"
        outside.write_text("{}", encoding="utf-8")
        folder = self.folder / "config_tools" / "records"
        folder.mkdir(parents=True)
        other = folder / "20261211T220000000000Z-app_options-other_app.json"
        content = {"kind": "app_options", "id": "other_app", "before": {"options": {}}}
        other.write_text(json.dumps(content), encoding="utf-8")
        wrong_kind = folder / "20261211T220000000000Z-device-x.json"
        wrong_kind.write_text("{}", encoding="utf-8")
        for path in (
            str(outside),
            "../example-app_options-x.json",
            other.name,
            wrong_kind.name,
            "missing-app_options-x.json",
        ):
            with self.subTest(path=path):
                result = self.call(restore_record=path)
                self.assertTrue(result.error)
        self.assertEqual(self.validated, [])


class SettingsTest(AppCase):
    """The app's boot, auto update, watchdog and sidebar settings."""

    def test_read_gives_the_settings_and_the_boot_config(self) -> None:
        data = self.call().data
        self.assertEqual(
            data["settings"],
            {
                "boot": "auto",
                "auto_update": False,
                "watchdog": True,
                "ingress_panel": True,
            },
        )
        self.assertEqual(data["boot_config"], "auto")

    def test_dry_run_of_a_setting_validates_no_options(self) -> None:
        result = self.call(settings={"boot": "manual"})
        self.assertFalse(result.error, result.data)
        data = result.data
        self.assertEqual(data["changed_settings"], ["boot"])
        self.assertEqual(data["changed_keys"], [])
        self.assertEqual(data["settings_now"]["boot"], "auto")
        self.assertEqual(data["settings_new"]["boot"], "manual")
        self.assertEqual((self.validated, self.saved), ([], []))

    def test_a_setting_change_sends_only_the_changed_settings(self) -> None:
        result = self.change(settings={"boot": "manual", "watchdog": False})
        self.assertFalse(result.error, result.data)
        self.assertEqual(self.saved, [{"boot": "manual", "watchdog": False}])
        self.assertEqual((self.app["boot"], self.app["watchdog"]), ("manual", False))
        data = result.data
        self.assertEqual(data["changed_settings"], ["boot", "watchdog"])
        self.assertEqual(data["settings_after"]["boot"], "manual")
        record = json.loads(Path(data["record"]).read_text(encoding="utf-8"))
        self.assertEqual(record["before"]["settings"]["boot"], "auto")
        self.assertEqual(record["after"]["settings"]["watchdog"], False)
        self.assertEqual(self.app["options"], OPTIONS)

    def test_options_and_settings_go_in_one_save(self) -> None:
        self.change(options={"port": 1884}, settings={"auto_update": True})
        self.assertEqual(
            self.saved,
            [{"options": {**OPTIONS, "port": 1884}, "auto_update": True}],
        )

    def test_a_record_restores_the_settings_from_before(self) -> None:
        changed = self.change(settings={"boot": "manual"})
        restored = self.change(restore_record=changed.data["record"])
        self.assertFalse(restored.error, restored.data)
        self.assertEqual(self.app["boot"], "auto")
        self.assertEqual(self.app["options"], OPTIONS)

    def test_settings_that_changed_after_the_dry_run_are_refused(self) -> None:
        planned = self.call(settings={"boot": "manual"})
        self.app["watchdog"] = False
        result = self.call(
            settings={"boot": "manual"}, change_code=planned.data["change_code"]
        )
        self.assertTrue(result.error)
        self.assertEqual(self.saved, [])

    def test_refusals(self) -> None:
        for arguments in (
            {"settings": {}},
            {"settings": {"network": {}}},
            {"settings": {"boot": "sometimes"}},
            {"settings": {"watchdog": "yes"}},
            {"settings": {"boot": "manual"}, "restore_record": "x-app_options-x.json"},
        ):
            with self.subTest(arguments=arguments):
                self.assertTrue(self.call(**arguments).error)
        self.assertEqual(self.sent, [])
        self.app["ingress"] = False
        self.app["ingress_panel"] = None
        result = self.call(settings={"ingress_panel": True})
        self.assertTrue(result.error)
        self.assertIn("ingress", result.data["error"])
        self.app["boot"] = "manual"
        self.app["boot_config"] = "manual_only"
        result = self.call(settings={"boot": "auto"})
        self.assertTrue(result.error)
        self.assertIn("manual_only", result.data["error"])
        self.assertEqual(self.saved, [])

    def test_no_change_of_a_setting_is_refused(self) -> None:
        result = self.call(settings={"boot": "auto"})
        self.assertTrue(result.error)

    def test_description_names_the_settings(self) -> None:
        tool = TOOL()
        for word in ("boot", "auto_update", "watchdog", "ingress_panel"):
            self.assertIn(word, tool.description)


class RefusalTest(AppCase):
    def test_refusals(self) -> None:
        for arguments in (
            {"app": "../core"},
            {"app": "self"},
            {"options": {}},
            {"options": {"port": 1884}, "restore_record": "x-app_options-x.json"},
            {"change_code": "0123456789abcdef"},
        ):
            with self.subTest(arguments=arguments):
                self.assertTrue(self.call(**arguments).error)
        self.assertEqual(self.sent, [])

    def test_an_unknown_app_gives_the_supervisor_reason(self) -> None:
        result = self.call(app="no_such_app")
        self.assertTrue(result.error)
        self.assertIn("App no_such_app does not exist", result.data["error"])

    def test_no_supervisor_and_no_administrator(self) -> None:
        self.llm_context = SimpleNamespace(context=Context(user_id="user-2"))
        result = self.call()
        self.assertTrue(result.error)
        self.assertIn("supervisor/api", result.data["error"])
        self.hass.config.components = set()
        self.assertTrue(self.call().error)


if __name__ == "__main__":
    unittest.main()
