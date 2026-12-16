"""The registry field clear and the device delete, against stand-ins for Home Assistant.

The stand-ins answer the UI's commands config/entity_registry/update,
config/device_registry/update and config/device_registry/remove, with the schemas of
components/config/entity_registry.py and device_registry.py of core 2026.12.2: each
clearable field takes None, and labels takes a list.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any
import unittest

from support import WEBSOCKET_KEY, Context, Hass, Invalid, ToolInput, load

records = load("records")
tools = load("registry_change_tools")

ENTITY_FIELDS = {
    "area_id",
    "device_class",
    "disabled_by",
    "hidden_by",
    "icon",
    "labels",
    "name",
}
DEVICE_FIELDS = {"area_id", "disabled_by", "labels", "name_by_user"}


def _entity(entity_id: str, **values: Any) -> SimpleNamespace:
    fields: dict[str, Any] = {
        "entity_id": entity_id,
        "platform": "template",
        "device_id": None,
        "name": None,
        "icon": None,
        "area_id": None,
        "device_class": None,
        "disabled_by": None,
        "hidden_by": None,
        "labels": set(),
    }
    fields.update(values)
    return SimpleNamespace(**fields)


def _device(device_id: str, **values: Any) -> SimpleNamespace:
    fields: dict[str, Any] = {
        "id": device_id,
        "name": None,
        "name_by_user": None,
        "manufacturer": None,
        "model": None,
        "area_id": None,
        "disabled_by": None,
        "labels": set(),
        "config_entry_id": None,
    }
    fields.update(values)
    return SimpleNamespace(**fields)


class _Registry:
    """A registry with core's lookup by ID, async_get."""

    def __init__(self, key: str, items: list[SimpleNamespace]) -> None:
        self.key = key
        self.items = items

    def async_get(self, item_id: str) -> SimpleNamespace | None:
        return next((i for i in self.items if getattr(i, self.key) == item_id), None)

    @property
    def entries(self) -> list[SimpleNamespace]:
        return self.items

    @property
    def devices(self) -> list[SimpleNamespace]:
        return self.items


