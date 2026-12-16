"""The tools that clear registry fields and delete devices.

An MCP client sends a JSON null as the text "null" in some cases, so a tool of core's
config__ set cannot clear a field. These tools clear a field inside Home Assistant: they
send the UI's own commands config/entity_registry/update and
config/device_registry/update with None, which both commands take for each clearable
field, and a list for labels (components/config/entity_registry.py and
device_registry.py of 2026.12.2). The device delete sends the UI's command
config/device_registry/remove, which refuses a device whose config entry does not
support a device removal, or whose integration refuses it.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import datetime
from typing import Any

import probatio

from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er, llm
from homeassistant.helpers.llm import LLMContext, ToolResult

from .commands import async_change, async_send
from .const import DOMAIN, SHOW_TEXT, TOOL_PREFIX
from .definitions import WriteRefused
from .items import write_code
from .records import RECORD_FOLDER, RecordError, record, record_name, write_record
from .tools import CHANGE_CODE_TEXT, WRITES, CheckedTool

# The fields that each UI command takes None for, or an empty list for labels.
ENTITY_FIELDS = (
    "area_id",
    "device_class",
    "disabled_by",
    "hidden_by",
    "icon",
    "labels",
    "name",
)
DEVICE_FIELDS = ("area_id", "disabled_by", "labels", "name_by_user")
MAX_ITEMS = 50
FIELDS_KIND = "registry_fields"
DEVICE_KIND = "device"
STALE_TEXT = (
    "The change code is not the code of this change. Either an item changed after the "
    "dry run, or this call names other items or other fields than the dry run. Make a "
    "new dry run, and use its change code."
)
STILL_TEXT = "A dry run of this tool shows each item's state now."
IDS_TEXT = "The IDs, at most 50."
FIELDS_TEXT = (
    "The fields to clear. For an entity: area_id, device_class, disabled_by, hidden_by, "
    "icon, labels and name. For a device: area_id, disabled_by, labels and name_by_user. "
    "A cleared name, icon or device class falls back to the integration's own value, "
    "and a cleared area of an entity falls back to its device's area."
)


def _lock(hass: HomeAssistant) -> asyncio.Lock:
    """Return the one lock of this integration for the registry changes."""
    lock: asyncio.Lock = hass.data.setdefault(DOMAIN, {}).setdefault(
        "registry_change_lock", asyncio.Lock()
    )
    return lock


def _user(context: Context | None) -> str | None:
    return context.user_id if context else None


def _value(item: Any, field: str) -> Any:
    """Return a field's value as JSON: an enum as its value, labels as a sorted list."""
    value = getattr(item, field, None)
    if field == "labels":
        return sorted(value or ())
    return getattr(value, "value", value)


def _cleared(field: str) -> Any:
    return [] if field == "labels" else None


async def _async_record(
    hass: HomeAssistant,
    tool: str,
    context: Context | None,
    kind: str,
    key: str,
    before: Any,
    after: Any,
) -> str:
    """Write a change's record before the change, and return its path."""
    time = datetime.datetime.now(datetime.UTC)
    content = record(
        time=time,
        tool=tool,
        user_id=_user(context),
        kind=kind,
        key=key,
        before=before,
        after=after,
    )
    path: str = await hass.async_add_executor_job(
        write_record,
        hass.config.path(*RECORD_FOLDER),
        record_name(time, kind, key),
        content,
    )
    return path


async def _async_send_all(
    hass: HomeAssistant,
    context: Context | None,
    messages: list[dict[str, Any]],
    path: str,
) -> None:
    """Send each command. Only the first one's no-change error removes the record."""
    for index, message in enumerate(messages):
        if index == 0:
            await async_change(hass, _user(context), message, path, STILL_TEXT)
            continue
        try:
            await async_send(hass, _user(context), message)
        except WriteRefused as error:
            raise WriteRefused(
                f"{error} The commands before it changed their items. {STILL_TEXT} "
                f"The record stays at {path}."
            ) from error


@dataclass(frozen=True, slots=True)
class FieldPlan:
    """The items whose named fields hold a value, and the change code."""

    kind: str
    items: list[dict[str, Any]]
    code: str


