"""The config entries of Home Assistant: what a tool shows of one, and how it deletes one.

A config entry is one helper, or one setup of an integration. Home Assistant removes an
entry with each of its entities, and with each device that no other entry holds, as
the UI's menu item Delete does. The module entry_ids holds how a caller names an entry
and what a tool shows of it.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import datetime
from typing import Any

from homeassistant.config_entries import UnknownEntry
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.loader import IntegrationNotFound, async_get_integration

from .const import DOMAIN
from .definitions import WriteRefused
from .entry_ids import EntryNotFound, described, find_entry, recorded
from .items import change_code, write_code
from .records import RECORD_FOLDER, record, record_name, write_record

# The domain of Home Assistant's MCP server, whose entry carries the session.
MCP_SERVER = "mcp_server"
# The kind of item in a record file and in its name.
RECORD_KIND = "config_entry"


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


def _lock(hass: HomeAssistant) -> asyncio.Lock:
    """Return the one lock of this integration for the config entries."""
    lock: asyncio.Lock = hass.data.setdefault(DOMAIN, {}).setdefault(
        f"{RECORD_KIND}_lock", asyncio.Lock()
    )
    return lock


async def _async_removal(hass: HomeAssistant, given: str) -> EntryRemoval:
    """Read the entry that the text names, with its entities and its devices."""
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
    entry = entries[found["entry_id"]]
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
    if entry.source == "system":
        # Core makes such an entry at each start, such as the backup entry
        # (components/backup/__init__.py), and offers no setup form for it (finding C4).
        raise WriteRefused(
            "Home Assistant makes this entry itself at each start, with the source "
            "system, so a delete would last only until the next restart."
        )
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


async def async_plan_delete(hass: HomeAssistant, given: str) -> EntryRemoval:
    """Return what the entry's removal would remove, and change nothing."""
    return await _async_removal(hass, given)


async def async_delete(
    hass: HomeAssistant,
    given: str,
    code: str,
    *,
    tool: str,
    context: Context | None,
) -> EntryRemoved:
    """Delete the entry, when the code is the change code of this removal.

    The entry goes under the lock, after the record of what it was.
    """
    async with _lock(hass):
        removal = await _async_removal(hass, given)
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
