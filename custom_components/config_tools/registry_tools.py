"""Three tools that read Home Assistant's registries: devices, users and entities.

The device list reads the device registry with filter criteria, so a caller finds a
device by a connection or an identifier also when the device has no entity. The user
list reads the users and the person that each user belongs to. The entity list reads
the entity registry with filter criteria, and on request its deleted entries, which
core keeps so that a returning entity gets its settings back, and each entity's
automatic ID from the UI's command config/entity_registry/get_automatic_entity_ids
(components/config/entity_registry.py in 2026.12.2). No tool changes anything, and
the user list returns no credential and no token.
"""

from __future__ import annotations

import datetime
from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    floor_registry as fr,
    label_registry as lr,
    llm,
)
from homeassistant.helpers.llm import LLMContext, ToolResult

from .commands import async_send
from .const import DOMAIN, TOOL_PREFIX
from .definitions import WriteRefused
from .tools import READS, CheckedTool

DEVICE_LIMIT = 200
ENTITY_LIMIT = 200
# The entity_category filter's value for an entity with no category.
NO_CATEGORY = "none"
ENTITY_TEXTS = {
    "name": (
        "Text in the entity ID or in a name, with no regard to case: the name that a "
        "user gave, the integration's name, or the name that the state shows."
    ),
    "domain": "The entity's domain, such as sensor.",
    "integration": "The integration that gives the entity, such as esphome.",
    "device_id": "The entity's device, by its ID.",
    "area": (
        "The entity's area, by its ID or its name, with no regard to case. An entity "
        "with no area of its own is in its device's area."
    ),
    "floor": (
        "The floor that holds the entity's area, by its ID or its name, with no regard "
        "to case."
    ),
    "label": "One label on the entity, by its ID or its name, with no regard to case.",
    "entity_category": (
        f"The entity category: config, diagnostic, or {NO_CATEGORY} for an entity with "
        "no category."
    ),
    "device_class": (
        "The device class, the one that a user set or else the integration's, such as "
        "power."
    ),
    "unit": "The unit of measurement in the registry, such as W.",
    "hidden": "True for hidden entities only, false for visible entities only.",
    "disabled": "True for disabled entities only, false for enabled entities only.",
    "include_deleted": (
        "True to add the deleted entries that core keeps, after the entities. A "
        "deleted entry keeps no device, no category and no unit, so a filter on one "
        "of them leaves it out."
    ),
    "include_automatic_id": (
        "True to add to each entity the entity ID that core would give it now, as the "
        "UI's entity dialog shows it when it resets an ID that a user changed."
    ),
    "limit": (
        f"The most entries to return, from 1 to 1000. The default is {ENTITY_LIMIT}."
    ),
}
DEVICE_TEXTS = {
    "name": (
        "Text in the device's name, with no regard to case. The name is the one that a "
        "user gave, else the integration's name."
    ),
    "connection": (
        "A connection's type or value, such as mac or a MAC address, with no regard "
        "to case. A Bluetooth device with no entity has its address here."
    ),
    "identifier": (
        "An identifier's domain or value, such as shelly or A1B2C3, with no regard to "
        "case."
    ),
    "manufacturer": "Text in the manufacturer, with no regard to case.",
    "model": "Text in the model or the model ID, with no regard to case.",
    "integration": "The domain that the device's config entry holds, such as shelly.",
    "config_entry": "The device's config entry ID.",
    "area": "The device's area, by its ID or its name, with no regard to case.",
    "floor": (
        "The floor that holds the device's area, by its ID or its name, with no regard "
        "to case."
    ),
    "label": "One label on the device, by its ID or its name, with no regard to case.",
    "via_device": "The device that this device connects through, by its ID.",
    "has_entities": (
        "True for devices with at least one entity, disabled entities included, and "
        "false for devices with none."
    ),
    "disabled": "True for disabled devices only, false for enabled devices only.",
    "limit": (
        f"The most devices to return, from 1 to 1000. The default is {DEVICE_LIMIT}."
    ),
}
USER_TEXTS = {
    "name": "Text in the user's name, with no regard to case.",
    "active": "True for active users only, false for inactive users only.",
    "include_system": (
        "True to include the users that Home Assistant made for itself. By default "
        "the list leaves them out."
    ),
}


