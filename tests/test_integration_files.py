"""The config flow, and the files that describe the integration to Home Assistant."""

from __future__ import annotations

import asyncio
import json
import re
import struct
import unittest

from support import PACKAGE, ROOT, load

const = load("const")
config_flow = load("config_flow")


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class ConfigFlowTest(unittest.TestCase):
    """The config flow's one step."""

    def test_flow_belongs_to_the_domain(self) -> None:
        self.assertEqual(config_flow.ConfigToolsConfigFlow.domain, const.DOMAIN)

    def test_first_call_shows_the_step_with_no_field(self) -> None:
        shown = asyncio.run(config_flow.ConfigToolsConfigFlow().async_step_user())
        self.assertEqual(shown, {"type": "form", "step_id": "user"})

    def test_confirmed_step_makes_the_entry_with_no_data(self) -> None:
        made = asyncio.run(config_flow.ConfigToolsConfigFlow().async_step_user({}))
        self.assertEqual(
            made, {"type": "create_entry", "title": const.TITLE, "data": {}}
        )


class FilesTest(unittest.TestCase):
    """The manifest, the translation strings and the Marketplace file hacs.json."""

    def test_manifest_names_the_domain_one_entry_and_a_version(self) -> None:
        manifest = _json(PACKAGE / "manifest.json")
        self.assertEqual(manifest["domain"], const.DOMAIN)
        self.assertEqual(manifest["name"], const.TITLE)
        self.assertIs(manifest["config_flow"], True)
        self.assertIs(manifest["single_config_entry"], True)
        self.assertRegex(manifest["version"], r"^\d+\.\d+\.\d+$")
        self.assertEqual(manifest["requirements"], [])

    def test_manifest_keys_have_the_order_that_hassfest_asks_for(self) -> None:
        keys = list(_json(PACKAGE / "manifest.json"))
        self.assertEqual(keys[:2], ["domain", "name"])
        self.assertEqual(keys[2:], sorted(keys[2:]))

    def test_manifest_links_go_to_the_repository(self) -> None:
        manifest = _json(PACKAGE / "manifest.json")
        repository = "https://github.com/ColColonCleaner/ha-config-tools"
        self.assertEqual(manifest["documentation"], repository)
        self.assertEqual(manifest["issue_tracker"], f"{repository}/issues")

    def test_texts_are_the_english_translation_and_no_strings_file(self) -> None:
        # A custom integration ships its finished translations. Home Assistant
        # compiles strings.json only for an integration of its core.
        self.assertTrue((PACKAGE / "translations" / "en.json").is_file())
        self.assertFalse((PACKAGE / "strings.json").exists())

    def test_texts_hold_the_step_and_no_abort_text(self) -> None:
        # Finding D14: core aborts a second flow itself, with its own translation
        # domain (config_entries.py, reason single_instance_allowed), so an abort text
        # here is never shown.
        config = _json(PACKAGE / "translations" / "en.json")["config"]
        self.assertEqual(config["step"]["user"]["title"], const.TITLE)
        self.assertNotIn("abort", config)

    def test_marketplace_file_holds_only_documented_keys(self) -> None:
        # Finding D18: the Marketplace ignores each other key
        # (marketplace/reference/hacs-json.md, section Keys).
        documented = {
            "name",
            "content_in_root",
            "filename",
            "zip_release",
            "persistent_directory",
            "homeassistant",
            "hide_default_branch",
            "hacs",
            "country",
        }
        self.assertLessEqual(set(_json(ROOT / "hacs.json")), documented)

    def test_marketplace_file_names_the_integration_and_a_minimum_version(self) -> None:
        listing = _json(ROOT / "hacs.json")
        self.assertEqual(listing["name"], const.TITLE)
        # A release such as 2026.11.0, or a beta such as 2026.12.0b3. The HACS
        # documentation shows "2021.12.0b0" in its example of hacs.json.
        self.assertRegex(listing["homeassistant"], r"^\d{4}\.\d{1,2}\.\d+(b\d+)?$")

    def test_tool_prefix_is_the_domain_and_two_underscores(self) -> None:
        self.assertEqual(const.TOOL_PREFIX, f"{const.DOMAIN}__")
        self.assertTrue(re.fullmatch(r"[a-z_]+", const.DOMAIN))

    def test_manifest_names_a_category_for_tools_of_an_ai_model(self) -> None:
        manifest = _json(PACKAGE / "manifest.json")
        self.assertEqual(manifest["categories"], ["ai_voice.ai_models"])

    def test_brand_icon_has_256_pixels_and_its_double_has_512(self) -> None:
        # The Marketplace and the brands check read brand/icon.png. A PNG file holds
        # its width and its height in bytes 16 to 24, each as 4 bytes.
        for name, size in (("icon.png", 256), ("icon@2x.png", 512)):
            with self.subTest(name=name):
                data = (PACKAGE / "brand" / name).read_bytes()
                self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
                width, height = struct.unpack(">II", data[16:24])
                self.assertEqual((width, height), (size, size))

    def test_license_is_mit(self) -> None:
        text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("MIT License\n"))


if __name__ == "__main__":
    unittest.main()
