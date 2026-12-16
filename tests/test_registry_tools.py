"""The device list and the user list, against stand-ins for Home Assistant's registries."""

from __future__ import annotations

import asyncio
import datetime
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any
import unittest

from support import WEBSOCKET_KEY, ConfigEntry, Context, Hass, Invalid, ToolInput, load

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
            [
                "config_tools__list_devices",
                "config_tools__list_users",
                "config_tools__list_entities",
            ],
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


def _entry(entity_id: str, **values: Any) -> SimpleNamespace:
    """An entity registry entry with core's fields of 2026.12.2, and these values."""
    fields: dict[str, Any] = {
        "entity_id": entity_id,
        "unique_id": f"unique-{entity_id}",
        "platform": "template",
        "config_entry_id": None,
        "device_id": None,
        "area_id": None,
        "name": None,
        "original_name": None,
        "entity_category": None,
        "device_class": None,
        "original_device_class": None,
        "unit_of_measurement": None,
        "disabled_by": None,
        "hidden_by": None,
        "labels": set(),
    }
    fields.update(values)
    return SimpleNamespace(**fields)


def _deleted(entity_id: str, **values: Any) -> SimpleNamespace:
    """A deleted entity registry entry with core's fields of 2026.12.2."""
    fields: dict[str, Any] = {
        "entity_id": entity_id,
        "unique_id": f"unique-{entity_id}",
        "platform": "template",
        "config_entry_id": None,
        "area_id": None,
        "name": None,
        "device_class": None,
        "disabled_by": None,
        "hidden_by": None,
        "labels": set(),
        "created_at": datetime.datetime(2026, 12, 1, tzinfo=datetime.UTC),
        "modified_at": datetime.datetime(2026, 12, 10, tzinfo=datetime.UTC),
        "orphaned_timestamp": datetime.datetime(
            2026, 12, 11, tzinfo=datetime.UTC
        ).timestamp(),
    }
    fields.update(values)
    return SimpleNamespace(**fields)