def plan_fields(hass: HomeAssistant, arguments: dict[str, Any]) -> FieldPlan:
    """Return each named item with its named fields now and after, and change nothing."""
    entity_ids: list[str] = arguments.get("entity_ids") or []
    device_ids: list[str] = arguments.get("device_ids") or []
    if bool(entity_ids) == bool(device_ids):
        raise WriteRefused("Give entity_ids or device_ids: one of them, not both.")
    kind = "entity" if entity_ids else "device"
    allowed = ENTITY_FIELDS if entity_ids else DEVICE_FIELDS
    fields = sorted(set(arguments["fields"]))
    wrong = [field for field in fields if field not in allowed]
    if not fields or wrong:
        raise WriteRefused(
            f"A {kind} has no clearable field {', '.join(wrong) or '(none given)'}. "
            f"The clearable fields of a {kind}: {', '.join(allowed)}."
        )
    ids = list(dict.fromkeys(entity_ids or device_ids))
    if len(ids) > MAX_ITEMS:
        raise WriteRefused(f"A call names at most {MAX_ITEMS} items.")
    registry: Any = er.async_get(hass) if entity_ids else dr.async_get(hass)
    missing = [item_id for item_id in ids if registry.async_get(item_id) is None]
    if missing:
        raise WriteRefused(f"No {kind} has the ID {', '.join(missing)}.")
    items: list[dict[str, Any]] = []
    for item_id in ids:
        item = registry.async_get(item_id)
        now = {
            field: _value(item, field)
            for field in fields
            if _value(item, field) not in (None, [])
        }
        if now:
            items.append(
                {"id": item_id, "now": now, "after": {f: _cleared(f) for f in now}}
            )
    if not items:
        raise WriteRefused(
            "Each named field holds no value already, so there is nothing to clear."
        )
    code = write_code(
        {"kind": kind, "items": [{"id": i["id"], "now": i["now"]} for i in items]},
        {"fields": fields},
    )
    return FieldPlan(kind=kind, items=items, code=code)


async def async_clear_fields(
    hass: HomeAssistant,
    arguments: dict[str, Any],
    code: str,
    *,
    tool: str,
    context: Context | None,
) -> tuple[FieldPlan, str]:
    """Clear the fields with the UI's update command, when the code fits the plan."""
    async with _lock(hass):
        plan = plan_fields(hass, arguments)
        if code != plan.code:
            raise WriteRefused(STALE_TEXT)
        path = await _async_record(
            hass,
            tool,
            context,
            FIELDS_KIND,
            plan.items[0]["id"],
            [{"id": i["id"], **i["now"]} for i in plan.items],
            [{"id": i["id"], **i["after"]} for i in plan.items],
        )
        key = f"{plan.kind}_id"
        messages = [
            {"type": f"config/{plan.kind}_registry/update", key: i["id"], **i["after"]}
            for i in plan.items
        ]
        await _async_send_all(hass, context, messages, path)
    return plan, path


@dataclass(frozen=True, slots=True)
class DevicePlan:
    """The devices to delete, and the change code."""

    devices: list[dict[str, Any]]
    code: str


def plan_devices(hass: HomeAssistant, device_ids: list[str]) -> DevicePlan:
    """Return each device with its integration and entities, and change nothing."""
    ids = list(dict.fromkeys(device_ids))
    if not ids or len(ids) > MAX_ITEMS:
        raise WriteRefused(f"Name 1 to {MAX_ITEMS} devices.")
    registry = dr.async_get(hass)
    missing = [device_id for device_id in ids if registry.async_get(device_id) is None]
    if missing:
        raise WriteRefused(f"No device has the ID {', '.join(missing)}.")
    entities = er.async_get(hass)
    devices: list[dict[str, Any]] = []
    no_removal: list[str] = []
    for device_id in ids:
        device: Any = registry.async_get(device_id)
        entry_id = device.config_entry_id
        entry = hass.config_entries.async_get_entry(entry_id) if entry_id else None
        domain = entry.domain if entry else None
        if entry is None or not entry.supports_remove_device:
            no_removal.append(f"{device_id} ({domain or 'no config entry'})")
        devices.append(
            {
                "id": device_id,
                "name": device.name_by_user or device.name,
                "manufacturer": device.manufacturer,
                "model": device.model,
                "integration": domain,
                "entities": sorted(
                    entity.entity_id
                    for entity in er.async_entries_for_device(
                        entities, device_id, include_disabled_entities=True
                    )
                ),
            }
        )
    if no_removal:
        raise WriteRefused(
            "Home Assistant deletes a device only when its integration supports a "
            "device removal, and these devices' integrations do not: "
            f"{', '.join(no_removal)}."
        )
    return DevicePlan(devices=devices, code=write_code({"devices": devices}, None))


async def async_delete_devices(
    hass: HomeAssistant,
    device_ids: list[str],
    code: str,
    *,
    tool: str,
    context: Context | None,
) -> tuple[DevicePlan, list[str], str]:
    """Delete the devices with the UI's remove command, when the code fits the plan."""
    async with _lock(hass):
        plan = plan_devices(hass, device_ids)
        if code != plan.code:
            raise WriteRefused(STALE_TEXT)
        path = await _async_record(
            hass, tool, context, DEVICE_KIND, plan.devices[0]["id"], plan.devices, None
        )
        messages = [
            {"type": "config/device_registry/remove", "device_id": d["id"]}
            for d in plan.devices
        ]
        try:
            await _async_send_all(hass, context, messages, path)
        except WriteRefused as error:
            left = [
                d["id"] for d in plan.devices if dr.async_get(hass).async_get(d["id"])
            ]
            raise WriteRefused(
                f"{error} The registry still holds the devices {', '.join(left)}."
            ) from error
    deleted = [
        d["id"] for d in plan.devices if not dr.async_get(hass).async_get(d["id"])
    ]
    return plan, deleted, path


