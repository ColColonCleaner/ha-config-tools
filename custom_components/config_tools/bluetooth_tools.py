"""The tool that reads the Bluetooth advertisements that Home Assistant receives.

It sends core's command bluetooth/subscribe_advertisements, which the UI's Bluetooth
advertisement monitor uses, for a time (components/bluetooth/websocket_api.py of
2026.12.2). Core's first event replays the last advertisement that core holds for each
address, and each later event holds a new advertisement, in the form of core's
serialize_service_info. The tool keeps one row for each address and scanner.
"""

from __future__ import annotations

import csv
import datetime
import io
import json
import re
from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.llm import LLMContext, ToolResult

from .commands import async_subscription
from .const import DOMAIN, TOOL_PREFIX
from .definitions import WriteRefused
from .tools import READS, CheckedTool

SECONDS = 5
# The longest subscription, in seconds. With core's result before it, a call stays below
# the 60 seconds that Home Assistant gives one MCP request.
MAX_SECONDS = 30
ROW_LIMIT = 200
HEX = re.compile(r"^(?:[0-9a-fA-F]{2})+$")
ADVERTISEMENT_COLUMNS = (
    "address",
    "name",
    "source",
    "rssi",
    "rssi_max",
    "advertisements",
    "connectable",
    "time",
    "tx_power",
    "manufacturer_data",
    "service_data",
    "service_uuids",
)
SOURCE_COLUMNS = ("source", "addresses", "advertisements")
TEXTS = {
    "seconds": (
        f"How long the subscription runs, from 1 to {MAX_SECONDS} seconds. The default "
        f"is {SECONDS}."
    ),
    "addresses": (
        "Only these device addresses, from 1 to 100, as core gives them, in any letter "
        "case."
    ),
    "sources": (
        "Only the advertisements from these scanners, by their source address, from 1 "
        "to 50. config_tools__list_devices with a connection finds a scanner's device."
    ),
    "manufacturer_id": (
        "Only the advertisements with manufacturer data under this company ID, the "
        "Bluetooth SIG's number in decimal, such as 76 for Apple."
    ),
    "data_prefix": (
        "With manufacturer_id: only the advertisements whose data for that company "
        "starts with these hexadecimal bytes, such as 0215."
    ),
    "min_rssi": "Only the advertisements with at least this RSSI, such as -80.",
    "max_age": (
        "Only the advertisements that core received at most this many seconds before "
        "the read's end. Core's first event replays older advertisements."
    ),
    "group_by_source": (
        "True to return one row for each scanner, with its count of addresses and "
        "advertisements, in place of one row for each address and scanner."
    ),
    "limit": f"The most rows to return, from 1 to 2000. The default is {ROW_LIMIT}.",
}


def _refused(text: str) -> ToolResult:
    return ToolResult(data={"error": text}, error=True)


def advertisement_wanted(
    info: dict[str, Any], arguments: dict[str, Any], oldest: float | None
) -> bool:
    """Return whether one advertisement passes each filter that the call sets."""
    if "addresses" in arguments and str(info.get("address")).upper() not in {
        address.upper() for address in arguments["addresses"]
    }:
        return False
    if "sources" in arguments and str(info.get("source")).upper() not in {
        source.upper() for source in arguments["sources"]
    }:
        return False
    if "min_rssi" in arguments and (info.get("rssi") or -999) < arguments["min_rssi"]:
        return False
    if oldest is not None and float(info.get("time") or 0) < oldest:
        return False
    if "manufacturer_id" in arguments:
        data = (info.get("manufacturer_data") or {}).get(
            str(arguments["manufacturer_id"])
        )
        if data is None:
            return False
        prefix = str(arguments.get("data_prefix", "")).lower()
        if not str(data).lower().startswith(prefix):
            return False
    return True


def _when(value: Any) -> str:
    if value is None:
        return ""
    return datetime.datetime.fromtimestamp(float(value), datetime.UTC).isoformat()