class EntityListTest(ToolCase):
    """The entity list, its filters, the deleted entries and the automatic IDs."""

    def setUp(self) -> None:
        super().setUp()
        entries = [
            _entry(
                "switch.example_a",
                platform="shelly",
                config_entry_id="e-shelly",
                device_id="d1",
                original_name="Example A",
                original_device_class="outlet",
                labels={"power"},
            ),
            _entry(
                "sensor.example_a_power",
                platform="shelly",
                config_entry_id="e-shelly",
                device_id="d1",
                original_name="Power",
                entity_category="diagnostic",
                original_device_class="power",
                unit_of_measurement="W",
                disabled_by="user",
            ),
            _entry(
                "fan.example_b",
                platform="zha",
                device_id="d4",
                area_id="room_a",
                name="Bench Fan",
                original_name="Fan",
                hidden_by="user",
            ),
            _entry(
                "sensor.example_free",
                device_class="energy",
                unit_of_measurement="kWh",
            ),
        ]
        registry = self.hass.entity_registry
        registry.entities = {entry.entity_id: entry for entry in entries}
        gone = _deleted("sensor.example_gone", labels={"power"})
        registry.deleted_entities = {("sensor", "template", gone.unique_id): gone}
        devices = {device.id: device for device in self.hass.device_registry.devices}
        self.hass.device_registry.async_get = devices.get
        self.hass.states.get = lambda entity_id: (
            SimpleNamespace(name="Example A Switch", attributes={})
            if entity_id == "switch.example_a"
            else None
        )
        self.sent: list[dict[str, Any]] = []
        commands = self.hass.data.setdefault(WEBSOCKET_KEY, {})
        commands["config/entity_registry/get_automatic_entity_ids"] = (
            self._automatic,
            self._check,
        )

    def _check(self, message: dict[str, Any]) -> dict[str, Any]:
        extra = sorted(set(message) - {"id", "type", "entity_ids", "overrides"})
        if extra:
            raise Invalid(f"extra keys not allowed @ data['{extra[0]}']")
        self.sent.append(dict(message))
        return message

    def _automatic(self, hass: Any, connection: Any, message: dict[str, Any]) -> None:
        connection.send_result(
            message["id"],
            {
                entity_id: entity_id.replace("example", "automatic")
                for entity_id in message["entity_ids"]
            },
        )

    def ids(self, **arguments: Any) -> list[str]:
        result = self.call(registry_tools.ListEntitiesTool, **arguments)
        self.assertFalse(result.error, result.data)
        return [row["entity_id"] for row in result.data["entities"]]

    def test_each_entity_with_its_device_and_places(self) -> None:
        result = self.call(registry_tools.ListEntitiesTool)
        self.assertFalse(result.error, result.data)
        self.assertEqual((result.data["count"], result.data["limited"]), (4, False))
        rows = {row["entity_id"]: row for row in result.data["entities"]}
        self.assertEqual(
            list(rows),
            [
                "fan.example_b",
                "sensor.example_a_power",
                "sensor.example_free",
                "switch.example_a",
            ],
        )
        switch = rows["switch.example_a"]
        self.assertEqual(
            switch,
            {
                "entity_id": "switch.example_a",
                "name": "Example A Switch",
                "name_by_user": None,
                "original_name": "Example A",
                "integration": "shelly",
                "unique_id": "unique-switch.example_a",
                "config_entry_id": "e-shelly",
                "device": {"id": "d1", "name": "Example Plug - Bench Power"},
                "area": {"id": "room_a", "name": "Room A"},
                "area_from_device": True,
                "floor": {"id": "floor_a", "name": "Floor A"},
                "labels": [{"id": "power", "name": "Power"}],
                "entity_category": None,
                "device_class": "outlet",
                "unit": None,
                "disabled_by": None,
                "hidden_by": None,
            },
        )
        fan = rows["fan.example_b"]
        self.assertEqual(fan["name"], "Bench Fan")
        self.assertEqual(
            (fan["area"], fan["area_from_device"]),
            ({"id": "room_a", "name": "Room A"}, False),
        )
        self.assertEqual(rows["sensor.example_free"]["device"], None)
        self.assertEqual(rows["sensor.example_free"]["device_class"], "energy")

    def test_each_filter(self) -> None:
        self.assertEqual(self.ids(name="bench"), ["fan.example_b"])
        self.assertEqual(self.ids(name="EXAMPLE_FREE"), ["sensor.example_free"])
        self.assertEqual(
            self.ids(domain="sensor"), ["sensor.example_a_power", "sensor.example_free"]
        )
        self.assertEqual(
            self.ids(integration="shelly"),
            ["sensor.example_a_power", "switch.example_a"],
        )
        self.assertEqual(self.ids(device_id="d4"), ["fan.example_b"])
        self.assertEqual(
            self.ids(area="Room A"),
            ["fan.example_b", "sensor.example_a_power", "switch.example_a"],
        )
        self.assertEqual(self.ids(area="room_b"), [])
        self.assertEqual(
            self.ids(floor="floor_a"),
            ["fan.example_b", "sensor.example_a_power", "switch.example_a"],
        )
        self.assertEqual(self.ids(label="Power"), ["switch.example_a"])
        self.assertEqual(
            self.ids(entity_category="diagnostic"), ["sensor.example_a_power"]
        )
        self.assertEqual(
            self.ids(entity_category="none"),
            ["fan.example_b", "sensor.example_free", "switch.example_a"],
        )
        self.assertEqual(self.ids(device_class="power"), ["sensor.example_a_power"])
        self.assertEqual(self.ids(unit="kWh"), ["sensor.example_free"])
        self.assertEqual(self.ids(hidden=True), ["fan.example_b"])
        self.assertEqual(self.ids(disabled=True), ["sensor.example_a_power"])
        self.assertEqual(
            self.ids(domain="sensor", disabled=False), ["sensor.example_free"]
        )

    def test_deleted_entries_on_request(self) -> None:
        self.assertEqual(self.ids(integration="template"), ["sensor.example_free"])
        result = self.call(
            registry_tools.ListEntitiesTool,
            integration="template",
            include_deleted=True,
        )
        rows = result.data["entities"]
        self.assertEqual(
            [row["entity_id"] for row in rows],
            ["sensor.example_free", "sensor.example_gone"],
        )
        self.assertNotIn("deleted", rows[0])
        self.assertEqual(
            rows[1],
            {
                "entity_id": "sensor.example_gone",
                "deleted": True,
                "integration": "template",
                "unique_id": "unique-sensor.example_gone",
                "config_entry_id": None,
                "name_by_user": None,
                "area": None,
                "labels": [{"id": "power", "name": "Power"}],
                "device_class": None,
                "disabled_by": None,
                "hidden_by": None,
                "created_at": "2026-12-01T00:00:00+00:00",
                "modified_at": "2026-12-10T00:00:00+00:00",
                "orphaned_at": "2026-12-11T00:00:00+00:00",
            },
        )
        # A filter on a field that a deleted entry does not keep leaves it out.
        self.assertEqual(
            self.ids(device_id="d1", include_deleted=True)[-1:], ["switch.example_a"]
        )
        self.assertEqual(
            self.ids(label="power", include_deleted=True),
            ["switch.example_a", "sensor.example_gone"],
        )

    def test_automatic_ids_from_core_command(self) -> None:
        result = self.call(
            registry_tools.ListEntitiesTool,
            integration="shelly",
            include_automatic_id=True,
            include_deleted=True,
        )
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            self.sent,
            [
                {
                    "id": 1,
                    "type": "config/entity_registry/get_automatic_entity_ids",
                    "entity_ids": ["sensor.example_a_power", "switch.example_a"],
                }
            ],
        )
        self.assertEqual(
            [row["automatic_entity_id"] for row in result.data["entities"]],
            ["sensor.automatic_a_power", "switch.automatic_a"],
        )

    def test_no_automatic_id_unless_asked(self) -> None:
        result = self.call(registry_tools.ListEntitiesTool)
        self.assertEqual(self.sent, [])
        self.assertNotIn("automatic_entity_id", result.data["entities"][0])

    def test_limit_keeps_the_count(self) -> None:
        result = self.call(registry_tools.ListEntitiesTool, limit=1)
        self.assertEqual(len(result.data["entities"]), 1)
        self.assertEqual((result.data["count"], result.data["limited"]), (4, True))


if __name__ == "__main__":
    unittest.main()
