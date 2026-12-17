"""The tool that reads config entries' data, options and subentries, with each credential
masked, against the stand-in for Home Assistant."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
import tempfile
import types
from types import SimpleNamespace
from typing import Any
import unittest

from support import ConfigEntry, Context, Device, Hass, ToolInput, load

const = load("const")
entry_tools = load("entry_tools")

TOOL = entry_tools.GetConfigEntryDataTool
BROKER = "01JBROKER00000000000000001"
SHELLY = "01JSHELLY00000000000000001"
INGRESS = "01JINGRESS0000000000000001"
SECRET = "example-pass-7"
KEY_TEXT = "example-key-text-9"


def _install(name: str, **values: Any) -> None:
    module = sys.modules.setdefault(name, types.ModuleType(name))
    for key, value in values.items():
        setattr(module, key, value)


class EntryDataCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.hass = hass = Hass(Path(folder.name))
        subentry = SimpleNamespace(
            subentry_id="sub-1",
            subentry_type="panel",
            title="Example Panel",
            unique_id=None,
            data={"url": "http://192.0.2.10:8080", "token": SECRET},
        )
        hass.entries = [
            ConfigEntry(
                BROKER,
                "mqtt",
                "Broker",
                data={
                    "broker": "192.0.2.5",
                    "port": 1883,
                    "username": "example_user",
                    "password": SECRET,
                    "client_key": KEY_TEXT,
                },
                options={"discovery": True},
                state=SimpleNamespace(value="loaded"),
            ),
            ConfigEntry(SHELLY, "shelly", "Porch", data={"host": "192.0.2.20"}),
            ConfigEntry(
                INGRESS,
                "hass_ingress",
                "Ingress",
                subentries={"sub-1": subentry},
            ),
        ]
        hass.device_registry.devices = [
            Device("Broker hub", {BROKER}),
            Device("Switch", {BROKER}),
            Device("Porch", {SHELLY}),
        ]
        _install("homeassistant.components.system_log.llm", _mask_secrets=lambda t: t)

    def call(self, **arguments: Any) -> Any:
        tool = TOOL()
        context = SimpleNamespace(context=Context(user_id="user-1"))
        return asyncio.run(
            tool.async_call(self.hass, ToolInput(tool.name, arguments), context)
        )


class EntryDataTest(EntryDataCase):
    def test_tool_reads_only_and_names_the_integration(self) -> None:
        tool = TOOL()
        self.assertEqual(tool.name, "config_tools__get_config_entry_data")
        self.assertEqual(tool.integration, const.DOMAIN)
        self.assertIs(tool.annotations.read_only, True)
        self.assertIn("***", tool.description)
        self.assertIn(tool.name, [item.name for item in entry_tools.entry_tools()])

    def test_data_and_options_with_each_credential_masked(self) -> None:
        result = self.call(domains=["mqtt"])
        self.assertFalse(result.error, result.data)
        (entry,) = result.data["entries"]
        self.assertEqual(
            (entry["entry_id"], entry["domain"], entry["title"], entry["state"]),
            (BROKER, "mqtt", "Broker", "loaded"),
        )
        self.assertEqual(entry["data"]["broker"], "192.0.2.5")
        self.assertEqual(entry["data"]["port"], 1883)
        self.assertEqual(entry["data"]["username"], "example_user")
        self.assertEqual(entry["data"]["password"], "***")
        self.assertEqual(entry["data"]["client_key"], "***")
        self.assertEqual(entry["options"], {"discovery": True})
        self.assertEqual(entry["device_count"], 2)
        text = json.dumps(result.data)
        self.assertNotIn(SECRET, text)
        self.assertNotIn(KEY_TEXT, text)

    def test_subentries_with_their_data_masked(self) -> None:
        result = self.call(entry_ids=[INGRESS])
        (entry,) = result.data["entries"]
        (subentry,) = entry["subentries"]
        self.assertEqual(
            (subentry["subentry_id"], subentry["subentry_type"], subentry["title"]),
            ("sub-1", "panel", "Example Panel"),
        )
        self.assertEqual(subentry["data"]["url"], "http://192.0.2.10:8080")
        self.assertEqual(subentry["data"]["token"], "***")
        self.assertNotIn(SECRET, json.dumps(result.data))

    def test_the_short_form_of_an_entry_id_names_it(self) -> None:
        result = self.call(entry_ids=[f"shelly:{SHELLY[-4:]}"])
        self.assertFalse(result.error, result.data)
        self.assertEqual(result.data["entries"][0]["entry_id"], SHELLY)

    def test_domains_and_ids_together_and_the_limit(self) -> None:
        result = self.call(domains=["mqtt", "shelly"], limit=1)
        self.assertEqual((result.data["count"], result.data["limited"]), (2, True))
        self.assertEqual(len(result.data["entries"]), 1)
        both = self.call(domains=["mqtt"], entry_ids=[SHELLY])
        self.assertEqual(
            sorted(entry["entry_id"] for entry in both.data["entries"]),
            [BROKER, SHELLY],
        )

    def test_refusals(self) -> None:
        self.assertTrue(self.call().error)
        unknown = self.call(entry_ids=["no-such-entry"])
        self.assertTrue(unknown.error)
        self.assertIn("no-such-entry", unknown.data["error"])
        none = self.call(domains=["hue"])
        self.assertFalse(none.error, none.data)
        self.assertEqual((none.data["entries"], none.data["count"]), ([], 0))


if __name__ == "__main__":
    unittest.main()