def _folded(value: Any) -> str:
    return str(value).casefold() if value is not None else ""


def _contains(given: str | None, *values: Any) -> bool:
    """Return whether no text is given, or one value holds it, with no regard to case."""
    if given is None:
        return True
    return any(given.casefold() in _folded(value) for value in values if value)


def _pair_matches(given: str | None, pairs: Any) -> bool:
    """Return whether no text is given, or a pair's first or second part equals it."""
    if given is None:
        return True
    wanted = given.casefold()
    return any(wanted in (_folded(first), _folded(second)) for first, second in pairs)


def _named_item(item: Any, id_attribute: str) -> dict[str, Any] | None:
    if item is None:
        return None
    return {"id": getattr(item, id_attribute), "name": item.name}


def _id_or_name(given: str | None, item: dict[str, Any] | None) -> bool:
    if given is None:
        return True
    if item is None:
        return False
    return given.casefold() in (_folded(item["id"]), _folded(item["name"]))


def _device_row(hass: HomeAssistant, device: Any) -> dict[str, Any]:
    """Return one device as the list shows it."""
    area = ar.async_get(hass).async_get_area(device.area_id) if device.area_id else None
    floor = None
    if area is not None and area.floor_id:
        floor = fr.async_get(hass).async_get_floor(area.floor_id)
    labels = lr.async_get(hass)
    entry = None
    if device.config_entry_id:
        found = hass.config_entries.async_get_entry(device.config_entry_id)
        if found is not None:
            entry = {"id": found.entry_id, "domain": found.domain, "title": found.title}
    return {
        "id": device.id,
        "name": device.name_by_user or device.name,
        "name_by_user": device.name_by_user,
        "integration_name": device.name,
        "manufacturer": device.manufacturer,
        "model": device.model,
        "model_id": device.model_id,
        "connections": sorted([list(pair) for pair in device.connections]),
        "identifiers": sorted([list(pair) for pair in device.identifiers]),
        "area": _named_item(area, "id"),
        "floor": _named_item(floor, "floor_id"),
        "labels": [
            _named_item(labels.async_get_label(label), "label_id")
            or {"id": label, "name": None}
            for label in sorted(device.labels)
        ],
        "config_entry": entry,
        "via_device_id": device.via_device_id,
        "disabled_by": str(device.disabled_by) if device.disabled_by else None,
        "entry_type": str(device.entry_type) if device.entry_type else None,
        "entities": len(
            er.async_entries_for_device(
                er.async_get(hass), device.id, include_disabled_entities=True
            )
        ),
    }


def _device_wanted(device: Any, row: dict[str, Any], arguments: dict[str, Any]) -> bool:
    """Return whether one device passes each filter that the call sets."""
    entry = row["config_entry"] or {}
    checks = [
        _contains(arguments.get("name"), row["name"], device.name),
        _pair_matches(arguments.get("connection"), device.connections),
        _pair_matches(arguments.get("identifier"), device.identifiers),
        _contains(arguments.get("manufacturer"), device.manufacturer),
        _contains(arguments.get("model"), device.model, device.model_id),
        arguments.get("integration") in (None, entry.get("domain")),
        arguments.get("config_entry") in (None, entry.get("id")),
        _id_or_name(arguments.get("area"), row["area"]),
        _id_or_name(arguments.get("floor"), row["floor"]),
        arguments.get("label") is None
        or any(_id_or_name(arguments["label"], label) for label in row["labels"]),
        arguments.get("via_device") in (None, device.via_device_id),
        arguments.get("has_entities") in (None, row["entities"] > 0),
        arguments.get("disabled") in (None, device.disabled_by is not None),
    ]
    return all(checks)


