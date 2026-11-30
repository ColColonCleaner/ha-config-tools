"""Read and change the automations that the UI of Home Assistant edits.

The automation editor of the UI keeps its automations in one file, automations.yaml in
the configuration folder, as a list of items with an ID. An automation of another YAML
file, such as a package, is not in that file, and the UI cannot edit it.

A change follows what the editor's endpoint of Home Assistant does: Home Assistant
validates the configuration, the file gets its new content in one step, and Home
Assistant loads the one automation again. Before the file changes, a record of the item
goes to the disk.

The editor's endpoint holds a lock of its own, which this module cannot take. So a
change here holds the lock of this integration, reads the file under it, and writes
only when the item is as the caller saw it. A save in the UI at the same moment can
still lose against it.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import datetime
import os
from typing import Any

import probatio

from homeassistant.components.automation.config import async_validate_config_item
from homeassistant.config import AUTOMATION_CONFIG_PATH
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util.file import write_utf8_file_atomic
from homeassistant.util.yaml import dump, load_yaml

from .const import DOMAIN
from .items import (
    AUTOMATION_KEY_ORDER,
    find_by_id,
    new_key,
    ordered_item,
    put_item,
    remove_item,
    write_code,
)
from .records import RECORD_FOLDER, record, record_name, write_record

AUTOMATION_DOMAIN = "automation"
ENTITY_ID_PREFIX = f"{AUTOMATION_DOMAIN}."
RELOAD = "reload"
LOCK_KEY = "automation_lock"


class WriteRefused(Exception):
    """A change that this module does not make. The message is for the caller."""


@dataclass(frozen=True, slots=True)
class Automation:
    """One automation of the UI's file."""

    # The automation's ID in the file, which is also its unique ID in the entity registry.
    key: str
    # The entity of the automation, or None while Home Assistant holds no entity for it.
    entity_id: str | None
    # The item as the file holds it.
    config: dict[str, Any]
    # The item as YAML text, as the editor of the UI shows it.
    yaml: str


@dataclass(frozen=True, slots=True)
class Change:
    """One change of one automation, as a dry run sees it."""

    key: str
    entity_id: str | None
    # The item as the file holds it now, or None for an automation that does not exist.
    now: dict[str, Any] | None
    # The item as the file will hold it, or None for a delete.
    new: dict[str, Any] | None
    # The change code that a write of this change takes.
    code: str


@dataclass(frozen=True, slots=True)
class Applied:
    """A change that is made."""

    key: str
    entity_id: str | None
    # The item as the file holds it after the change, or None after a delete.
    after: dict[str, Any] | None
    # The state of the automation's entity after the change, or None with no entity.
    state: str | None
    # The path of the record file that holds the item before and after the change.
    record_path: str


def text_of(item: dict[str, Any] | None) -> str | None:
    """Return an item as YAML text, as the editor of the UI shows it. None stays None."""
    return None if item is None else str(dump(item))


def _read_items(path: str) -> list[Any]:
    """Return the items of the file. A file that does not exist holds no item."""
    if not os.path.isfile(path):
        return []
    content = load_yaml(path)
    return content if isinstance(content, list) else []


def _write_items(path: str, items: list[Any]) -> None:
    """Give the file its new content in one step. The text exists before the file opens."""
    write_utf8_file_atomic(path, dump(items))


async def _async_items(hass: HomeAssistant) -> list[Any]:
    path = hass.config.path(AUTOMATION_CONFIG_PATH)
    items: list[Any] = await hass.async_add_executor_job(_read_items, path)
    return items


def _entity_id(hass: HomeAssistant, key: str) -> str | None:
    found: str | None = er.async_get(hass).async_get_entity_id(
        AUTOMATION_DOMAIN, AUTOMATION_DOMAIN, key
    )
    return found


def _lock(hass: HomeAssistant) -> asyncio.Lock:
    """Return the one lock of this integration for the automation file."""
    lock: asyncio.Lock = hass.data.setdefault(DOMAIN, {}).setdefault(
        LOCK_KEY, asyncio.Lock()
    )
    return lock


def automation_key(hass: HomeAssistant, automation: str) -> str | None:
    """Return the ID of an automation from its entity ID or from its ID.

    An entity ID that the entity registry does not hold as an automation gives None.
    """
    if not automation.startswith(ENTITY_ID_PREFIX):
        return automation
    entry = er.async_get(hass).async_get(automation)
    if entry is None or entry.platform != AUTOMATION_DOMAIN:
        return None
    return str(entry.unique_id)


async def async_get_automation(
    hass: HomeAssistant, automation: str
) -> Automation | None:
    """Return the automation with this entity ID or this ID, or None.

    None means that the UI's file holds no such item.
    """
    key = automation_key(hass, automation)
    if key is None:
        return None
    config = find_by_id(await _async_items(hass), key)
    if config is None:
        return None
    return Automation(
        key=key, entity_id=_entity_id(hass, key), config=config, yaml=str(dump(config))
    )