class RegistryCase(unittest.TestCase):
    """Two entities, two devices, and the UI's three commands."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        self.hass = Hass(self.folder)
        self.entities = [
            _entity(
                "sensor.bench_power",
                device_id="d1",
                name="Bench",
                icon="mdi:flash",
                area_id="room_a",
                labels={"power"},
            ),
            _entity("light.example_lamp", device_id="d1", hidden_by="user"),
        ]
        self.devices = [
            _device("d1", name="Plug A", area_id="room_a", config_entry_id="e1"),
            _device("d2", name="Old Tag", name_by_user="Tag", config_entry_id="e2"),
        ]
        self.hass.entity_registry = _Registry("entity_id", self.entities)
        self.hass.device_registry = _Registry("id", self.devices)
        self.removable = {"e1": True, "e2": False}
        self.integration_refuses = False
        self.hass.config_entries = SimpleNamespace(
            async_get_entry=lambda entry_id: (
                SimpleNamespace(
                    entry_id=entry_id,
                    domain="shelly" if entry_id == "e1" else "bluetooth",
                    supports_remove_device=self.removable[entry_id],
                )
                if entry_id in self.removable
                else None
            )
        )
        commands = self.hass.data.setdefault(WEBSOCKET_KEY, {})
        commands["config/entity_registry/update"] = (self._update_entity, self._check)
        commands["config/device_registry/update"] = (self._update_device, self._check)
        commands["config/device_registry/remove"] = (self._remove_device, self._check)
        self.sent: list[dict[str, Any]] = []

    def _check(self, message: dict[str, Any]) -> dict[str, Any]:
        if message["type"] == "config/entity_registry/update":
            allowed = {"id", "type", "entity_id"} | ENTITY_FIELDS
        elif message["type"] == "config/device_registry/update":
            allowed = {"id", "type", "device_id"} | DEVICE_FIELDS
        else:
            allowed = {"id", "type", "device_id"}
        extra = sorted(set(message) - allowed)
        if extra:
            raise Invalid(f"extra keys not allowed @ data['{extra[0]}']")
        if "labels" in message and not isinstance(message["labels"], list):
            raise Invalid("expected list @ data['labels']")
        return dict(message)

    def _admin(self, connection: Any, message: dict[str, Any]) -> bool:
        if connection.user.is_admin:
            return True
        connection.send_error(message["id"], "unauthorized", "Unauthorized")
        return False

    def _update_entity(
        self, hass: Any, connection: Any, message: dict[str, Any]
    ) -> None:
        if not self._admin(connection, message):
            return
        self.sent.append(message)
        entity = hass.entity_registry.async_get(message["entity_id"])
        for key in ENTITY_FIELDS & set(message):
            value = message[key]
            setattr(entity, key, set(value) if key == "labels" else value)
        connection.send_result(message["id"], {"entity_entry": {}})

    def _update_device(
        self, hass: Any, connection: Any, message: dict[str, Any]
    ) -> None:
        if not self._admin(connection, message):
            return
        self.sent.append(message)
        device = hass.device_registry.async_get(message["device_id"])
        for key in DEVICE_FIELDS & set(message):
            value = message[key]
            setattr(device, key, set(value) if key == "labels" else value)
        connection.send_result(message["id"], {})

    def _remove_device(
        self, hass: Any, connection: Any, message: dict[str, Any]
    ) -> None:
        if not self._admin(connection, message):
            return
        self.sent.append(message)
        if self.integration_refuses:
            connection.send_error(
                message["id"],
                "home_assistant_error",
                "Failed to remove device entry, rejected by integration",
            )
            return
        self.devices[:] = [d for d in self.devices if d.id != message["device_id"]]
        connection.send_result(message["id"], None)

    def call(self, tool: Any, user: str = "user-1", **arguments: Any) -> Any:
        context = SimpleNamespace(context=Context(user_id=user))
        return asyncio.run(
            tool.async_call(self.hass, ToolInput(tool.name, arguments), context)
        )

    def record_files(self) -> list[Path]:
        folder = self.folder.joinpath(*records.RECORD_FOLDER)
        return sorted(folder.glob("*.json")) if folder.is_dir() else []


class ClearFieldsTest(RegistryCase):
    """config_tools__clear_registry_fields."""

    tool = tools.ClearRegistryFieldsTool()

    def test_dry_run_changes_nothing_and_gives_now_and_after(self) -> None:
        result = self.call(
            self.tool,
            entity_ids=["sensor.bench_power"],
            fields=["name", "icon", "area_id", "labels"],
        )
        self.assertFalse(result.error, result.data)
        self.assertTrue(result.data["dry_run"])
        item = result.data["items"][0]
        self.assertEqual(item["id"], "sensor.bench_power")
        self.assertEqual(
            item["now"],
            {
                "area_id": "room_a",
                "icon": "mdi:flash",
                "labels": ["power"],
                "name": "Bench",
            },
        )
        self.assertEqual(
            item["after"], {"area_id": None, "icon": None, "labels": [], "name": None}
        )
        self.assertTrue(result.data["change_code"])
        self.assertEqual(self.entities[0].name, "Bench")
        self.assertEqual(self.sent, [])

    def test_the_change_code_clears_each_field_with_a_record(self) -> None:
        arguments: dict[str, Any] = {
            "entity_ids": ["sensor.bench_power"],
            "fields": ["name", "icon", "area_id", "labels"],
        }
        code = self.call(self.tool, **arguments).data["change_code"]
        result = self.call(self.tool, change_code=code, **arguments)
        self.assertFalse(result.error, result.data)
        self.assertTrue(result.data["done"])
        entity = self.entities[0]
        self.assertEqual(
            (entity.name, entity.icon, entity.area_id, entity.labels),
            (None, None, None, set()),
        )
        self.assertEqual(
            self.sent[0],
            {
                "id": 1,
                "type": "config/entity_registry/update",
                "entity_id": "sensor.bench_power",
                "area_id": None,
                "icon": None,
                "labels": [],
                "name": None,
            },
        )
        self.assertEqual(len(self.record_files()), 1)

    def test_a_device_clears_its_area_name_and_disabled_state(self) -> None:
        self.devices[1].disabled_by = "user"
        arguments: dict[str, Any] = {
            "device_ids": ["d1", "d2"],
            "fields": ["area_id", "name_by_user", "disabled_by"],
        }
        planned = self.call(self.tool, **arguments).data
        self.assertEqual([i["id"] for i in planned["items"]], ["d1", "d2"])
        result = self.call(self.tool, change_code=planned["change_code"], **arguments)
        self.assertFalse(result.error, result.data)
        self.assertEqual(
            [(d.area_id, d.name_by_user, d.disabled_by) for d in self.devices],
            [(None, None, None), (None, None, None)],
        )
        # The command leaves out a field that already holds nothing.
        self.assertEqual(
            self.sent[0],
            {
                "id": 1,
                "type": "config/device_registry/update",
                "device_id": "d1",
                "area_id": None,
            },
        )

    def test_a_change_after_the_dry_run_refuses_the_code(self) -> None:
        arguments: dict[str, Any] = {
            "entity_ids": ["sensor.bench_power"],
            "fields": ["name"],
        }
        code = self.call(self.tool, **arguments).data["change_code"]
        self.entities[0].name = "Bench 2"
        result = self.call(self.tool, change_code=code, **arguments)
        self.assertTrue(result.error)
        self.assertIn("dry run", result.data["error"])
        self.assertEqual(self.entities[0].name, "Bench 2")
        self.assertEqual(self.record_files(), [])

    def test_a_field_that_only_entities_have_is_refused_for_a_device(self) -> None:
        result = self.call(self.tool, device_ids=["d1"], fields=["icon"])
        self.assertTrue(result.error)
        self.assertIn("icon", result.data["error"])

    def test_nothing_to_clear_is_refused(self) -> None:
        result = self.call(
            self.tool, entity_ids=["light.example_lamp"], fields=["name", "icon"]
        )
        self.assertTrue(result.error)
        self.assertIn("nothing to clear", result.data["error"])

    def test_entities_and_devices_together_are_refused(self) -> None:
        both = self.call(
            self.tool,
            entity_ids=["light.example_lamp"],
            device_ids=["d1"],
            fields=["area_id"],
        )
        none = self.call(self.tool, fields=["area_id"])
        self.assertTrue(both.error and none.error)

    def test_an_unknown_id_is_refused(self) -> None:
        result = self.call(self.tool, entity_ids=["sensor.gone"], fields=["name"])
        self.assertTrue(result.error)
        self.assertIn("sensor.gone", result.data["error"])

    def test_a_user_with_no_admin_right_changes_nothing(self) -> None:
        arguments: dict[str, Any] = {
            "entity_ids": ["light.example_lamp"],
            "fields": ["hidden_by"],
        }
        code = self.call(self.tool, **arguments).data["change_code"]
        result = self.call(self.tool, user="user-2", change_code=code, **arguments)
        self.assertTrue(result.error)
        self.assertEqual(self.entities[1].hidden_by, "user")
        self.assertEqual(self.record_files(), [])


class DeleteDeviceTest(RegistryCase):
    """config_tools__delete_device."""

    tool = tools.DeleteDeviceTool()

    def test_dry_run_lists_the_device_with_its_entities(self) -> None:
        result = self.call(self.tool, device_ids=["d1"])
        self.assertFalse(result.error, result.data)
        device = result.data["devices"][0]
        self.assertEqual(
            (device["id"], device["name"], device["integration"]),
            ("d1", "Plug A", "shelly"),
        )
        self.assertEqual(
            device["entities"], ["light.example_lamp", "sensor.bench_power"]
        )
        self.assertEqual(len(self.devices), 2)

    def test_the_change_code_deletes_the_device_with_a_record(self) -> None:
        code = self.call(self.tool, device_ids=["d1"]).data["change_code"]
        result = self.call(self.tool, device_ids=["d1"], change_code=code)
        self.assertFalse(result.error, result.data)
        self.assertEqual(result.data["deleted"], ["d1"])
        self.assertEqual([d.id for d in self.devices], ["d2"])
        self.assertEqual(
            self.sent,
            [{"id": 1, "type": "config/device_registry/remove", "device_id": "d1"}],
        )
        self.assertEqual(len(self.record_files()), 1)

    def test_an_integration_with_no_device_removal_is_refused_in_the_dry_run(
        self,
    ) -> None:
        result = self.call(self.tool, device_ids=["d2"])
        self.assertTrue(result.error)
        self.assertIn("bluetooth", result.data["error"])

    def test_a_refusal_by_the_integration_leaves_the_device(self) -> None:
        code = self.call(self.tool, device_ids=["d1"]).data["change_code"]
        self.integration_refuses = True
        result = self.call(self.tool, device_ids=["d1"], change_code=code)
        self.assertTrue(result.error)
        self.assertIn("rejected by integration", result.data["error"])
        self.assertEqual([d.id for d in self.devices], ["d1", "d2"])

    def test_a_change_after_the_dry_run_refuses_the_code(self) -> None:
        code = self.call(self.tool, device_ids=["d1"]).data["change_code"]
        self.entities.append(_entity("switch.plug_a", device_id="d1"))
        result = self.call(self.tool, device_ids=["d1"], change_code=code)
        self.assertTrue(result.error)
        self.assertEqual(len(self.devices), 2)

    def test_an_unknown_device_is_refused(self) -> None:
        result = self.call(self.tool, device_ids=["d9"])
        self.assertTrue(result.error)
        self.assertIn("d9", result.data["error"])


if __name__ == "__main__":
    unittest.main()
