"""The storage helpers of Home Assistant: what the tools read, and how they change one.

The module helper_kinds holds the kinds and the commands, and the module commands sends
a command to Home Assistant. Home Assistant validates the fields of a helper with the
schema of its own command, so this module knows no field of any kind.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import datetime
from typing import Any

import probatio

from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er

from .commands import CommandError, async_command, command_schema
from .const import DOMAIN
from .definitions import WriteRefused
from .helper_kinds import (
    ID,
    NoKind,
    check_kind,
    command,
    command_type,
    fields_of,
    find_helper,
    merged,
    reserved_keys,
)
from .items import as_json, write_code
from .records import (
    RECORD_FOLDER,
    record,
    record_name,
    remove_record,
    write_record,
)

# The kind of item in a record file and in its name.
RECORD_KIND = "helper"
# The error codes that Home Assistant sends before a command changes anything: the
# schema check, the rights check of require_admin, an unknown ID and an unknown command
# (helpers/collection.py, components/websocket_api/decorators.py). After another
# error, such as the tool's own timeout, core's handler can still make the change
# (finding C3).
NO_CHANGE_CODES = frozenset(
    {"invalid_format", "unauthorized", "not_found", "unknown_command"}
)


@dataclass(frozen=True, slots=True)
class HelperChange:
    """What one call would change for one helper."""

    kind: str
    # The helper's ID. None stands for a helper that the change makes.
    helper_id: str | None
    # The helper's fields now and after. None stands for no helper.
    now: dict[str, Any] | None
    new: dict[str, Any] | None
    # The whole fields that the command of a save sends. None stands for a removal.
    sends: dict[str, Any] | None
    # The helper's entity now, or None.
    entity_id: str | None
    # The change code of this change.
    code: str


@dataclass(frozen=True, slots=True)
class HelperApplied:
    """A change of a helper that is made."""

    kind: str
    helper_id: str
    entity_id: str | None
    # The fields that Home Assistant holds after the change, or None for no helper.
    after: dict[str, Any] | None
    record_path: str


def _lock(hass: HomeAssistant) -> asyncio.Lock:
    """Return the one lock of this integration for the storage helpers."""
    lock: asyncio.Lock = hass.data.setdefault(DOMAIN, {}).setdefault(
        f"{RECORD_KIND}_lock", asyncio.Lock()
    )
    return lock


def _user(context: Context | None) -> str | None:
    return context.user_id if context else None


def _kind(kind: str) -> None:
    """Refuse a text that is no kind of a storage helper."""
    try:
        check_kind(kind)
    except NoKind as error:
        raise WriteRefused(str(error)) from error


async def _async_send(
    hass: HomeAssistant, context: Context | None, message: dict[str, Any]
) -> Any:
    """Send one command, and turn an error answer into a refusal with its text."""
    try:
        return await async_command(hass, _user(context), message)
    except CommandError as error:
        raise WriteRefused(
            f"Home Assistant refused the command {message['type']}: {error}"
        ) from error


def _validated(
    hass: HomeAssistant, kind: str, action: str, message: dict[str, Any]
) -> dict[str, Any]:
    """Return the fields of a command as the schema of Home Assistant gives them back.

    The schema is the one that Home Assistant validates the command with, so a dry run
    refuses what the command would refuse, and it shows each default value.
    """
    try:
        schema = command_schema(hass, command_type(kind, action))
    except NoKind as error:
        raise WriteRefused(str(error)) from error
    if schema is None:
        raise WriteRefused(
            f"Home Assistant has no command {kind}/{action}. Its integration {kind} "
            "is not loaded."
        )
    try:
        checked: dict[str, Any] = schema({"id": 1, **message})
    except probatio.Invalid as error:
        raise WriteRefused(f"Home Assistant refuses the fields: {error}") from error
    return fields_of(checked, kind)


def _entity(hass: HomeAssistant, kind: str, helper_id: str) -> str | None:
    """Return the entity ID of a helper, which has the helper's ID as its unique ID."""
    return er.async_get(hass).async_get_entity_id(kind, kind, helper_id)


