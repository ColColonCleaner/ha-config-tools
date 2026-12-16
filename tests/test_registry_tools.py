"""The device list and the user list, against stand-ins for Home Assistant's registries."""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any
import unittest

from support import ConfigEntry, Context, Hass, ToolInput, load

const = load("const")
registry_tools = load("registry_tools")


def _device(device_id: str, **values: Any) -> SimpleNamespace:
    """A device entry with core's fields of 2026.12.2, and these values."""
    fields: dict[str, Any] = {
        "id": device_id,
        "name": None,
        "name_by_user": None,
        "manufacturer": None,
        "model": None,
        "model_id": None,
        "connections": set(),
        "identifiers": set(),
        "area_id": None,
        "config_entry_id": None,
        "via_device_id": None,
        "disabled_by": None,
        "labels": set(),
        "entry_type": None,
        "sw_version": None,
        "hw_version": None,
    }
    fields.update(values)
    return SimpleNamespace(**fields)


class _Lookup:
    """A registry that finds an item by its ID."""

    def __init__(self, method: str, items: dict[str, Any]) -> None:
        setattr(self, method, items.get)


class ToolCase(unittest.TestCase):
    """A Home Assistant stand-in with four devices, three users and one person."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.hass = Hass(Path(self._tmp.name))
        self.hass.entries = [
            ConfigEntry("e-shelly", "shelly", "Bench Power"),
            ConfigEntry("e-ble", "bluetooth", "Tablet BLE"),
        ]
        devices = [
            _device(
                "d1",
                name="shellyplus2pm-a1",
                name_by_user="Example Plug - Bench Power",
                manufacturer="Shelly",
                model="Shelly Plus 2PM",
                connections={("mac", "mac-address-1")},
                identifiers={("shelly", "A1B2C3")},
                area_id="room_a",
                config_entry_id="e-shelly",
                labels={"power"},
            ),
            _device(
                "d2",
                name="Tablet BLE",
                connections={("bluetooth", "ble-address-1")},
                config_entry_id="e-ble",
            ),
            _device("d3", name="Old Plug", manufacturer="Sonoff", disabled_by="user"),
            _device("d4", name="Fan B", area_id="room_b", via_device_id="d1"),
        ]
        # Core 2026.12 iterates DeviceRegistry.devices as DeviceEntry values, and it
        # reports .values() on it as a deprecated mapping use.
        self.hass.device_registry = SimpleNamespace(devices=list(devices))
        self.hass.entity_registry.entries = [
            SimpleNamespace(
                entity_id="switch.example_a", device_id="d1", disabled_by=None
            ),
            SimpleNamespace(
                entity_id="sensor.example_a_power", device_id="d1", disabled_by="user"
            ),
            SimpleNamespace(
                entity_id="fan.example_b", device_id="d4", disabled_by=None
            ),
        ]
        self.hass.area_registry = _Lookup(
            "async_get_area",
            {
                "room_a": SimpleNamespace(
                    id="room_a", name="Room A", floor_id="floor_a"
                ),
                "room_b": SimpleNamespace(
                    id="room_b", name="Room B", floor_id="floor_b"
                ),
            },
        )
        self.hass.floor_registry = _Lookup(
            "async_get_floor",
            {
                "floor_a": SimpleNamespace(floor_id="floor_a", name="Floor A"),
                "floor_b": SimpleNamespace(floor_id="floor_b", name="Floor B"),
            },
        )
        self.hass.label_registry = _Lookup(
            "async_get_label",
            {"power": SimpleNamespace(label_id="power", name="Power")},
        )
        group = SimpleNamespace(id="system-admin")
        users = [
            SimpleNamespace(
                id="u1",
                name="Ann",
                is_active=True,
                is_admin=True,
                is_owner=True,
                system_generated=False,
                local_only=False,
                groups=[group],
                credentials=["secret"],
                refresh_tokens={"t": 1},
            ),
            SimpleNamespace(
                id="u2",
                name="Old tablet",
                is_active=False,
                is_admin=False,
                is_owner=False,
                system_generated=False,
                local_only=True,
                groups=[],
                credentials=[],
                refresh_tokens={},
            ),
            SimpleNamespace(
                id="u3",
                name="System user",
                is_active=True,
                is_admin=True,
                is_owner=False,
                system_generated=True,
                local_only=False,
                groups=[group],
                credentials=[],
                refresh_tokens={},
            ),
        ]

        async def all_users() -> list[Any]:
            return users

        self.hass.auth.async_get_users = all_users
        persons = [
            SimpleNamespace(
                entity_id="person.ann", name="Ann", attributes={"user_id": "u1"}
            ),
        ]
        self.hass.states.async_all = lambda domain=None: (
            persons if domain == "person" else []
        )
        self.llm_context = SimpleNamespace(context=Context(user_id="user-1"))

    def call(self, tool: Any, **arguments: Any) -> Any:
        tool_input = ToolInput(tool.name, arguments)
        return asyncio.run(tool().async_call(self.hass, tool_input, self.llm_context))


class FrameTest(unittest.TestCase):
    """What each tool declares."""

    def test_tools_read_only_and_name_the_integration(self) -> None:
        tools = registry_tools.registry_tools()
        self.assertEqual(
            [tool.name for tool in tools],
            ["config_tools__list_devices", "config_tools__list_users"],
        )
        for tool in tools:
            self.assertEqual(tool.integration, const.DOMAIN)
            self.assertIs(tool.annotations.read_only, True)
            self.assertIs(tool.annotations.destructive, False)


class DeviceListTest(ToolCase):
    """The device list and its filters."""

    def ids(self, **arguments: Any) -> list[str]:
        result = self.call(registry_tools.ListDevicesTool, **arguments)
        self.assertFalse(result.error, result.data)
        return [row["id"] for row in result.data["devices"]]

    def test_each_device_with_its_places(self) -> None:
        result = self.call(registry_tools.ListDevicesTool)
        self.assertEqual(result.data["count"], 4)
        first = result.data["devices"][0]
        self.assertEqual(first["name"], "Example Plug - Bench Power")
        self.assertEqual(first["integration_name"], "shellyplus2pm-a1")
        self.assertEqual(first["area"], {"id": "room_a", "name": "Room A"})
        self.assertEqual(first["floor"], {"id": "floor_a", "name": "Floor A"})
        self.assertEqual(
            first["config_entry"],
            {"id": "e-shelly", "domain": "shelly", "title": "Bench Power"},
        )
        self.assertEqual(first["connections"], [["mac", "mac-address-1"]])
        self.assertEqual(first["identifiers"], [["shelly", "A1B2C3"]])
        self.assertEqual(first["labels"], [{"id": "power", "name": "Power"}])
        self.assertEqual(first["entities"], 2)

    def test_a_device_with_no_entity_by_its_connection(self) -> None:
        self.assertEqual(self.ids(connection="BLE-ADDRESS-1"), ["d2"])
        self.assertEqual(self.ids(connection="BLUETOOTH"), ["d2"])

    def test_each_filter(self) -> None:
        self.assertEqual(self.ids(name="bench"), ["d1"])
        self.assertEqual(self.ids(identifier="a1b2c3"), ["d1"])
        self.assertEqual(self.ids(manufacturer="sonoff"), ["d3"])
        self.assertEqual(self.ids(model="plus 2pm"), ["d1"])
        self.assertEqual(self.ids(integration="bluetooth"), ["d2"])
        self.assertEqual(self.ids(config_entry="e-shelly"), ["d1"])
        self.assertEqual(self.ids(area="room_b"), ["d4"])
        self.assertEqual(self.ids(floor="Floor B"), ["d4"])
        self.assertEqual(self.ids(label="power"), ["d1"])
        self.assertEqual(self.ids(has_entities=False), ["d2", "d3"])
        self.assertEqual(self.ids(disabled=True), ["d3"])
        self.assertEqual(self.ids(via_device="d1"), ["d4"])

    def test_filters_combine_with_and(self) -> None:
        self.assertEqual(self.ids(area="room_a", has_entities=True), ["d1"])
        self.assertEqual(self.ids(area="room_a", has_entities=False), [])

    def test_limit_keeps_the_count(self) -> None:
        result = self.call(registry_tools.ListDevicesTool, limit=1)
        self.assertEqual((len(result.data["devices"]), result.data["count"]), (1, 4))


class UserListTest(ToolCase):
    """The user list, with no credential."""

    def test_users_with_their_persons_and_no_secret(self) -> None:
        result = self.call(registry_tools.ListUsersTool)
        self.assertFalse(result.error, result.data)
        rows = {row["id"]: row for row in result.data["users"]}
        self.assertEqual(sorted(rows), ["u1", "u2"])
        self.assertEqual(
            rows["u1"]["person"], {"entity_id": "person.ann", "name": "Ann"}
        )
        self.assertEqual(rows["u1"]["groups"], ["system-admin"])
        self.assertIsNone(rows["u2"]["person"])
        for row in rows.values():
            self.assertNotIn("credentials", row)
            self.assertNotIn("refresh_tokens", row)

    def test_system_users_on_request(self) -> None:
        result = self.call(registry_tools.ListUsersTool, include_system=True)
        self.assertEqual(
            [row["id"] for row in result.data["users"]], ["u1", "u2", "u3"]
        )

    def test_filters(self) -> None:
        result = self.call(registry_tools.ListUsersTool, name="tablet")
        self.assertEqual([row["id"] for row in result.data["users"]], ["u2"])
        result = self.call(registry_tools.ListUsersTool, active=True)
        self.assertEqual([row["id"] for row in result.data["users"]], ["u1"])


if __name__ == "__main__":
    unittest.main()
