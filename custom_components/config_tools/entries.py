"""The config entries of Home Assistant: what a tool shows of one, how it deletes one,
and how it changes one's title and system options.

A config entry is one helper, or one setup of an integration. Home Assistant removes an
entry with each of its entities, and with each device that no other entry holds, as
the UI's menu item Delete does. A new title changes only the entry, as the UI's menu
item Rename does. The two system options, pref_disable_polling and
pref_disable_new_entities, are what the UI's dialog System options changes. The module
entry_ids holds how a caller names an entry, what a tool shows of it, and which values a
tool sets.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import datetime
from typing import Any

from homeassistant.config_entries import ConfigEntry, UnknownEntry
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.loader import IntegrationNotFound, async_get_integration

from .const import DOMAIN
from .definitions import WriteRefused
from .entry_ids import (
    UPDATE_FIELDS,
    EntryNotFound,
    TitleRefused,
    check_changes,
    described,
    find_entry,
    recorded,
)
from .items import change_code, write_code
from .records import RECORD_FOLDER, record, record_name, remove_record, write_record

# The domain of Home Assistant's MCP server, whose entry carries the session.
MCP_SERVER = "mcp_server"
# The kind of item in a record file and in its name.
RECORD_KIND = "config_entry"
# The kind of item in the record of an update: a title or a system option.
UPDATE_KIND = "config_entry_update"
# The field whose change reloads a loaded entry, and the two entry states that core's
# command reads for it (components/config/config_entries.py lines 563 to 580 of
# 2026.12.2, and ConfigEntryState in config_entries.py).
RELOAD_FIELD = "pref_disable_polling"
LOADED = "loaded"
FAILED_UNLOAD = "failed_unload"
# The source of an entry that Home Assistant makes itself.
SYSTEM_SOURCE = "system"
SYSTEM_REFUSED = (
    "Home Assistant made this entry itself, with the source system. Core makes some "
    "such entries again at each start, such as the backup entry, so a delete can last "
    "only until the next restart. To delete it anyway, such as before another entry "
    "takes its place in its integration, call again with system_entry true."
)


@dataclass(frozen=True, slots=True)
class EntryRemoval:
    """What the removal of one config entry would remove."""

    entry_id: str
    # The entry as a tool shows it, with its entities and its devices.
    now: dict[str, Any]
    # What a record keeps from the entry.
    kept: dict[str, Any]
    # The change code of this removal.
    code: str
    # The entry's state, such as loaded or setup_retry. The code does not hold
    # it, because a state can change while the entry stays the same.
    state: str | None = None


@dataclass(frozen=True, slots=True)
class EntryRemoved:
    """A removal that is made."""

    entry_id: str
    # The entry as it was, as a tool shows it.
    before: dict[str, Any]
    # True when Home Assistant holds no entry of that ID after the removal.
    gone: bool
    # True when Home Assistant needs a restart to end the removal.
    require_restart: bool
    record_path: str


@dataclass(frozen=True, slots=True)
class EntryChange:
    """What an update of one config entry would change: its title or a system option."""

    entry_id: str
    domain: str
    # The given fields' values now, and their values after the change.
    now: dict[str, Any]
    new: dict[str, Any]
    # True when the change reloads the entry, as core's command does.
    reloads: bool
    # The change code of this change.
    code: str


@dataclass(frozen=True, slots=True)
class EntryApplied:
    """An update that is made."""

    entry_id: str
    domain: str
    before: dict[str, Any]
    # The given fields' values that Home Assistant holds after the change, or None
    # with no entry.
    after: dict[str, Any] | None
    record_path: str
    # True when the entry's reload ran and returned success.
    reloaded: bool = False
    # True when the reload left the entry in the state failed_unload.
    require_restart: bool = False
    # The reload's fault, or None.
    reload_error: str | None = None


def _lock(hass: HomeAssistant) -> asyncio.Lock:
    """Return the one lock of this integration for the config entries."""
    lock: asyncio.Lock = hass.data.setdefault(DOMAIN, {}).setdefault(
        f"{RECORD_KIND}_lock", asyncio.Lock()
    )
    return lock


def _find(hass: HomeAssistant, given: str) -> ConfigEntry:
    """Return the config entry that the text names: its entry ID or its short form."""
    entries = {entry.entry_id: entry for entry in hass.config_entries.async_entries()}
    try:
        found = find_entry(
            [
                {"entry_id": entry_id, "domain": entry.domain}
                for entry_id, entry in entries.items()
            ],
            given,
        )
    except EntryNotFound as error:
        raise WriteRefused(str(error)) from error
    return entries[found["entry_id"]]


async def _async_removal(
    hass: HomeAssistant, given: str, *, system_entry: bool = False
) -> EntryRemoval:
    """Read the entry that the text names, with its entities and its devices.

    An entry with the source system is refused unless system_entry is true.
    """
    entry = _find(hass, given)
    if entry.domain == DOMAIN:
        raise WriteRefused(
            "This tool does not delete the entry of its own integration. Delete that "
            "entry in the UI."
        )
    if entry.domain == MCP_SERVER:
        raise WriteRefused(
            "This tool does not delete an entry of mcp_server, because the connection "
            "of this session runs through it. Delete that entry in the UI."
        )
    if entry.source == SYSTEM_SOURCE and not system_entry:
        # Core makes such an entry at each start, such as the backup entry
        # (components/backup/__init__.py), and offers no setup form for it (finding C4).
        # An integration can also make one at an event and only while it holds no
        # entry, such as core's integration for voice support when its preview
        # feature turns on (its function _async_provision). Another entry of that
        # integration then takes its place only after a delete, so system_entry lets
        # a caller make that delete.
        raise WriteRefused(SYSTEM_REFUSED)
    try:
        kind: str | None = (
            await async_get_integration(hass, entry.domain)
        ).integration_type
    except IntegrationNotFound:
        kind = None
    plain: dict[str, Any] = {
        "entry_id": entry.entry_id,
        "domain": entry.domain,
        "title": entry.title,
        "source": entry.source,
        "disabled_by": entry.disabled_by.value if entry.disabled_by else None,
        "integration_type": kind,
        "data": dict(entry.data),
        "options": dict(entry.options),
    }
    entities = [
        {
            "entity_id": entity.entity_id,
            "unique_id": entity.unique_id,
            "name": entity.name,
            "original_name": entity.original_name,
            "platform": entity.platform,
        }
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    ]
    devices = [
        {"name": device.name_by_user or device.name}
        for device in dr.async_entries_for_config_entry(
            dr.async_get(hass), entry.entry_id
        )
    ]
    now = described(plain, entities, devices)
    # The code changes with the options, so an entry that someone edited after the dry
    # run is not deleted. The code holds no data value.
    code = write_code({"entry": now, "options": change_code(plain["options"])}, None)
    return EntryRemoval(
        entry_id=entry.entry_id,
        now=now,
        kept=recorded(plain, entities, devices),
        code=code,
        state=getattr(entry.state, "value", None),
    )


async def async_plan_delete(
    hass: HomeAssistant, given: str, *, system_entry: bool = False
) -> EntryRemoval:
    """Return what the entry's removal would remove, and change nothing."""
    return await _async_removal(hass, given, system_entry=system_entry)