def _refused(error: Exception) -> ToolResult:
    data: dict[str, Any] = {"error": str(error)}
    return ToolResult(data=data, error=True)


class ClearRegistryFieldsTool(CheckedTool):
    """Clear named fields of entities or devices in their registries."""

    name = f"{TOOL_PREFIX}clear_registry_fields"
    title = "Clear registry fields"
    description = (
        "Clears named fields of entities or of devices in Home Assistant's registries, "
        "as the UI's settings dialogs do when a field is emptied: an area, a name, an "
        "icon, a device class, a disabled or hidden state, or the labels. Give "
        "entity_ids or device_ids, not both. A call with no change code is a dry run: "
        "it changes nothing, and returns each item's fields now and after, and a "
        "change code. To clear them, call again with the same items, the same fields "
        "and that change code. The call is refused when an item changed after the dry "
        "run. A record file keeps each field's value from before the change. "
        + SHOW_TEXT
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = probatio.Schema(
        {
            probatio.Optional("entity_ids", description=IDS_TEXT): [str],
            probatio.Optional("device_ids", description=IDS_TEXT): [str],
            probatio.Required("fields", description=FIELDS_TEXT): [str],
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Plan the clear, and make it when the call holds the plan's change code."""
        code: str | None = arguments.get("change_code")
        try:
            if code is None:
                plan = plan_fields(hass, arguments)
                planned: dict[str, Any] = {
                    "dry_run": True,
                    "kind": plan.kind,
                    "items": plan.items,
                    "change_code": plan.code,
                    "next": f"{SHOW_TEXT} To clear these fields, call this tool again "
                    f"with the same items and fields and change_code {plan.code!r}.",
                }
                return ToolResult(data=planned)
            plan, path = await async_clear_fields(
                hass, arguments, code, tool=self.name, context=llm_context.context
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        registry: Any = (
            er.async_get(hass) if plan.kind == "entity" else dr.async_get(hass)
        )
        items = [
            {
                "id": i["id"],
                "before": i["now"],
                "after": {f: _value(registry.async_get(i["id"]), f) for f in i["now"]},
            }
            for i in plan.items
        ]
        done = all(item["after"] == i["after"] for item, i in zip(items, plan.items))
        data: dict[str, Any] = {"done": done, "items": items, "record": path}
        if not done:
            data["error"] = (
                "A field holds another value than the clear set. The record holds each "
                "value from before."
            )
        return ToolResult(data=data, error=not done)


class DeleteDeviceTool(CheckedTool):
    """Delete devices, as the UI's Delete in a device's page does."""

    name = f"{TOOL_PREFIX}delete_device"
    title = "Delete devices"
    description = (
        "Deletes devices from Home Assistant's device registry with their entities, "
        "as the UI's Delete on a device's page does. Home Assistant deletes a device "
        "only when its integration supports a device removal and agrees, and the tool "
        "gives the integration's refusal. A call with no change code is a dry run: it "
        "changes nothing, and returns each device with its integration, its entities "
        "and a change code. To delete them, call again with the same devices and that "
        "change code. The call is refused when a device or its entities changed after "
        "the dry run. A record file keeps each device's fields from before. "
        + SHOW_TEXT
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = probatio.Schema(
        {
            probatio.Required("device_ids", description=IDS_TEXT): [str],
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Plan the delete, and make it when the call holds the plan's change code."""
        device_ids: list[str] = arguments["device_ids"]
        code: str | None = arguments.get("change_code")
        try:
            if code is None:
                plan = plan_devices(hass, device_ids)
                planned: dict[str, Any] = {
                    "dry_run": True,
                    "devices": plan.devices,
                    "change_code": plan.code,
                    "next": f"{SHOW_TEXT} To delete these devices, call this tool again "
                    f"with the same device_ids and change_code {plan.code!r}.",
                }
                return ToolResult(data=planned)
            plan, deleted, path = await async_delete_devices(
                hass, device_ids, code, tool=self.name, context=llm_context.context
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        data: dict[str, Any] = {"deleted": deleted, "record": path}
        if len(deleted) != len(plan.devices):
            data["error"] = "The registry still holds a device that the call deleted."
        return ToolResult(data=data, error=len(deleted) != len(plan.devices))


def registry_change_tools() -> list[llm.Tool]:
    """Return one instance of each registry change tool."""
    return [ClearRegistryFieldsTool(), DeleteDeviceTool()]