class ListDevicesTool(CheckedTool):
    """Return the devices in the device registry that pass the filters."""

    name = f"{TOOL_PREFIX}list_devices"
    title = "List devices"
    description = (
        "Lists the devices in Home Assistant's device registry, also devices with no "
        "entity, such as a Bluetooth device. Each filter that the call sets must hold. "
        "Each device has its ID, its names, its manufacturer and model, its connections "
        "and identifiers, its area and floor, its labels, its config entry with the "
        "integration's domain, the device that it connects through, whether it is "
        "disabled, and its count of entities. The result also holds the count of all "
        "devices that pass the filters."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            **{
                probatio.Optional(key, description=DEVICE_TEXTS[key]): str
                for key in (
                    "name",
                    "connection",
                    "identifier",
                    "manufacturer",
                    "model",
                    "integration",
                    "config_entry",
                    "area",
                    "floor",
                    "label",
                    "via_device",
                )
            },
            probatio.Optional(
                "has_entities", description=DEVICE_TEXTS["has_entities"]
            ): bool,
            probatio.Optional("disabled", description=DEVICE_TEXTS["disabled"]): bool,
            probatio.Optional("limit", description=DEVICE_TEXTS["limit"]): probatio.All(
                int, probatio.Range(min=1, max=1000)
            ),
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Read the device registry, and return each device that passes the filters."""
        limit: int = arguments.get("limit", DEVICE_LIMIT)
        rows: list[dict[str, Any]] = []
        count = 0
        # Iterating DeviceRegistry.devices yields each DeviceEntry. Core 2026.12 reports a
        # mapping use of it, such as .values(), as deprecated.
        for device in dr.async_get(hass).devices:
            row = _device_row(hass, device)
            if not _device_wanted(device, row, arguments):
                continue
            count += 1
            if len(rows) < limit:
                rows.append(row)
        data: dict[str, Any] = {"devices": rows, "count": count}
        return ToolResult(data=data)


class ListUsersTool(CheckedTool):
    """Return Home Assistant's users, with no credential."""

    name = f"{TOOL_PREFIX}list_users"
    title = "List users"
    description = (
        "Lists Home Assistant's users: each user's ID, name, whether the user is "
        "active, an administrator, the owner, a user that Home Assistant made for "
        "itself, and a user who can log in from the local network only, the user's "
        "groups, and the person entity that belongs to the user. The tool returns no "
        "credential and no token. It changes nothing: a user's removal stays in the "
        "UI."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            probatio.Optional("name", description=USER_TEXTS["name"]): str,
            probatio.Optional("active", description=USER_TEXTS["active"]): bool,
            probatio.Optional(
                "include_system", description=USER_TEXTS["include_system"]
            ): bool,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Read the users and the persons, and return each user that passes the filters."""
        persons: dict[str, dict[str, Any]] = {}
        for state in hass.states.async_all("person"):
            user_id = state.attributes.get("user_id")
            if user_id:
                persons[user_id] = {"entity_id": state.entity_id, "name": state.name}
        rows: list[dict[str, Any]] = []
        for user in await hass.auth.async_get_users():
            if user.system_generated and arguments.get("include_system") is not True:
                continue
            if not _contains(arguments.get("name"), user.name):
                continue
            if arguments.get("active") not in (None, user.is_active):
                continue
            rows.append(
                {
                    "id": user.id,
                    "name": user.name,
                    "is_active": user.is_active,
                    "is_admin": user.is_admin,
                    "is_owner": user.is_owner,
                    "system_generated": user.system_generated,
                    "local_only": user.local_only,
                    "groups": [group.id for group in user.groups],
                    "person": persons.get(user.id),
                }
            )
        data: dict[str, Any] = {"users": rows, "count": len(rows)}
        return ToolResult(data=data)


def _enum_text(value: Any) -> str | None:
    """Return an enum or a text as its text, and each other value as None.

    A deleted entry that an older core stored can hold core's UNDEFINED for its
    disabled and hidden state (helpers/entity_registry.py in 2026.12.2).
    """
    return str(value) if isinstance(value, str) else None


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime.datetime) else None


def _labels(hass: HomeAssistant, labels: Any) -> list[dict[str, Any]]:
    registry = lr.async_get(hass)
    return [
        _named_item(registry.async_get_label(label), "label_id")
        or {"id": label, "name": None}
        for label in sorted(labels or ())
    ]


def _area_and_floor(
    hass: HomeAssistant, area_id: str | None
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Return an area and its floor, each as an ID and a name, or None."""
    if not area_id:
        return None, None
    area = ar.async_get(hass).async_get_area(area_id)
    if area is None:
        return {"id": area_id, "name": None}, None
    floor = fr.async_get(hass).async_get_floor(area.floor_id) if area.floor_id else None
    return _named_item(area, "id"), _named_item(floor, "floor_id")


def _entity_row(hass: HomeAssistant, entry: Any) -> dict[str, Any]:
    """Return one entity registry entry as the list shows it."""
    device = dr.async_get(hass).async_get(entry.device_id) if entry.device_id else None
    area_id = entry.area_id or (device.area_id if device is not None else None)
    area, floor = _area_and_floor(hass, area_id)
    state = hass.states.get(entry.entity_id)
    shown = getattr(state, "name", None) if state is not None else None
    device_row = None
    if entry.device_id:
        device_row = {
            "id": entry.device_id,
            "name": (device.name_by_user or device.name)
            if device is not None
            else None,
        }
    return {
        "entity_id": entry.entity_id,
        "name": shown or entry.name or entry.original_name,
        "name_by_user": entry.name,
        "original_name": entry.original_name,
        "integration": entry.platform,
        "unique_id": entry.unique_id,
        "config_entry_id": entry.config_entry_id,
        "device": device_row,
        "area": area,
        "area_from_device": entry.area_id is None and area is not None,
        "floor": floor,
        "labels": _labels(hass, entry.labels),
        "entity_category": _enum_text(entry.entity_category),
        "device_class": entry.device_class or entry.original_device_class,
        "unit": entry.unit_of_measurement,
        "disabled_by": _enum_text(entry.disabled_by),
        "hidden_by": _enum_text(entry.hidden_by),
    }


def _deleted_row(
    hass: HomeAssistant, entry: Any
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Return one deleted entry as the list shows it, and its area's floor."""
    area, floor = _area_and_floor(hass, entry.area_id)
    orphaned = entry.orphaned_timestamp
    row = {
        "entity_id": entry.entity_id,
        "deleted": True,
        "integration": entry.platform,
        "unique_id": entry.unique_id,
        "config_entry_id": entry.config_entry_id,
        "name_by_user": entry.name,
        "area": area,
        "labels": _labels(hass, entry.labels),
        "device_class": entry.device_class,
        "disabled_by": _enum_text(entry.disabled_by),
        "hidden_by": _enum_text(entry.hidden_by),
        "created_at": _iso(entry.created_at),
        "modified_at": _iso(entry.modified_at),
        "orphaned_at": (
            datetime.datetime.fromtimestamp(orphaned, datetime.UTC).isoformat()
            if orphaned is not None
            else None
        ),
    }
    return row, floor


def _entity_wanted(
    row: dict[str, Any], floor: dict[str, Any] | None, arguments: dict[str, Any]
) -> bool:
    """Return whether one entry passes each filter that the call sets.

    A deleted entry has no device, category or unit, so a filter on one of them
    leaves it out.
    """
    deleted = row.get("deleted") is True
    device = row.get("device") or {}
    category = arguments.get("entity_category")
    checks = [
        _contains(
            arguments.get("name"),
            row["entity_id"],
            row.get("name"),
            row.get("name_by_user"),
            row.get("original_name"),
        ),
        arguments.get("domain") in (None, row["entity_id"].partition(".")[0]),
        arguments.get("integration") in (None, row["integration"]),
        arguments.get("device_id") in (None, device.get("id")),
        _id_or_name(arguments.get("area"), row["area"]),
        _id_or_name(arguments.get("floor"), floor),
        arguments.get("label") is None
        or any(_id_or_name(arguments["label"], label) for label in row["labels"]),
        category is None
        or (
            not deleted
            and row["entity_category"]
            == (None if category == NO_CATEGORY else category)
        ),
        arguments.get("device_class") in (None, row["device_class"]),
        "unit" not in arguments or (not deleted and row["unit"] == arguments["unit"]),
        arguments.get("hidden") in (None, row["hidden_by"] is not None),
        arguments.get("disabled") in (None, row["disabled_by"] is not None),
    ]
    return all(checks)


class ListEntitiesTool(CheckedTool):
    """Return the entities in the entity registry that pass the filters."""

    name = f"{TOOL_PREFIX}list_entities"
    title = "List entities"
    description = (
        "Lists the entities in Home Assistant's entity registry. Each filter that the "
        "call sets must hold. Each entity has its ID, its names, its integration, its "
        "unique ID and config entry, its device, its area and floor, its labels, its "
        "entity category, device class and unit, and whether it is disabled or "
        "hidden. On request, the list adds the deleted entries that core keeps, each "
        "with its integration, unique ID and times, and each entity's automatic ID: "
        "the ID that core would give it now. The result also holds the count of all "
        "entries that pass the filters."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            **{
                probatio.Optional(key, description=ENTITY_TEXTS[key]): str
                for key in (
                    "name",
                    "domain",
                    "integration",
                    "device_id",
                    "area",
                    "floor",
                    "label",
                    "entity_category",
                    "device_class",
                    "unit",
                )
            },
            **{
                probatio.Optional(key, description=ENTITY_TEXTS[key]): bool
                for key in (
                    "hidden",
                    "disabled",
                    "include_deleted",
                    "include_automatic_id",
                )
            },
            probatio.Optional("limit", description=ENTITY_TEXTS["limit"]): probatio.All(
                int, probatio.Range(min=1, max=1000)
            ),
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Read the entity registry, and return each entry that passes the filters."""
        registry = er.async_get(hass)
        rows = sorted(
            (
                row
                for row in (
                    _entity_row(hass, entry) for entry in registry.entities.values()
                )
                if _entity_wanted(row, row["floor"], arguments)
            ),
            key=lambda row: str(row["entity_id"]),
        )
        if arguments.get("include_deleted") is True:
            deleted = [
                row
                for row, floor in (
                    _deleted_row(hass, entry)
                    for entry in registry.deleted_entities.values()
                )
                if _entity_wanted(row, floor, arguments)
            ]
            rows += sorted(deleted, key=lambda row: str(row["entity_id"]))
        limit: int = arguments.get("limit", ENTITY_LIMIT)
        shown = rows[:limit]
        if arguments.get("include_automatic_id") is True:
            live = [row["entity_id"] for row in shown if "deleted" not in row]
            automatic: dict[str, Any] = {}
            if live:
                context = llm_context.context
                try:
                    automatic = await async_send(
                        hass,
                        context.user_id if context else None,
                        {
                            "type": "config/entity_registry/get_automatic_entity_ids",
                            "entity_ids": live,
                        },
                    )
                except WriteRefused as error:
                    return ToolResult(data={"error": str(error)}, error=True)
            for row in shown:
                if "deleted" not in row:
                    row["automatic_entity_id"] = automatic.get(row["entity_id"])
        data: dict[str, Any] = {
            "entities": shown,
            "count": len(rows),
            "limited": len(rows) > limit,
        }
        return ToolResult(data=data)


def registry_tools() -> list[llm.Tool]:
    """Return one instance of each tool that reads the registries."""
    return [ListDevicesTool(), ListUsersTool(), ListEntitiesTool()]
