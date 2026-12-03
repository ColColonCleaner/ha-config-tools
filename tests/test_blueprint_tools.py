"""The two tools for the blueprint files: save and delete.

The stand-in for Home Assistant holds the blueprint folders of two domains, and it
lists the entities that use each blueprint.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any
import unittest
from unittest import mock

from support import (
    BlueprintException,
    BlueprintFolder,
    Context,
    Hass,
    HomeAssistantError,
    ToolInput,
    load,
)

const = load("const")
records = load("records")
blueprints = load("blueprints")
blueprint_tools = load("blueprint_tools")

SAVE = blueprint_tools.SaveBlueprintTool
DELETE = blueprint_tools.DeleteBlueprintTool
PATH = "mine/motion.yaml"
USER = "automation.hall_motion"
TEXT = """\
# A comment, which a save does not keep.
blueprint:
  name: Motion light
  domain: automation
  input:
    sensor:
      name: Sensor
    light:
      name: Light
triggers:
- trigger: state
  entity_id: !input sensor
  to: 'on'
actions:
- action: light.turn_on
  target:
    entity_id: !input light
mode: single
"""
CHANGED = TEXT.replace("mode: single", "mode: parallel")
# The text that Home Assistant's own save writes for CHANGED: its YAML with no comment.
WRITTEN = CHANGED.split("\n", 1)[1]


class BlueprintCase(unittest.TestCase):
    """A stand-in with an automation blueprint that one automation uses."""

    user_id: str | None = "user-1"

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.hass = Hass(self.folder)
        self.automations = BlueprintFolder(self.hass, "automation")
        BlueprintFolder(self.hass, "script")
        self.file = self.folder / "blueprints" / "automation" / "mine" / "motion.yaml"
        self.file.parent.mkdir(parents=True)
        self.file.write_text(TEXT, encoding="utf-8", newline="\n")
        self.hass.blueprint_users[("automation", PATH)] = [USER]
        self.hass.state_values[USER] = "on"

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

    def record_files(self) -> list[Path]:
        folder = self.folder.joinpath(*records.RECORD_FOLDER)
        return sorted(folder.glob("*.json")) if folder.is_dir() else []

    def record(self) -> dict[str, Any]:
        (path,) = self.record_files()
        content: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return content

    def reloads(self) -> list[tuple[str, dict[str, Any], bool]]:
        return [
            (domain, data, blocking)
            for domain, action, data, blocking, _context in self.hass.action_calls
            if action == "reload"
        ]


def _marker(tool: Any, key: str) -> Any:
    return next(marker for marker in tool.parameters.schema if marker.key == key)


class FrameTest(unittest.TestCase):
    """What the two tools declare."""

    def test_two_tools_write_and_show_their_dry_run(self) -> None:
        self.assertEqual(
            [tool.name for tool in blueprint_tools.blueprint_tools()],
            ["config_tools__save_blueprint", "config_tools__delete_blueprint"],
        )
        for tool in (SAVE, DELETE):
            with self.subTest(tool=tool.name):
                notes = tool.annotations
                self.assertEqual(
                    (notes.read_only, notes.destructive, notes.open_world),
                    (False, True, False),
                )
                self.assertIn(const.SHOW_TEXT, tool.description)
                self.assertEqual(tool.integration, const.DOMAIN)

    def test_save_takes_the_blueprint_as_yaml_text(self) -> None:
        keys = {m.key: type(m).__name__ for m in SAVE.parameters.schema}
        self.assertEqual(
            keys,
            {
                "domain": "Required",
                "path": "Required",
                "yaml": "Required",
                "change_code": "Optional",
            },
        )
        self.assertIs(SAVE.parameters.schema[_marker(SAVE, "yaml")], str)
        keys = {m.key: type(m).__name__ for m in DELETE.parameters.schema}
        self.assertEqual(
            keys,
            {"domain": "Required", "path": "Required", "change_code": "Optional"},
        )

    def test_save_says_what_happens_to_each_entity_that_uses_it(self) -> None:
        self.assertIn("reloads", SAVE.description)
        self.assertIn("runs the new version", SAVE.description)


class SaveTest(BlueprintCase):
    """A change to a blueprint file, and a new one."""

    def test_dry_run_shows_both_texts_and_each_user_and_changes_nothing(self) -> None:
        result = self.call(SAVE, domain="automation", path=PATH, yaml=CHANGED)
        self.assertFalse(result.error, result.data)
        self.assertIs(result.data["dry_run"], True)
        self.assertEqual(result.data["now"], TEXT)
        self.assertEqual(result.data["new"], WRITTEN)
        self.assertEqual(result.data["used_by"], [USER])
        self.assertIs(result.data["exists"], True)
        self.assertIs(result.data["reload"], True)
        self.assertEqual(result.data["warnings"], [])
        self.assertRegex(result.data["change_code"], r"^[0-9a-f]{16}$")
        self.assertTrue(result.data["next"].startswith(const.SHOW_TEXT))
        self.assertEqual(self.file.read_text(encoding="utf-8"), TEXT)
        self.assertEqual(self.record_files(), [])
        self.assertEqual(self.reloads(), [])

    def test_change_writes_the_text_and_reloads_the_domain_before_it_returns(
        self,
    ) -> None:
        result = self.apply(SAVE, domain="automation", path=PATH, yaml=CHANGED)
        self.assertFalse(result.error, result.data)
        self.assertIs(result.data["done"], True)
        self.assertEqual(self.file.read_text(encoding="utf-8"), WRITTEN)
        self.assertEqual(result.data["yaml"], WRITTEN)
        self.assertEqual(self.reloads(), [("automation", {}, True)])
        self.assertIs(result.data["reloaded"], True)
        self.assertEqual(result.data["used_by"], [{"entity_id": USER, "state": "on"}])
        self.assertGreaterEqual(self.automations.resets, 1)

    def test_record_keeps_the_text_before_and_after(self) -> None:
        result = self.apply(SAVE, domain="automation", path=PATH, yaml=CHANGED)
        content = self.record()
        self.assertEqual(result.data["record"], str(self.record_files()[0]))
        self.assertIn(
            "-blueprint-automation-mine_motion_yaml.json", result.data["record"]
        )
        self.assertEqual(
            (content["kind"], content["id"], content["tool"]),
            (
                "blueprint",
                "automation-mine/motion.yaml",
                "config_tools__save_blueprint",
            ),
        )
        self.assertEqual(
            content["before"], {"domain": "automation", "path": PATH, "yaml": TEXT}
        )
        self.assertEqual(
            content["after"], {"domain": "automation", "path": PATH, "yaml": WRITTEN}
        )

    def test_new_blueprint_gets_its_folder_and_no_reload(self) -> None:
        # Core reloads a domain only for a file that existed
        # (components/blueprint/models.py).
        result = self.apply(SAVE, domain="automation", path="new/light", yaml=CHANGED)
        self.assertFalse(result.error, result.data)
        self.assertEqual(result.data["path"], "new/light.yaml")
        made = self.folder / "blueprints" / "automation" / "new" / "light.yaml"
        self.assertEqual(made.read_text(encoding="utf-8"), WRITTEN)
        self.assertEqual(self.reloads(), [])
        self.assertIs(result.data["reloaded"], False)
        self.assertEqual(self.automations.resets, 1)
        self.assertIsNone(self.record()["before"])

    def test_new_blueprint_that_an_entity_names_reloads_the_domain(self) -> None:
        self.hass.blueprint_users[("automation", "new/light.yaml")] = [USER]
        dry = self.call(SAVE, domain="automation", path="new/light.yaml", yaml=TEXT)
        self.assertIs(dry.data["reload"], True)
        self.apply(SAVE, domain="automation", path="new/light.yaml", yaml=TEXT)
        self.assertEqual(self.reloads(), [("automation", {}, True)])

    def test_tag_that_runs_while_core_parses_is_refused_before_a_parse(self) -> None:
        # Core's YAML loader runs !include, !include_dir_*, !env_var and !secret
        # while it parses (annotatedyaml 1.0.2, loader.py lines 242 to 360). The
        # check runs before any parse, in the dry run and in the call with a code.
        never = AssertionError("parse_yaml ran on a refused text")
        for tag in (
            "!include secrets.yaml",
            "!include_dir_named packages",
            "!env_var SUPERVISOR_TOKEN",
            "!secret wifi_password",
            "!custom value",
        ):
            text = f"{TEXT}extra: {tag}\n"
            with (
                self.subTest(tag=tag),
                mock.patch.object(blueprints, "parse_yaml", side_effect=never),
            ):
                dry = self.call(SAVE, domain="automation", path=PATH, yaml=text)
                applied = self.call(
                    SAVE,
                    domain="automation",
                    path=PATH,
                    yaml=text,
                    change_code="0" * 16,
                )
                for result in (dry, applied):
                    self.assertTrue(result.error)
                    self.assertIn(f"tag {tag.split()[0]}", result.data["error"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), TEXT)
        self.assertEqual(self.record_files(), [])

    def test_domain_schema_refuses_what_the_domain_loader_refuses(self) -> None:
        # The automation domain loads its blueprints with a schema that refuses both
        # an old key and its new name (components/automation/config.py lines 77 to
        # 82 and 107 to 109).
        text = TEXT.replace("triggers:\n", "trigger: []\ntriggers:\n")
        result = self.call(SAVE, domain="automation", path=PATH, yaml=text)
        self.assertTrue(result.error)
        self.assertIn(
            "Cannot specify both 'trigger' and 'triggers'", result.data["error"]
        )

    def test_old_key_stays_in_the_text_as_core_save_writes_it(self) -> None:
        # The domain schema renames a key in place, so it checks a copy.
        text = CHANGED.replace("triggers:", "trigger:")
        result = self.call(SAVE, domain="automation", path=PATH, yaml=text)
        self.assertFalse(result.error, result.data)
        self.assertIn("\ntrigger:\n", result.data["new"])
        self.assertNotIn("triggers:", result.data["new"])

    def test_blueprint_object_with_no_schema_is_refused_with_the_version(self) -> None:
        del self.automations._blueprint_schema
        result = self.call(SAVE, domain="automation", path=PATH, yaml=CHANGED)
        self.assertTrue(result.error)
        self.assertIn("does not fit Home Assistant 0.0.0", result.data["error"])

    def test_entity_that_the_reload_makes_unavailable_is_an_error(self) -> None:
        self.hass.action_effects[("automation", "reload")] = lambda: (
            self.hass.state_values.__setitem__(USER, "unavailable")
        )
        result = self.apply(SAVE, domain="automation", path=PATH, yaml=CHANGED)
        self.assertTrue(result.error)
        self.assertIs(result.data["done"], True)
        self.assertEqual(result.data["made_unavailable"], [USER])
        self.assertIn(USER, result.data["error"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), WRITTEN)
        self.assertEqual(len(self.record_files()), 1)

    def test_entity_that_was_unavailable_before_is_no_error(self) -> None:
        self.hass.state_values[USER] = "unavailable"
        result = self.apply(SAVE, domain="automation", path=PATH, yaml=CHANGED)
        self.assertFalse(result.error, result.data)
        self.assertEqual(result.data["made_unavailable"], [])

    def test_text_that_the_file_holds_changes_nothing(self) -> None:
        self.file.write_text(WRITTEN, encoding="utf-8", newline="\n")
        dry = self.call(SAVE, domain="automation", path=PATH, yaml=CHANGED)
        self.assertFalse(dry.error, dry.data)
        self.assertIs(dry.data["changes"], False)
        result = self.call(
            SAVE,
            domain="automation",
            path=PATH,
            yaml=CHANGED,
            change_code=dry.data["change_code"],
        )
        self.assertFalse(result.error, result.data)
        self.assertEqual((result.data["done"], result.data["changed"]), (True, False))
        self.assertIsNone(result.data["record"])
        self.assertIn("nothing changed", result.data["message"])
        self.assertEqual(self.record_files(), [])
        self.assertEqual(self.reloads(), [])

    def test_link_in_the_folder_is_refused(self) -> None:
        outside = self.folder / "outside.yaml"
        outside.write_text(TEXT, encoding="utf-8")
        link = self.file.parent / "link.yaml"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"This platform makes no link here: {error}")
        for tool, more in ((SAVE, {"yaml": CHANGED}), (DELETE, {})):
            with self.subTest(tool=tool.name):
                result = self.call(tool, domain="automation", path="mine/link", **more)
                self.assertTrue(result.error)
                self.assertIn("symbolic link", result.data["error"])
        self.assertEqual(outside.read_text(encoding="utf-8"), TEXT)

    def test_path_whose_real_path_leaves_the_folder_is_refused(self) -> None:
        # A stand-in for a link in a parent folder: the real path is outside.
        outside = str(self.folder / "outside" / "motion.yaml")
        original = blueprints.os.path.realpath

        def real(path: Any) -> str:
            text = str(original(path))
            return outside if text.endswith("motion.yaml") else text

        with mock.patch.object(blueprints.os.path, "realpath", real):
            result = self.call(SAVE, domain="automation", path=PATH, yaml=CHANGED)
        self.assertTrue(result.error)
        self.assertIn("outside the domain's blueprint folder", result.data["error"])

    def test_file_that_is_a_link_is_refused_on_each_platform(self) -> None:
        # A stand-in for a link, for a platform that makes no link in a test.
        original = blueprints.os.path.islink

        def link(path: Any) -> bool:
            return str(path).endswith("motion.yaml") or bool(original(path))

        with mock.patch.object(blueprints.os.path, "islink", link):
            saved = self.call(SAVE, domain="automation", path=PATH, yaml=CHANGED)
            deleted = self.call(DELETE, domain="automation", path=PATH)
        for result in (saved, deleted):
            self.assertTrue(result.error)
            self.assertIn("is a symbolic link", result.data["error"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), TEXT)

    def test_fault_of_core_object_after_the_write_names_the_version(self) -> None:
        async def changed_reset() -> None:
            raise AttributeError("'DomainBlueprints' has no attribute '_load_lock'")

        async def changed_get(path: str) -> Any:
            raise TypeError("async_get_blueprint() takes 1 argument")

        with (
            mock.patch.object(self.automations, "async_reset_cache", changed_reset),
            mock.patch.object(self.automations, "async_get_blueprint", changed_get),
        ):
            result = self.apply(SAVE, domain="automation", path=PATH, yaml=CHANGED)
        self.assertTrue(result.error)
        self.assertIn("does not fit Home Assistant 0.0.0", result.data["error"])
        self.assertIn("does not fit Home Assistant 0.0.0", result.data["load_error"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), WRITTEN)
        self.assertEqual(len(self.record_files()), 1)

    def test_text_that_home_assistant_refuses_changes_nothing(self) -> None:
        for text, wanted in (
            ("blueprint: [", "does not parse as YAML"),
            ("- a list", "expected a dictionary"),
            (TEXT.replace("    light:\n      name: Light\n", ""), "Missing input"),
            (TEXT.replace("domain: automation", "domain: script"), "incorrect"),
        ):
            with self.subTest(wanted=wanted):
                result = self.call(SAVE, domain="automation", path=PATH, yaml=text)
                self.assertTrue(result.error)
                self.assertIn(wanted, result.data["error"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), TEXT)

    def test_blueprint_for_a_newer_version_gets_a_warning(self) -> None:
        text = TEXT.replace(
            "  domain: automation\n",
            "  domain: automation\n  homeassistant:\n    min_version: 2099.1.0\n",
        )
        result = self.call(SAVE, domain="automation", path=PATH, yaml=text)
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            result.data["warnings"], ["Requires at least Home Assistant 2099.1.0"]
        )

    def test_domain_with_no_blueprints_or_no_folder_is_refused(self) -> None:
        for domain, wanted in (
            ("scene", "has no blueprints"),
            ("template", "is not loaded"),
        ):
            with self.subTest(domain=domain):
                result = self.call(SAVE, domain=domain, path=PATH, yaml=TEXT)
                self.assertTrue(result.error)
                self.assertIn(wanted, result.data["error"])

    def test_path_that_leaves_the_folder_is_refused(self) -> None:
        result = self.call(SAVE, domain="automation", path="../x.yaml", yaml=TEXT)
        self.assertTrue(result.error)
        self.assertIn("names no file", result.data["error"])

    def test_path_that_names_a_folder_is_refused(self) -> None:
        (self.file.parent / "folder.yaml").mkdir()
        result = self.call(SAVE, domain="automation", path="mine/folder", yaml=TEXT)
        self.assertTrue(result.error)
        self.assertIn("is no file", result.data["error"])

    def test_code_is_refused_after_a_change_to_the_file_or_for_another_text(
        self,
    ) -> None:
        code = self.call(SAVE, domain="automation", path=PATH, yaml=CHANGED).data[
            "change_code"
        ]
        other = self.call(
            SAVE, domain="automation", path=PATH, yaml=TEXT, change_code=code
        )
        self.assertTrue(other.error)
        self.assertIn("not the code of this change", other.data["error"])
        self.file.write_text(TEXT + "# edited\n", encoding="utf-8")
        stale = self.call(
            SAVE, domain="automation", path=PATH, yaml=CHANGED, change_code=code
        )
        self.assertTrue(stale.error)
        self.assertEqual(self.file.read_text(encoding="utf-8"), TEXT + "# edited\n")
        self.assertEqual(self.record_files(), [])

    def test_code_fits_one_change_only(self) -> None:
        arguments = {"domain": "automation", "path": PATH, "yaml": CHANGED}
        code = self.call(SAVE, **arguments).data["change_code"]
        self.assertFalse(self.call(SAVE, **arguments, change_code=code).error)
        self.assertTrue(self.call(SAVE, **arguments, change_code=code).error)
        self.assertEqual(len(self.record_files()), 1)

    def test_file_change_during_the_record_write_stops_the_save(self) -> None:
        # Finding C1, for a blueprint file.
        arguments = {"domain": "automation", "path": PATH, "yaml": CHANGED}
        code = self.call(SAVE, **arguments).data["change_code"]
        self.hass.after_executor["write_record"] = lambda: self.file.write_text(
            "# saved elsewhere\n", encoding="utf-8"
        )
        result = self.call(SAVE, **arguments, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("changed after this call read it", result.data["error"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), "# saved elsewhere\n")
        self.assertEqual(self.record_files(), [])
        self.assertEqual(self.reloads(), [])

    def test_failed_reload_is_an_error_and_the_file_keeps_the_change(self) -> None:
        self.hass.action_faults[("automation", "reload")] = HomeAssistantError(
            "the configuration does not load"
        )
        result = self.apply(SAVE, domain="automation", path=PATH, yaml=CHANGED)
        self.assertTrue(result.error)
        self.assertEqual(result.data["reload_error"], "the configuration does not load")
        self.assertIn("reload", result.data["error"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), WRITTEN)
        self.assertEqual(len(self.record_files()), 1)

    def test_blueprint_that_home_assistant_cannot_load_is_an_error(self) -> None:
        async def fails(path: str) -> Any:
            raise BlueprintException("automation", "Failed to load blueprint: broken")

        with mock.patch.object(self.automations, "async_get_blueprint", fails):
            result = self.apply(SAVE, domain="automation", path=PATH, yaml=CHANGED)
        self.assertTrue(result.error)
        self.assertEqual(result.data["load_error"], "Failed to load blueprint: broken")

    def test_record_that_does_not_reach_the_disk_stops_the_save(self) -> None:
        arguments = {"domain": "automation", "path": PATH, "yaml": CHANGED}
        code = self.call(SAVE, **arguments).data["change_code"]
        failed = records.RecordError("The record does not read back.")
        with mock.patch.object(blueprints, "write_record", side_effect=failed):
            result = self.call(SAVE, **arguments, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("does not read back", result.data["error"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), TEXT)

    def test_save_runs_under_one_lock_as_a_task_of_home_assistant(self) -> None:
        held: list[bool] = []
        self.hass.after_executor["write_record"] = lambda: held.append(
            self.hass.data[const.DOMAIN]["blueprint_lock"].locked()
        )
        self.apply(SAVE, domain="automation", path=PATH, yaml=CHANGED)
        self.assertEqual(held, [True])
        self.assertIn(
            "config_tools save blueprint automation mine/motion.yaml",
            self.hass.task_names,
        )


class DeleteTest(BlueprintCase):
    """The removal of a blueprint file."""

    def setUp(self) -> None:
        super().setUp()
        del self.hass.blueprint_users[("automation", PATH)]

    def test_dry_run_shows_the_text_and_changes_nothing(self) -> None:
        result = self.call(DELETE, domain="automation", path=PATH)
        self.assertFalse(result.error, result.data)
        self.assertEqual(result.data["now"], TEXT)
        self.assertTrue(result.data["next"].startswith(const.SHOW_TEXT))
        self.assertTrue(self.file.is_file())

    def test_delete_removes_the_file_and_the_record_keeps_its_text(self) -> None:
        result = self.apply(DELETE, domain="automation", path=PATH)
        self.assertFalse(result.error, result.data)
        self.assertIs(result.data["done"], True)
        self.assertFalse(self.file.exists())
        content = self.record()
        self.assertEqual(
            content["before"], {"domain": "automation", "path": PATH, "yaml": TEXT}
        )
        self.assertIsNone(content["after"])

    def test_blueprint_that_an_entity_uses_is_refused_with_its_users(self) -> None:
        self.hass.blueprint_users[("automation", PATH)] = [USER, "automation.porch"]
        result = self.call(DELETE, domain="automation", path=PATH)
        self.assertTrue(result.error)
        self.assertIn(USER, result.data["error"])
        self.assertEqual(result.data["used_by"], [USER, "automation.porch"])
        self.assertTrue(self.file.is_file())

    def test_entity_that_starts_to_use_it_after_the_dry_run_stops_the_delete(
        self,
    ) -> None:
        code = self.call(DELETE, domain="automation", path=PATH).data["change_code"]
        self.hass.after_executor["write_record"] = lambda: (
            self.hass.blueprint_users.__setitem__(("automation", PATH), [USER])
        )
        result = self.call(DELETE, domain="automation", path=PATH, change_code=code)
        self.assertTrue(result.error)
        self.assertIn(USER, result.data["error"])
        self.assertTrue(self.file.is_file())
        self.assertEqual(self.record_files(), [])

    def test_file_that_changed_after_the_dry_run_stays(self) -> None:
        code = self.call(DELETE, domain="automation", path=PATH).data["change_code"]
        self.file.write_text(TEXT + "# edited\n", encoding="utf-8")
        result = self.call(DELETE, domain="automation", path=PATH, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("not the code of this removal", result.data["error"])
        self.assertTrue(self.file.is_file())

    def test_file_change_during_the_record_write_stops_the_delete(self) -> None:
        code = self.call(DELETE, domain="automation", path=PATH).data["change_code"]
        self.hass.after_executor["write_record"] = lambda: self.file.write_text(
            "# saved elsewhere\n", encoding="utf-8"
        )
        result = self.call(DELETE, domain="automation", path=PATH, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("changed while", result.data["error"])
        self.assertTrue(self.file.is_file())
        self.assertEqual(self.record_files(), [])

    def test_missing_file_is_refused(self) -> None:
        result = self.call(DELETE, domain="automation", path="mine/none.yaml")
        self.assertTrue(result.error)
        self.assertIn("holds no blueprint file", result.data["error"])

    def test_failed_removal_changes_nothing_and_keeps_no_record(self) -> None:
        code = self.call(DELETE, domain="automation", path=PATH).data["change_code"]
        failed = PermissionError("the file is read-only")
        with mock.patch.object(blueprints, "_remove", side_effect=failed):
            result = self.call(DELETE, domain="automation", path=PATH, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("the file is read-only", result.data["error"])
        self.assertTrue(self.file.is_file())
        self.assertEqual(self.record_files(), [])

    def test_delete_resets_the_domain_cache_as_core_does(self) -> None:
        self.apply(DELETE, domain="automation", path=PATH)
        self.assertEqual(self.automations.resets, 1)

    def test_path_that_names_no_file_in_the_folder_is_refused(self) -> None:
        for path in ("../x.yaml", "//server/share/x.yaml", "C:x.yaml"):
            with self.subTest(path=path):
                result = self.call(DELETE, domain="automation", path=path)
                self.assertTrue(result.error)
                self.assertIn("names no file", result.data["error"])

    def test_path_with_another_suffix_names_a_file_with_yaml_after_it(self) -> None:
        # The path x.txt names x.txt.yaml, as in a save.
        result = self.call(DELETE, domain="automation", path="x.txt")
        self.assertTrue(result.error)
        self.assertIn("holds no blueprint file x.txt.yaml", result.data["error"])

    def test_record_that_does_not_reach_the_disk_stops_the_delete(self) -> None:
        code = self.call(DELETE, domain="automation", path=PATH).data["change_code"]
        failed = records.RecordError("The record does not read back.")
        with mock.patch.object(blueprints, "write_record", side_effect=failed):
            result = self.call(DELETE, domain="automation", path=PATH, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("does not read back", result.data["error"])
        self.assertTrue(self.file.is_file())

    def test_fault_of_core_lookup_before_the_removal_leaves_no_record(self) -> None:
        code = self.call(DELETE, domain="automation", path=PATH).data["change_code"]
        calls: list[str] = []

        def lookup(hass: Any, path: str) -> list[str]:
            # The fault comes after the record, at the check before the removal.
            if "record" in calls:
                raise TypeError("automations_with_blueprint() takes 1 argument")
            calls.append(path)
            return []

        self.hass.after_executor["write_record"] = lambda: calls.append("record")
        with mock.patch.dict(blueprints.USERS, {"automation": lookup}):
            result = self.call(DELETE, domain="automation", path=PATH, change_code=code)
        self.assertTrue(result.error)
        self.assertIn("does not fit Home Assistant 0.0.0", result.data["error"])
        self.assertIn("record", calls)
        self.assertTrue(self.file.is_file())
        self.assertEqual(self.record_files(), [])

    def test_fault_of_core_object_after_the_removal_keeps_the_record(self) -> None:
        async def changed_reset() -> None:
            raise AttributeError("'DomainBlueprints' has no attribute '_load_lock'")

        with mock.patch.object(self.automations, "async_reset_cache", changed_reset):
            result = self.apply(DELETE, domain="automation", path=PATH)
        self.assertTrue(result.error)
        self.assertIs(result.data["done"], True)
        self.assertIn("does not fit Home Assistant 0.0.0", result.data["error"])
        self.assertFalse(self.file.exists())
        self.assertEqual(len(self.record_files()), 1)


if __name__ == "__main__":
    unittest.main()