async def async_list(
    hass: HomeAssistant, context: Context | None, kind: str
) -> list[dict[str, Any]]:
    """Return each helper in the kind: its ID, its entity ID and its fields."""
    _kind(kind)
    _validated(hass, kind, "list", command(kind, "list"))
    items: list[dict[str, Any]] = await _async_send(
        hass, context, command(kind, "list")
    )
    return [
        {
            "helper_id": item[ID],
            "entity_id": _entity(hass, kind, item[ID]),
            "config": as_json(fields_of(item, kind)),
        }
        for item in items
    ]


async def _async_now(
    hass: HomeAssistant, context: Context | None, kind: str, helper_id: str
) -> dict[str, Any]:
    """Return the fields of a helper that exists, or refuse."""
    items = await _async_send(hass, context, command(kind, "list"))
    found = find_helper(items, helper_id)
    if found is None:
        raise WriteRefused(
            f"Home Assistant holds no {kind} helper with the ID {helper_id!r}. The "
            "tool that lists the helpers names each one."
        )
    fields: dict[str, Any] = as_json(fields_of(found, kind))
    return fields


async def async_plan_save(
    hass: HomeAssistant,
    context: Context | None,
    kind: str,
    helper_id: str | None,
    config: dict[str, Any],
) -> HelperChange:
    """Return what a save would make or change, and change nothing.

    A save on a helper that exists sends all its fields: the current fields, with the
    call's fields replacing them. Home Assistant validates that whole set.
    """
    _kind(kind)
    reserved = [key for key in reserved_keys(kind) if key in config]
    if reserved:
        raise WriteRefused(
            f"The fields of a helper hold no key {', '.join(reserved)}. Name the "
            "helper with helper_id."
        )
    now = (
        None if helper_id is None else await _async_now(hass, context, kind, helper_id)
    )
    sends = merged(now or {}, config)
    action = "create" if helper_id is None else "update"
    new = _validated(hass, kind, action, command(kind, action, helper_id, sends))
    held: dict[str, Any] = {"kind": kind, "helper_id": helper_id, "now": now}
    if helper_id is None:
        # A create has no current item, so its code holds the IDs that exist. A repeated
        # create then finds another code, and makes no second helper.
        items = await _async_send(hass, context, command(kind, "list"))
        held["ids"] = sorted(str(item[ID]) for item in items)
    code = write_code(held, as_json(config))
    return HelperChange(
        kind=kind,
        helper_id=helper_id,
        now=now,
        new=as_json(new),
        sends=sends,
        entity_id=None if helper_id is None else _entity(hass, kind, helper_id),
        code=code,
    )


async def _async_record(
    hass: HomeAssistant,
    context: Context | None,
    tool: str,
    key: str,
    before: Any,
    after: Any,
) -> str:
    time = datetime.datetime.now(datetime.UTC)
    content = record(
        time=time,
        tool=tool,
        user_id=_user(context),
        kind=RECORD_KIND,
        key=key,
        before=before,
        after=after,
    )
    path: str = await hass.async_add_executor_job(
        write_record,
        hass.config.path(*RECORD_FOLDER),
        record_name(time, RECORD_KIND, key),
        content,
    )
    return path


def _kept(change: HelperChange) -> dict[str, Any]:
    """Return what a record keeps from a helper that exists.

    A save makes a helper's ID and entity ID from its name, so a helper that a save
    makes again can get other ones. The record keeps the old entity ID for the
    automations that name it (finding C9).
    """
    return {
        "helper_id": change.helper_id,
        "entity_id": change.entity_id,
        **(change.now or {}),
    }


async def _async_unchanged(
    hass: HomeAssistant, context: Context | None, change: HelperChange, record_path: str
) -> None:
    """Refuse when the helper changed while the tool wrote its record.

    The record write waits in the executor, and the UI can change the helper then,
    outside this integration's lock (finding C1).
    """
    assert change.helper_id is not None
    try:
        again: dict[str, Any] | None = await _async_now(
            hass, context, change.kind, change.helper_id
        )
    except WriteRefused:
        again = None
    if again != change.now:
        await hass.async_add_executor_job(remove_record, record_path)
        raise WriteRefused(
            "The helper changed while the tool wrote its record, so the tool changed "
            "nothing. Make a new dry run, and use its change code."
        )


