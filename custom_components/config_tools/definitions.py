"""Read and change the automations, scripts and scenes that Home Assistant's UI edits.

Each UI editor, three in all, keeps its items in one file in the configuration
folder. automations.yaml and scenes.yaml are lists of items with an ID. scripts.yaml is a
mapping, in which a script's key is its object ID. An item of another YAML file,
such as a package, is not in these files, and the UI cannot edit it.

A change follows what the editor's endpoint of Home Assistant does: Home Assistant
validates the configuration, the file gets its new content in one step, and Home
Assistant loads the items again. Before the file changes, the item's record goes to
the disk.

The editor's endpoint holds a lock of its own, which this module cannot take. So a
change here holds the lock of this integration for the file, reads the file under it,
and writes only when the item is as the caller saw it. A save in the UI at the same
moment can still lose against it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
import dataclasses
from dataclasses import dataclass
import datetime
import os
from typing import Any

import probatio

from homeassistant.components.automation.config import (
    async_validate_config_item as async_validate_automation,
)
from homeassistant.components.scene import PLATFORM_SCHEMA as SCENE_SCHEMA
from homeassistant.components.script.config import (
    async_validate_config_item as async_validate_script,
)
from homeassistant.config import (
    AUTOMATION_CONFIG_PATH,
    SCENE_CONFIG_PATH,
    SCRIPT_CONFIG_PATH,
)
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.validation_errors import humanize_validation_errors
from homeassistant.util.file import write_utf8_file_atomic
from homeassistant.util.yaml import dump, load_yaml

from .const import DOMAIN
from .items import (
    AUTOMATION_KEY_ORDER,
    ID_KEY,
    SCENE_KEY_ORDER,
    find_by_id,
    find_by_key,
    new_key,
    ordered_item,
    put_item,
    put_keyed,
    remove_item,
    remove_keyed,
    write_code,
)
from .records import (
    RECORD_FOLDER,
    record,
    record_name,
    remove_record,
    write_record,
)

RELOAD = "reload"


class WriteRefused(Exception):
    """A change that this module does not make. The message is for the caller."""


@dataclass(frozen=True, slots=True)
class Kind:
    """One kind of item, with the file of its editor."""

    # The kind's entity domain, which is also the kind's name in a message.
    domain: str
    # The kind's editor file, in the configuration folder.
    path: str
    # True for a file that is a mapping by the item's key. False for a list of items
    # with an ID.
    keyed: bool
    # The keys of an item that come first in a list file, after the ID.
    key_order: tuple[str, ...]
    # The kind's entity platform in the entity registry.
    platform: str
    # True when the action that loads the items again takes the ID of one item.
    reload_one: bool


AUTOMATION = Kind(
    domain="automation",
    path=AUTOMATION_CONFIG_PATH,
    keyed=False,
    key_order=AUTOMATION_KEY_ORDER,
    platform="automation",
    reload_one=True,
)
SCRIPT = Kind(
    domain="script",
    path=SCRIPT_CONFIG_PATH,
    keyed=True,
    key_order=(),
    platform="script",
    reload_one=False,
)
SCENE = Kind(
    domain="scene",
    path=SCENE_CONFIG_PATH,
    keyed=False,
    key_order=SCENE_KEY_ORDER,
    platform="homeassistant",
    reload_one=False,
)


@dataclass(frozen=True, slots=True)
class Change:
    """One change of one item, as a dry run sees it."""

    key: str
    entity_id: str | None
    # The item as the file holds it now, or None for an item that does not exist.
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
    # The item's entity state after the change, or None with no entity.
    state: str | None
    # The record file's path, which holds the item before and after the change.
    record_path: str
    # The reload's error after the file write, or None when the reload passed.
    reload_error: str | None = None


def text_of(item: dict[str, Any] | None) -> str | None:
    """Return an item as YAML text, as the UI editor shows it. None stays None."""
    return None if item is None else str(dump(item))


def _read_content(path: str, keyed: bool, strict: bool = False) -> Any:
    """Return the file's content: a mapping for a keyed file, and else a list.

    A file that does not exist, or that holds nothing, counts as empty. A file whose
    top level has another shape counts as empty for a read. For a write (`strict`) it
    raises WriteRefused, because the write would replace the whole file with one item.
    """
    empty: Any = {} if keyed else []
    if not os.path.isfile(path):
        return empty
    try:
        content = load_yaml(path)
    except HomeAssistantError as error:
        # Core's load_yaml raises this for a file that does not parse (finding B10).
        raise WriteRefused(
            f"The file {os.path.basename(path)} does not parse: {error}. The tool "
            "changes no such file. Correct the file first."
        ) from error
    if not content:
        # Home Assistant's load_yaml gives an empty mapping for an empty file.
        return empty
    if isinstance(content, dict if keyed else list):
        return content
    if strict:
        raise WriteRefused(
            f"The file {os.path.basename(path)} holds a {type(content).__name__} at "
            f"its top, and the UI editor keeps a "
            f"{'mapping' if keyed else 'list'} there. The tool changes no such file. "
            "Correct the file first."
        )
    return empty


def _write_content(path: str, content: Any) -> None:
    """Give the file its new content in one step. The text exists before the file opens."""
    write_utf8_file_atomic(path, dump(content))


def _write_if_unchanged(path: str, keyed: bool, expected: Any, content: Any) -> None:
    """Write the new content, when the file still holds what the plan read.

    The UI editor takes a lock of its own, so a save there can come between
    this integration's read and its write. The new read, the compare and the write
    run in one job, with no wait between them.
    """
    if _read_content(path, keyed, strict=True) != expected:
        raise WriteRefused(
            f"The file {os.path.basename(path)} changed after this call read it, for "
            "example by a save in the UI. Nothing changed. Make a new dry run."
        )
    _write_content(path, content)


async def _async_content(hass: HomeAssistant, kind: Kind, strict: bool = False) -> Any:
    path = hass.config.path(kind.path)
    return await hass.async_add_executor_job(_read_content, path, kind.keyed, strict)


async def async_items(
    hass: HomeAssistant, kind: Kind
) -> list[tuple[str | None, dict[str, Any]]]:
    """Return each item in the kind's UI file, with its key, in the file's order.

    The key is an item's ID, or its object ID in a keyed file. An item with no ID has
    the key None. A file that does not parse raises WriteRefused.
    """
    content = await _async_content(hass, kind)
    if kind.keyed:
        return [
            (str(key), item) for key, item in content.items() if isinstance(item, dict)
        ]
    return [
        (str(item[ID_KEY]) if ID_KEY in item else None, item)
        for item in content
        if isinstance(item, dict)
    ]


def entity_id_of(hass: HomeAssistant, kind: Kind, key: str) -> str | None:
    """Return the entity ID that the entity registry holds for an item, or None."""
    return _entity_id(hass, kind, key)


def _find(kind: Kind, content: Any, key: str) -> dict[str, Any] | None:
    return find_by_key(content, key) if kind.keyed else find_by_id(content, key)


def _entity_id(hass: HomeAssistant, kind: Kind, key: str) -> str | None:
    found: str | None = er.async_get(hass).async_get_entity_id(
        kind.domain, kind.platform, key
    )
    return found


def _lock(hass: HomeAssistant, kind: Kind) -> asyncio.Lock:
    """Return the one lock of this integration for the file of a kind."""
    lock: asyncio.Lock = hass.data.setdefault(DOMAIN, {}).setdefault(
        f"{kind.domain}_lock", asyncio.Lock()
    )
    return lock


def item_key(hass: HomeAssistant, kind: Kind, name: str) -> str | None:
    """Return the key of an item from its entity ID, or from its ID or object ID.

    An entity ID that the entity registry does not hold for this kind gives None.
    """
    if not name.startswith(f"{kind.domain}."):
        return name
    entry = er.async_get(hass).async_get(name)
    if entry is None or entry.platform != kind.platform:
        return None
    return str(entry.unique_id)


async def _async_validate(
    hass: HomeAssistant, kind: Kind, key: str, config: dict[str, Any]
) -> None:
    """Let Home Assistant validate a configuration, as the editor's endpoint does."""
    try:
        if kind is AUTOMATION:
            await async_validate_automation(hass, key, config)
        elif kind is SCRIPT:
            cv.slug(key)
            await async_validate_script(hass, key, config)
        else:
            if "platform" in config or "states" in config:
                # Core wraps a scene config only when it holds no platform, and imports
                # a module by that platform's name (components/scene/__init__.py).
                raise WriteRefused(
                    "A scene for the UI's scene editor holds name and entities, and no "
                    "platform or states."
                )
            SCENE_SCHEMA(config)
    except (probatio.Invalid, HomeAssistantError) as error:
        # The text of core's ValidationErrors is its first fault only. The humanized
        # form gives one line for each fault, as core's repair issue does (finding B11).
        raise WriteRefused(
            "Home Assistant refuses the configuration:\n"
            + humanize_validation_errors(config, error)
        ) from error