async def async_delete(
    hass: HomeAssistant,
    given: str,
    code: str,
    *,
    tool: str,
    context: Context | None,
    system_entry: bool = False,
) -> EntryRemoved:
    """Delete the entry, when the code is the change code of this removal.

    The entry goes under the lock, after the record of what it was.
    """
    async with _lock(hass):
        removal = await _async_removal(hass, given, system_entry=system_entry)
        if code != removal.code:
            raise WriteRefused(
                "The change code is not the code of this removal. Either the entry "
                "changed after the dry run, or this call names another entry than the "
                "dry run. Make a new dry run, and use its change code."
            )
        time = datetime.datetime.now(datetime.UTC)
        content = record(
            time=time,
            tool=tool,
            user_id=context.user_id if context else None,
            kind=RECORD_KIND,
            key=removal.entry_id,
            before=removal.kept,
            after=None,
        )
        record_path: str = await hass.async_add_executor_job(
            write_record,
            hass.config.path(*RECORD_FOLDER),
            record_name(time, RECORD_KIND, removal.entry_id),
            content,
        )
        # Home Assistant must end a removal that it started, also when this call ends
        # first. So the removal is a task of Home Assistant, and no end of this call
        # stops it. The UI's removal view does the same.
        task = hass.async_create_task(
            hass.config_entries.async_remove(removal.entry_id),
            f"{DOMAIN} remove config entry {removal.entry_id}",
        )
        try:
            result: dict[str, Any] = await asyncio.shield(task)
        except UnknownEntry as error:
            raise WriteRefused(
                f"Home Assistant holds no config entry {removal.entry_id} any more."
            ) from error
        except HomeAssistantError as error:
            raise WriteRefused(
                f"Home Assistant refused the removal: {error}"
            ) from error
        gone = hass.config_entries.async_get_entry(removal.entry_id) is None
    return EntryRemoved(
        entry_id=removal.entry_id,
        before=removal.now,
        gone=gone,
        require_restart=bool(result.get("require_restart")),
        record_path=record_path,
    )