class ReadBluetoothAdvertisementsTool(CheckedTool):
    """Return the Bluetooth advertisements that Home Assistant receives in a time."""

    name = f"{TOOL_PREFIX}read_bluetooth_advertisements"
    title = "Read Bluetooth advertisements"
    description = (
        "Subscribes to the Bluetooth advertisements that Home Assistant receives, "
        "through core's command bluetooth/subscribe_advertisements, which the UI's "
        f"advertisement monitor uses, for at most {MAX_SECONDS} seconds. It returns CSV "
        "text with one row for each device address and scanner: the name, the source, "
        "which is the scanner's address, the last RSSI and the highest RSSI, the count "
        "of advertisements, whether the device takes a connection, the last time, the "
        "TX power, the manufacturer data and service data as JSON with hexadecimal "
        "values, and the service UUIDs. Core first replays the last advertisement that "
        "it holds for each address, which can be older than the read: max_age leaves "
        "such rows out. Filters take addresses, scanners, a manufacturer's company ID "
        "with a data prefix, and a lowest RSSI, and combine with AND. group_by_source "
        "counts the addresses that each scanner gave. The result holds count, the rows "
        "before the limit, limited, and disappeared, the addresses that core reported "
        "as gone in the time. The subscription ends at each way that the call ends."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            probatio.Optional("seconds", description=TEXTS["seconds"]): probatio.All(
                int, probatio.Range(min=1, max=MAX_SECONDS)
            ),
            probatio.Optional(
                "addresses", description=TEXTS["addresses"]
            ): probatio.All([str], probatio.Length(min=1, max=100)),
            probatio.Optional("sources", description=TEXTS["sources"]): probatio.All(
                [str], probatio.Length(min=1, max=50)
            ),
            probatio.Optional(
                "manufacturer_id", description=TEXTS["manufacturer_id"]
            ): probatio.All(int, probatio.Range(min=0, max=65535)),
            probatio.Optional("data_prefix", description=TEXTS["data_prefix"]): str,
            probatio.Optional("min_rssi", description=TEXTS["min_rssi"]): probatio.All(
                int, probatio.Range(min=-127, max=20)
            ),
            probatio.Optional("max_age", description=TEXTS["max_age"]): probatio.All(
                int, probatio.Range(min=1, max=86400)
            ),
            probatio.Optional(
                "group_by_source", description=TEXTS["group_by_source"]
            ): bool,
            probatio.Optional("limit", description=TEXTS["limit"]): probatio.All(
                int, probatio.Range(min=1, max=2000)
            ),
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Subscribe for the time, and return the rows that pass the filters."""
        if "bluetooth" not in hass.config.components:
            return _refused("Home Assistant runs no Bluetooth integration.")
        if "data_prefix" in arguments:
            if "manufacturer_id" not in arguments:
                return _refused("A data_prefix needs a manufacturer_id.")
            if not HEX.match(arguments["data_prefix"]):
                return _refused(
                    "A data_prefix holds whole bytes in hexadecimal, such as 0215."
                )
        seconds: int = arguments.get("seconds", SECONDS)
        oldest = (
            datetime.datetime.now(datetime.UTC).timestamp()
            + seconds
            - arguments["max_age"]
            if "max_age" in arguments
            else None
        )
        rows: dict[tuple[str, str], dict[str, Any]] = {}
        disappeared: list[str] = []

        def take(event: Any) -> bool:
            if not isinstance(event, dict):
                return False
            for info in event.get("add") or []:
                if not advertisement_wanted(info, arguments, oldest):
                    continue
                key = (str(info.get("address")), str(info.get("source")))
                row = rows.get(key)
                rssi = info.get("rssi")
                if row is None:
                    rows[key] = {"info": info, "count": 1, "rssi_max": rssi}
                    continue
                row["info"] = info
                row["count"] += 1
                if rssi is not None and (
                    row["rssi_max"] is None or rssi > row["rssi_max"]
                ):
                    row["rssi_max"] = rssi
            for gone in event.get("remove") or []:
                address = str(gone.get("address"))
                named = {item.upper() for item in arguments.get("addresses", [address])}
                if address not in disappeared and address.upper() in named:
                    disappeared.append(address)
            return False

        context = llm_context.context
        try:
            await async_subscription(
                hass,
                context.user_id if context else None,
                {"type": "bluetooth/subscribe_advertisements"},
                seconds,
                take,
            )
        except WriteRefused as error:
            return _refused(str(error))
        text = io.StringIO()
        writer = csv.writer(text, lineterminator="\n")
        limit: int = arguments.get("limit", ROW_LIMIT)
        if arguments.get("group_by_source") is True:
            sources: dict[str, list[int]] = {}
            for (_address, source), row in rows.items():
                counts = sources.setdefault(source, [0, 0])
                counts[0] += 1
                counts[1] += row["count"]
            ordered = sorted(sources.items(), key=lambda item: (-item[1][0], item[0]))
            writer.writerow(SOURCE_COLUMNS)
            for source, (addresses, advertisements) in ordered[:limit]:
                writer.writerow([source, addresses, advertisements])
            count = len(ordered)
        else:
            listed = sorted(
                rows.values(),
                key=lambda row: (
                    str(row["info"].get("address")),
                    -(row["info"].get("rssi") or -999),
                ),
            )
            writer.writerow(ADVERTISEMENT_COLUMNS)
            for row in listed[:limit]:
                info = row["info"]
                writer.writerow(
                    [
                        info.get("address"),
                        info.get("name") or "",
                        info.get("source"),
                        info.get("rssi"),
                        row["rssi_max"],
                        row["count"],
                        info.get("connectable"),
                        _when(info.get("time")),
                        "" if info.get("tx_power") is None else info.get("tx_power"),
                        json.dumps(info.get("manufacturer_data") or {}),
                        json.dumps(info.get("service_data") or {}),
                        " ".join(info.get("service_uuids") or []),
                    ]
                )
            count = len(listed)
        data: dict[str, Any] = {
            "seconds": seconds,
            "count": count,
            "limited": count > limit,
            "disappeared": disappeared,
            "csv": text.getvalue(),
        }
        return ToolResult(data=data)


def bluetooth_tools() -> list[llm.Tool]:
    """Return one instance: the tool that reads Bluetooth advertisements."""
    return [ReadBluetoothAdvertisementsTool()]