def _new_key(hass: HomeAssistant, kind: Kind, name: str | None) -> str:
    """Return the key for a save: the named item's key, or a new ID."""
    if name is None:
        if kind.keyed:
            raise WriteRefused(
                f"A new {kind.domain} needs its object ID, because the object ID is "
                "its key in the file and the name of its entity."
            )
        return new_key()
    if not name.strip():
        # Core treats an empty ID as no ID (components/automation/services.py), and
        # the UI cannot address an item with one (finding B5).
        raise WriteRefused(f"The {kind.domain} name is empty. Give an ID, or no name.")
    key = item_key(hass, kind, name)
    if key is None:
        raise WriteRefused(f"The entity registry holds no {kind.domain} {name!r}.")
    return key


async def _async_plan_save(
    hass: HomeAssistant, kind: Kind, name: str | None, config: dict[str, Any]
) -> tuple[Change, Any]:
    """Return a save's change, and the file's content as it is now."""
    key = _new_key(hass, kind, name)
    given = None if kind.keyed else config.get("id")
    if given is not None and str(given) != key:
        # Core's get_config tools return the item's id inside config. A save that names
        # no item would make a second item with that content (finding D1).
        raise WriteRefused(
            f"The config holds the id {str(given)!r}, which is not the {kind.domain} "
            f"that this call saves. To replace that {kind.domain}, give "
            f"{str(given)!r} as {kind.domain}. To make a new {kind.domain}, remove the "
            "id from the config."
        )
    await _async_validate(hass, kind, key, config)
    content = await _async_content(hass, kind, strict=True)
    now = _find(kind, content, key)
    if now is None:
        # An entity with this key and a live state comes from another source, such as
        # a package, and a second item with its key would clash with it. A deleted
        # item's entity keeps only a restored state, so a new item may take its key.
        held = _entity_id(hass, kind, key)
        state = hass.states.get(held) if held else None
        if state is not None and not state.attributes.get("restored"):
            raise WriteRefused(
                f"{held} comes from a source outside the UI's file, such as a package, "
                f"so a save would make a second {kind.domain} with its key. Change it "
                "in that source."
            )
    new = dict(config) if kind.keyed else ordered_item(key, config, kind.key_order)
    change = Change(
        key=key,
        entity_id=_entity_id(hass, kind, key),
        now=now,
        new=new,
        code=_code(kind, key, now, new),
    )
    return change, content