def _values(entry: ConfigEntry, fields: Any) -> dict[str, Any]:
    """Return an entry's values now for the named fields."""
    return {field: getattr(entry, field) for field in fields}


def _loaded(entry: ConfigEntry) -> bool:
    return getattr(entry.state, "value", None) == LOADED


async def async_plan_update(
    hass: HomeAssistant, given: str, fields: dict[str, Any]
) -> EntryChange:
    """Return the given fields' values now and after the change, and change nothing.

    The code holds the entry and the given fields' values now and after, and no
    option, because the change sets only these fields.
    """
    entry = _find(hass, given)
    try:
        new = check_changes(_values(entry, UPDATE_FIELDS), fields)
    except TitleRefused as error:
        raise WriteRefused(str(error)) from error
    now = _values(entry, new)
    code = write_code({"entry_id": entry.entry_id, "domain": entry.domain, **now}, new)
    return EntryChange(
        entry_id=entry.entry_id,
        domain=entry.domain,
        now=now,
        new=new,
        reloads=RELOAD_FIELD in new and _loaded(entry),
        code=code,
    )


async def async_update(
    hass: HomeAssistant,
    given: str,
    fields: dict[str, Any],
    code: str,
    *,
    tool: str,
    context: Context | None,
) -> EntryApplied:
    """Set the given fields, when the code is the change code of this change.

    The UI's rename and its system options dialog send the command
    config_entries/update with the fields to change (components/config/config_entries.py
    lines 537 to 582 of 2026.12.2). That command calls async_update_entry with them, and
    then reloads the entry when pref_disable_polling changed on an entry that was
    loaded. A reload that returns False on an entry in the state failed_unload asks for
    a restart. So this call of async_update_entry, and the reload after it, do what the
    command does. Core saves the entries and runs the entry's update listeners at the
    update (config_entries.py, `_async_update_entry`).
    """
    async with _lock(hass):
        change = await async_plan_update(hass, given, fields)
        if code != change.code:
            raise WriteRefused(
                "The change code is not the code of this change. Either the entry's "
                "values changed after the dry run, or this call names another entry or "
                "other values than the dry run. Make a new dry run, and use its "
                "change code."
            )
        time = datetime.datetime.now(datetime.UTC)
        content = record(
            time=time,
            tool=tool,
            user_id=context.user_id if context else None,
            kind=UPDATE_KIND,
            key=change.entry_id,
            before={"domain": change.domain, **change.now},
            after={"domain": change.domain, **change.new},
        )
        record_path: str = await hass.async_add_executor_job(
            write_record,
            hass.config.path(*RECORD_FOLDER),
            record_name(time, UPDATE_KIND, change.entry_id),
            content,
        )
        # The record write waits in the executor, and the UI can change the entry
        # meanwhile (finding C1). From this read to the update, no step waits.
        entry = hass.config_entries.async_get_entry(change.entry_id)
        if entry is None or _values(entry, change.now) != change.now:
            await hass.async_add_executor_job(remove_record, record_path)
            raise WriteRefused(
                "The entry or its values changed while the tool wrote its record, so "
                "the tool changed nothing. Make a new dry run, and use its change code."
            )
        reload = RELOAD_FIELD in change.new and _loaded(entry)
        try:
            hass.config_entries.async_update_entry(entry, **change.new)
        except UnknownEntry as error:
            # Core raises it before it changes anything (config_entries.py,
            # `_async_update_entry`), so the record goes.
            await hass.async_add_executor_job(remove_record, record_path)
            raise WriteRefused(
                f"Home Assistant holds no config entry {change.entry_id} any more."
            ) from error
    reloaded = restart = False
    reload_error: str | None = None
    if reload:
        # Home Assistant must end a reload that it started, also when this call ends
        # first, so the reload is a task of Home Assistant.
        task = hass.async_create_task(
            hass.config_entries.async_reload(change.entry_id),
            f"{DOMAIN} reload config entry {change.entry_id}",
        )
        try:
            reloaded = bool(await asyncio.shield(task))
        except HomeAssistantError as error:
            reload_error = str(error) or type(error).__name__
        held = hass.config_entries.async_get_entry(change.entry_id)
        restart = (
            not reloaded
            and reload_error is None
            and held is not None
            and getattr(held.state, "value", None) == FAILED_UNLOAD
        )
    held = hass.config_entries.async_get_entry(change.entry_id)
    return EntryApplied(
        entry_id=change.entry_id,
        domain=change.domain,
        before=change.now,
        after=None if held is None else _values(held, change.new),
        record_path=record_path,
        reloaded=reloaded,
        require_restart=restart,
        reload_error=reload_error,
    )