async def _async_change(
    hass: HomeAssistant,
    context: Context | None,
    message: dict[str, Any],
    record_path: str,
) -> Any:
    """Send a command that changes a helper, after its record.

    An error that proves no change removes the record. After another error the
    change can still happen, so the record stays, and the refusal says so.
    """
    try:
        return await _async_send(hass, context, message)
    except WriteRefused as error:
        cause = error.__cause__
        if isinstance(cause, CommandError) and cause.code in NO_CHANGE_CODES:
            await hass.async_add_executor_job(remove_record, record_path)
            raise
        raise WriteRefused(
            f"The command {message['type']} ended with no clear result: {error} The "
            "command can still change the helper, so list the helpers to see its "
            f"state. The record stays at {record_path}."
        ) from error


async def async_save(
    hass: HomeAssistant,
    context: Context | None,
    kind: str,
    helper_id: str | None,
    config: dict[str, Any],
    code: str,
    *,
    tool: str,
) -> HelperApplied:
    """Make or change the helper, when the code is the change code of this change.

    After the command, the helper's fields come from a new list read.
    """
    async with _lock(hass):
        change = await async_plan_save(hass, context, kind, helper_id, config)
        if code != change.code:
            raise WriteRefused(
                "The change code is not the code of this change. Either the helper "
                "changed after the dry run, or this call names other values than the "
                "dry run. Make a new dry run, and use its change code."
            )
        record_path = await _async_record(
            hass,
            context,
            tool,
            f"{kind}-{helper_id or 'new'}",
            None if change.now is None else _kept(change),
            {"kind": kind, "config": as_json(change.sends)},
        )
        if helper_id is not None:
            await _async_unchanged(hass, context, change, record_path)
        action = "create" if helper_id is None else "update"
        # Some rules of a collection run only in the command, after the dry run, and
        # their refusal removes the record.
        item = await _async_change(
            hass, context, command(kind, action, helper_id, change.sends), record_path
        )
        made_id = str(item[ID])
        items = await _async_send(hass, context, command(kind, "list"))
        held = find_helper(items, made_id)
    return HelperApplied(
        kind=kind,
        helper_id=made_id,
        entity_id=_entity(hass, kind, made_id),
        after=None if held is None else as_json(fields_of(held, kind)),
        record_path=record_path,
    )


async def async_plan_delete(
    hass: HomeAssistant, context: Context | None, kind: str, helper_id: str
) -> HelperChange:
    """Return the helper that a delete would remove, and change nothing."""
    _kind(kind)
    _validated(hass, kind, "delete", command(kind, "delete", helper_id))
    now = await _async_now(hass, context, kind, helper_id)
    code = write_code({"kind": kind, "helper_id": helper_id, "now": now}, None)
    return HelperChange(
        kind=kind,
        helper_id=helper_id,
        now=now,
        new=None,
        sends=None,
        entity_id=_entity(hass, kind, helper_id),
        code=code,
    )


async def async_delete(
    hass: HomeAssistant,
    context: Context | None,
    kind: str,
    helper_id: str,
    code: str,
    *,
    tool: str,
) -> HelperApplied:
    """Delete the helper, when the code is the change code of this removal."""
    async with _lock(hass):
        change = await async_plan_delete(hass, context, kind, helper_id)
        if code != change.code:
            raise WriteRefused(
                "The change code is not the code of this removal. Either the helper "
                "changed after the dry run, or this call names another helper than "
                "the dry run. Make a new dry run, and use its change code."
            )
        record_path = await _async_record(
            hass, context, tool, f"{kind}-{helper_id}", _kept(change), None
        )
        await _async_unchanged(hass, context, change, record_path)
        await _async_change(
            hass, context, command(kind, "delete", helper_id), record_path
        )
        items = await _async_send(hass, context, command(kind, "list"))
        held = find_helper(items, helper_id)
    return HelperApplied(
        kind=kind,
        helper_id=helper_id,
        entity_id=change.entity_id,
        after=None if held is None else as_json(fields_of(held, kind)),
        record_path=record_path,
    )