def _code(
    kind: Kind, key: str, now: dict[str, Any] | None, new: dict[str, Any] | None
) -> str:
    """Return the change code of one change of one item.

    An item of a keyed file holds no key of its own, so its code also holds the key.
    Else two scripts with the same content would share one code.
    """
    if not kind.keyed:
        return write_code(now, new)
    return write_code(
        {"key": key, "item": now}, None if new is None else {"key": key, "item": new}
    )


async def _async_plan_delete(
    hass: HomeAssistant, kind: Kind, name: str
) -> tuple[Change, Any]:
    """Return a delete's change, and the file's content as it is now."""
    key = item_key(hass, kind, name)
    content = await _async_content(hass, kind, strict=True)
    now = None if key is None else _find(kind, content, key)
    if key is None or now is None:
        raise WriteRefused(
            f"The UI's {kind.domain} file holds no {kind.domain} {name!r}."
        )
    change = Change(
        key=key,
        entity_id=_entity_id(hass, kind, key),
        now=now,
        new=None,
        code=_code(kind, key, now, None),
    )
    return change, content


async def async_plan_save(
    hass: HomeAssistant, kind: Kind, name: str | None, config: dict[str, Any]
) -> Change:
    """Return what a save would change, and change nothing.

    With no item named, the change is a new item with a new ID. A mapping file has no
    ID to make, so a new script needs its object ID.
    """
    return (await _async_plan_save(hass, kind, name, config))[0]


async def async_plan_delete(hass: HomeAssistant, kind: Kind, name: str) -> Change:
    """Return what a delete would change, and change nothing."""
    return (await _async_plan_delete(hass, kind, name))[0]


async def _async_record(
    hass: HomeAssistant,
    kind: Kind,
    tool: str,
    context: Context | None,
    change: Change,
) -> str:
    """Write the record of a change that is about to happen, and return its path."""
    now = datetime.datetime.now(datetime.UTC)
    content = record(
        time=now,
        tool=tool,
        user_id=context.user_id if context else None,
        kind=kind.domain,
        key=change.key,
        before=change.now,
        after=change.new,
    )
    folder = hass.config.path(*RECORD_FOLDER)
    name = record_name(now, kind.domain, change.key)
    path: str = await hass.async_add_executor_job(write_record, folder, name, content)
    return path


def _check_code(kind: Kind, change: Change, code: str) -> None:
    if code != change.code:
        raise WriteRefused(
            f"The change code is not the code of this change. Either the {kind.domain} "
            "changed after the dry run, or this call names another content than the "
            "dry run. Make a new dry run, and use its change code."
        )


