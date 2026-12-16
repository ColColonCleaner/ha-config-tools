"""The Bluetooth advertisement read, against a stand-in for core's command.

The stand-in answers bluetooth/subscribe_advertisements as
components/bluetooth/websocket_api.py of core 2026.12.2 does: an administrator only, a
result, then events with "add", a list in the form of serialize_service_info, or with
"remove", a list of addresses. The first "add" replays the last advertisement that core
holds for each address.
"""

from __future__ import annotations

import asyncio
import csv
import datetime
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any
import unittest

from support import WEBSOCKET_KEY, Context, Hass, Invalid, ToolInput, load

const = load("const")
bluetooth_tools = load("bluetooth_tools")

TOOL = bluetooth_tools.ReadBluetoothAdvertisementsTool
NOW = datetime.datetime.now(datetime.UTC).timestamp()
# Invented addresses, in an order that sorts as the tests expect.
SCANNER_A = "SCANNER-A"
SCANNER_B = "SCANNER-B"


def advertisement(address: str, source: str, rssi: int, **more: Any) -> dict[str, Any]:
    """Return one advertisement in the form of core's serialize_service_info."""
    return {
        "name": more.get("name", "Example Tag"),
        "address": address,
        "rssi": rssi,
        "manufacturer_data": more.get("manufacturer_data", {}),
        "service_data": more.get("service_data", {}),
        "service_uuids": more.get("service_uuids", []),
        "source": source,
        "connectable": more.get("connectable", False),
        "time": more.get("time", NOW),
        "tx_power": more.get("tx_power"),
        "raw": "0201",
    }


TAG = "AD-1-TAG"
BEACON = "AD-2-BEACON"
OLD = "AD-3-OLD"
EVENTS: list[dict[str, Any]] = [
    {
        "add": [
            advertisement(TAG, SCANNER_A, -70),
            advertisement(
                BEACON,
                SCANNER_B,
                -60,
                manufacturer_data={"76": "0215aabbccdd"},
                service_uuids=["0000feaa-0000-1000-8000-00805f9b34fb"],
            ),
            advertisement(OLD, SCANNER_A, -90, time=NOW - 7200),
        ]
    },
    {"add": [advertisement(TAG, SCANNER_A, -64)]},
    {"add": [advertisement(TAG, SCANNER_B, -80)]},
    {"remove": [{"address": OLD}]},
]


def _rows(result: Any) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(result.data["csv"])))


class AdvertisementTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.hass = Hass(Path(temporary.name))
        self.hass.config.components = {"bluetooth"}
        self.llm_context = SimpleNamespace(context=Context(user_id="user-1"))
        self.sent: list[dict[str, Any]] = []
        self.ended: list[int] = []
        self.hass.data.setdefault(WEBSOCKET_KEY, {})[
            "bluetooth/subscribe_advertisements"
        ] = (self._subscribe, self._check)

    def _check(self, message: dict[str, Any]) -> dict[str, Any]:
        extra = sorted(set(message) - {"id", "type"})
        if extra:
            raise Invalid(f"extra keys not allowed @ data['{extra[0]}']")
        self.sent.append(dict(message))
        return message

    def _subscribe(self, hass: Any, connection: Any, message: dict[str, Any]) -> None:
        if not connection.user.is_admin:
            connection.send_error(message["id"], "unauthorized", "Unauthorized")
            return
        connection.subscriptions[message["id"]] = lambda: self.ended.append(
            message["id"]
        )
        connection.send_message(
            json.dumps({"id": message["id"], "type": "result", "success": True})
        )
        loop = asyncio.get_running_loop()
        for index, event in enumerate(EVENTS):
            loop.call_later(
                0.01 * (index + 1),
                connection.send_message,
                json.dumps({"id": message["id"], "type": "event", "event": event}),
            )

    def call(self, **arguments: Any) -> Any:
        tool = TOOL()
        return asyncio.run(
            tool.async_call(
                self.hass,
                ToolInput(tool.name, {"seconds": 1, **arguments}),
                self.llm_context,
            )
        )

    def test_tool_reads_only(self) -> None:
        tool = TOOL()
        self.assertEqual(tool.name, "config_tools__read_bluetooth_advertisements")
        self.assertEqual(tool.integration, const.DOMAIN)
        self.assertIs(tool.annotations.read_only, True)
        self.assertEqual(
            [tool.name for tool in bluetooth_tools.bluetooth_tools()], [tool.name]
        )

    def test_one_row_for_each_address_and_scanner(self) -> None:
        result = self.call()
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            self.sent, [{"id": 1, "type": "bluetooth/subscribe_advertisements"}]
        )
        rows = _rows(result)
        self.assertEqual(
            list(rows[0]),
            list(bluetooth_tools.ADVERTISEMENT_COLUMNS),
        )
        self.assertEqual(
            [(row["address"], row["source"]) for row in rows],
            [(TAG, SCANNER_A), (TAG, SCANNER_B), (BEACON, SCANNER_B), (OLD, SCANNER_A)],
        )
        tag = rows[0]
        self.assertEqual(
            (tag["rssi"], tag["rssi_max"], tag["advertisements"]), ("-64", "-64", "2")
        )
        beacon = rows[2]
        self.assertEqual(
            json.loads(beacon["manufacturer_data"]), {"76": "0215aabbccdd"}
        )
        self.assertEqual(
            beacon["service_uuids"], "0000feaa-0000-1000-8000-00805f9b34fb"
        )
        self.assertEqual(result.data["disappeared"], [OLD])
        self.assertEqual((result.data["count"], result.data["limited"]), (4, False))
        self.assertEqual(self.ended, [1])
        self.assertTrue(self.hass.connections[-1].closed)

    def test_filters(self) -> None:
        def addresses(**arguments: Any) -> list[tuple[str, str]]:
            result = self.call(**arguments)
            self.assertFalse(result.error, result.data)
            return [(row["address"], row["source"]) for row in _rows(result)]

        self.assertEqual(
            addresses(addresses=[TAG.lower()]), [(TAG, SCANNER_A), (TAG, SCANNER_B)]
        )
        self.assertEqual(
            addresses(sources=[SCANNER_B]), [(TAG, SCANNER_B), (BEACON, SCANNER_B)]
        )
        self.assertEqual(addresses(manufacturer_id=76), [(BEACON, SCANNER_B)])
        self.assertEqual(
            addresses(manufacturer_id=76, data_prefix="0215AA"), [(BEACON, SCANNER_B)]
        )
        self.assertEqual(addresses(manufacturer_id=76, data_prefix="0216"), [])
        self.assertEqual(
            addresses(min_rssi=-65), [(TAG, SCANNER_A), (BEACON, SCANNER_B)]
        )
        self.assertNotIn((OLD, SCANNER_A), addresses(max_age=600))

    def test_group_by_source(self) -> None:
        result = self.call(group_by_source=True)
        rows = _rows(result)
        self.assertEqual(list(rows[0]), ["source", "addresses", "advertisements"])
        self.assertEqual(
            [(row["source"], row["addresses"], row["advertisements"]) for row in rows],
            [(SCANNER_A, "2", "3"), (SCANNER_B, "2", "2")],
        )

    def test_the_limit_cuts_the_rows(self) -> None:
        result = self.call(limit=1)
        self.assertEqual(len(_rows(result)), 1)
        self.assertEqual((result.data["count"], result.data["limited"]), (4, True))

    def test_refusals(self) -> None:
        for arguments in (
            {"seconds": 31},
            {"data_prefix": "02"},
            {"manufacturer_id": 76, "data_prefix": "xyz"},
        ):
            with self.subTest(arguments=arguments):
                self.assertTrue(self.call(**arguments).error)
        self.assertEqual(self.sent, [])
        self.llm_context = SimpleNamespace(context=Context(user_id="user-2"))
        result = self.call()
        self.assertTrue(result.error)
        self.assertIn("bluetooth/subscribe_advertisements", result.data["error"])
        self.hass.config.components = set()
        self.assertTrue(self.call().error)


if __name__ == "__main__":
    unittest.main()
