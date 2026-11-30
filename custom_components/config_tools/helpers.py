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


@dataclass(frozen=True, slots=True)
class HelperChange:
    """What one call would change for one helper."""

    kind: str
    # The ID of the helper. None stands for a helper that the change makes.
    helper_id: str | None
    # The fields of the helper now and after. None stands for no helper.
    now: dict[str, Any] | None
    new: dict[str, Any] | None
    # The whole fields that the command of a save sends. None stands for a removal.
    sends: dict[str, Any] | None
    # The entity of the helper now, or None.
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
    """Return each helper of the kind: its ID, its entity ID and its fields."""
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

    A save of a helper that exists sends the whole fields: the fields of now, with the
    fields of the call in their place. Home Assistant validates that whole.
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
        # A create has no item of now, so its code holds the IDs that exist. A repeat
        # of the same create then finds another code, and makes no second helper.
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

    After the command, the helper's fields come from a new read of the list.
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
            None if change.now is None else {"helper_id": helper_id, **change.now},
            {"kind": kind, "config": as_json(change.sends)},
        )
        action = "create" if helper_id is None else "update"
        try:
            item = await _async_send(
                hass, context, command(kind, action, helper_id, change.sends)
            )
        except WriteRefused:
            # Some rules of a collection run only in the command, after the dry run.
            # The command changed nothing, so its record goes.
            await hass.async_add_executor_job(remove_record, record_path)
            raise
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
            hass,
            context,
            tool,
            f"{kind}-{helper_id}",
            {"helper_id": helper_id, **(change.now or {})},
            None,
        )
        await _async_send(hass, context, command(kind, "delete", helper_id))
        items = await _async_send(hass, context, command(kind, "list"))
        held = find_helper(items, helper_id)
    return HelperApplied(
        kind=kind,
        helper_id=helper_id,
        entity_id=change.entity_id,
        after=None if held is None else as_json(fields_of(held, kind)),
        record_path=record_path,
    )