async def _async_plan_save(
    hass: HomeAssistant, automation: str | None, config: dict[str, Any]
) -> tuple[Change, list[Any]]:
    """Return the change of a save, and the items of the file as they are now."""
    key = new_key() if automation is None else automation_key(hass, automation)
    if key is None:
        raise WriteRefused(f"The entity registry holds no automation {automation!r}.")
    try:
        await async_validate_config_item(hass, key, config)
    except (probatio.Invalid, HomeAssistantError) as error:
        raise WriteRefused(
            f"Home Assistant refuses the configuration: {error}"
        ) from error
    items = await _async_items(hass)
    now = find_by_id(items, key)
    new = ordered_item(key, config, AUTOMATION_KEY_ORDER)
    change = Change(
        key=key,
        entity_id=_entity_id(hass, key),
        now=now,
        new=new,
        code=write_code(now, new),
    )
    return change, items


async def _async_plan_delete(
    hass: HomeAssistant, automation: str
) -> tuple[Change, list[Any]]:
    """Return the change of a delete, and the items of the file as they are now."""
    key = automation_key(hass, automation)
    items = await _async_items(hass)
    now = None if key is None else find_by_id(items, key)
    if key is None or now is None:
        raise WriteRefused(
            f"The automation file of the UI holds no automation {automation!r}."
        )
    change = Change(
        key=key,
        entity_id=_entity_id(hass, key),
        now=now,
        new=None,
        code=write_code(now, None),
    )
    return change, items


async def async_plan_save(
    hass: HomeAssistant, automation: str | None, config: dict[str, Any]
) -> Change:
    """Return what a save would change, and change nothing.

    With no automation named, the change is a new automation with a new ID.
    """
    return (await _async_plan_save(hass, automation, config))[0]


async def async_plan_delete(hass: HomeAssistant, automation: str) -> Change:
    """Return what a delete would change, and change nothing."""
    return (await _async_plan_delete(hass, automation))[0]


async def _async_record(
    hass: HomeAssistant, tool: str, context: Context | None, change: Change
) -> str:
    """Write the record of a change that is about to happen, and return its path."""
    now = datetime.datetime.now(datetime.UTC)
    content = record(
        time=now,
        tool=tool,
        user_id=context.user_id if context else None,
        kind=AUTOMATION_DOMAIN,
        key=change.key,
        before=change.now,
        after=change.new,
    )
    folder = hass.config.path(*RECORD_FOLDER)
    name = record_name(now, AUTOMATION_DOMAIN, change.key)
    path: str = await hass.async_add_executor_job(write_record, folder, name, content)
    return path


def _check_code(change: Change, code: str) -> None:
    if code != change.code:
        raise WriteRefused(
            "The change code is not the code of this change. Either the automation "
            "changed after the dry run, or this call names another content than the "
            "dry run. Make a new dry run, and use its change code."
        )


async def _async_applied(hass: HomeAssistant, key: str, record_path: str) -> Applied:
    """Read the automation again, and return what Home Assistant holds now."""
    after = find_by_id(await _async_items(hass), key)
    entity_id = _entity_id(hass, key)
    state = hass.states.get(entity_id) if entity_id else None
    return Applied(
        key=key,
        entity_id=entity_id,
        after=after,
        state=None if state is None else str(state.state),
        record_path=record_path,
    )


async def async_save(
    hass: HomeAssistant,
    automation: str,
    config: dict[str, Any],
    code: str,
    *,
    tool: str,
    context: Context | None,
) -> Applied:
    """Save one automation, when the code is the change code of this change.

    The file changes under the lock, after the record. Home Assistant then loads the one
    automation again, as it does after a save in the editor of the UI.
    """
    async with _lock(hass):
        change, items = await _async_plan_save(hass, automation, config)
        _check_code(change, code)
        assert change.new is not None
        record_path = await _async_record(hass, tool, context, change)
        path = hass.config.path(AUTOMATION_CONFIG_PATH)
        await hass.async_add_executor_job(
            _write_items, path, put_item(items, change.key, change.new)
        )
    await hass.services.async_call(
        AUTOMATION_DOMAIN, RELOAD, {"id": change.key}, blocking=True, context=context
    )
    return await _async_applied(hass, change.key, record_path)


async def async_delete(
    hass: HomeAssistant,
    automation: str,
    code: str,
    *,
    tool: str,
    context: Context | None,
) -> Applied:
    """Delete one automation, when the code is the change code of this change.

    The file changes under the lock, after the record. The entity of the automation
    then leaves the entity registry, as it does after a delete in the editor of the UI.
    """
    async with _lock(hass):
        change, items = await _async_plan_delete(hass, automation)
        _check_code(change, code)
        record_path = await _async_record(hass, tool, context, change)
        path = hass.config.path(AUTOMATION_CONFIG_PATH)
        await hass.async_add_executor_job(
            _write_items, path, remove_item(items, change.key)
        )
    entity_id = _entity_id(hass, change.key)
    if entity_id is not None:
        er.async_get(hass).async_remove(entity_id)
    return await _async_applied(hass, change.key, record_path)