async def _async_applied(
    hass: HomeAssistant, kind: Kind, key: str, record_path: str
) -> Applied:
    """Read the item again, and return what Home Assistant holds now."""
    after = _find(kind, await _async_content(hass, kind), key)
    entity_id = _entity_id(hass, kind, key)
    state = hass.states.get(entity_id) if entity_id else None
    return Applied(
        key=key,
        entity_id=entity_id,
        after=after,
        state=None if state is None else str(state.state),
        record_path=record_path,
    )


async def _async_shielded[T](
    hass: HomeAssistant, name: str, change: Coroutine[Any, Any, T]
) -> T:
    """Run a change as a task of Home Assistant, and return its result.

    When the caller's task gets a cancel, such as at the MCP request's 60s limit, the
    change still runs each step from the file write to the reload or the registry
    removal (finding B7). The UI editor's endpoint runs its reload as a task too
    (components/config/view.py).
    """
    return await asyncio.shield(hass.async_create_task(change, name))


async def async_save(
    hass: HomeAssistant,
    kind: Kind,
    name: str,
    config: dict[str, Any],
    code: str,
    *,
    tool: str,
    context: Context | None,
) -> Applied:
    """Save one item, when the code is the change code of this change.

    The file changes under the lock, after the record. Home Assistant then loads the
    item again, as it does after a save in the UI editor: the one automation, or
    each script, or each scene.
    """
    return await _async_shielded(
        hass,
        f"{DOMAIN} save {kind.domain} {name}",
        _async_save(hass, kind, name, config, code, tool=tool, context=context),
    )


async def _async_save(
    hass: HomeAssistant,
    kind: Kind,
    name: str,
    config: dict[str, Any],
    code: str,
    *,
    tool: str,
    context: Context | None,
) -> Applied:
    async with _lock(hass, kind):
        change, content = await _async_plan_save(hass, kind, name, config)
        _check_code(kind, change, code)
        assert change.new is not None
        record_path = await _async_record(hass, kind, tool, context, change)
        new_content = (
            put_keyed(content, change.key, change.new)
            if kind.keyed
            else put_item(content, change.key, change.new)
        )
        await _async_write(hass, kind, content, new_content, record_path)
    data = {"id": change.key} if kind.reload_one else {}
    reload_error: str | None = None
    try:
        await hass.services.async_call(
            kind.domain, RELOAD, data, blocking=True, context=context
        )
    except HomeAssistantError as error:
        # The file holds the change, so the result says so, with the reason.
        reload_error = str(error) or type(error).__name__
    applied = await _async_applied(hass, kind, change.key, record_path)
    return dataclasses.replace(applied, reload_error=reload_error)


async def _async_write(
    hass: HomeAssistant, kind: Kind, read: Any, content: Any, record_path: str
) -> None:
    """Write the file when it still holds what the plan read, else drop the record."""
    try:
        await hass.async_add_executor_job(
            _write_if_unchanged, hass.config.path(kind.path), kind.keyed, read, content
        )
    except WriteRefused:
        await hass.async_add_executor_job(remove_record, record_path)
        raise
    except (OSError, HomeAssistantError) as error:
        # A failed write, such as on a full disk, changed nothing, so its record goes
        # too, and the caller gets the tool's own refusal (finding B6).
        await hass.async_add_executor_job(remove_record, record_path)
        raise WriteRefused(f"The file write failed: {error}") from error


async def async_delete(
    hass: HomeAssistant,
    kind: Kind,
    name: str,
    code: str,
    *,
    tool: str,
    context: Context | None,
) -> Applied:
    """Delete one item, when the code is the change code of this change.

    The file changes under the lock, after the record. The item's entity then
    leaves the entity registry, as it does after a delete in the UI editor.
    """
    return await _async_shielded(
        hass,
        f"{DOMAIN} delete {kind.domain} {name}",
        _async_delete(hass, kind, name, code, tool=tool, context=context),
    )


async def _async_delete(
    hass: HomeAssistant,
    kind: Kind,
    name: str,
    code: str,
    *,
    tool: str,
    context: Context | None,
) -> Applied:
    async with _lock(hass, kind):
        change, content = await _async_plan_delete(hass, kind, name)
        _check_code(kind, change, code)
        record_path = await _async_record(hass, kind, tool, context, change)
        new_content = (
            remove_keyed(content, change.key)
            if kind.keyed
            else remove_item(content, change.key)
        )
        await _async_write(hass, kind, content, new_content, record_path)
    entity_id = _entity_id(hass, kind, change.key)
    if entity_id is not None:
        er.async_get(hass).async_remove(entity_id)
    return await _async_applied(hass, kind, change.key, record_path)
