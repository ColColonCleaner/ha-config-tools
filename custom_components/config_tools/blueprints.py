"""The blueprint files of Home Assistant: how a tool saves one and deletes one.

Home Assistant keeps one object for each domain with blueprints, in the data that its
integration blueprint holds, under the domain (components/blueprint/models.py lines 220
to 242 of 2026.12.0b3). Home Assistant's own blueprint tools reach the objects there
(components/blueprint/llm.py lines 27 to 30). The module blueprint_paths holds the
domains and the paths, and the module blueprint_text holds the tag check.

A save checks the text before Home Assistant's loader parses it, because that loader
runs a tag such as !include while it parses. It then checks the text as core does: the
YAML parses, and the blueprint passes core's blueprint schema and its domain check, as
core's save command does (components/blueprint/websocket_api.py lines 178 to 187). It
also passes the domain's own blueprint schema, as core's loader does (models.py lines
282 to 287). The file gets the text that Blueprint.yaml gives, which core's save writes
(models.py line 391). This module writes that text itself, with the read, the compare
and the write in one job, so a change by another writer after the dry run stops the
save.

After a save over a file that exists, core reloads the domain, so that each entity that
uses the blueprint runs the new version (models.py lines 404 and 405, and
automation/helpers.py, script/helpers.py and template/helpers.py). Core's reload is an
action call that it does not wait for. This module waits for the same action call, so
its result shows the reload's outcome. Each domain's reload resets the domain's
blueprint cache first (automation/services.py line 48), and the module resets the cache
after each write, also when no reload follows.

A delete refuses a blueprint that an entity uses, with the domain's own lookup, as
core's removal does (models.py lines 368 to 374). It then compares the file and removes
it in one job, and resets the domain's cache.

Each file access refuses a symbolic link, and a path whose real path leaves the domain's
real blueprint folder, in the same job as the access.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
import copy
from dataclasses import dataclass, field
import datetime
import os
from pathlib import Path
from typing import Any

from homeassistant.components.automation import automations_with_blueprint
from homeassistant.components.blueprint import (
    BLUEPRINT_SCHEMA,
    DOMAIN as BLUEPRINT_DOMAIN,
    Blueprint,
)
from homeassistant.components.script import scripts_with_blueprint
from homeassistant.components.template.helpers import templates_with_blueprint
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.file import write_utf8_file_atomic
from homeassistant.util.yaml import parse_yaml

from .blueprint_paths import PathRefused, blueprint_path, check_domain, record_key
from .blueprint_text import TextRefused, check_tags
from .const import DOMAIN
from .core_internals import INTERNAL_FAULTS, internal_refusal
from .definitions import WriteRefused
from .items import write_code
from .records import RECORD_FOLDER, record, record_name, remove_record, write_record

# The kind of item in a record file and in its name.
RECORD_KIND = "blueprint"
RELOAD = "reload"
# The state of an entity that does not run, such as an automation whose blueprint does
# not load (components/automation/entity.py).
UNAVAILABLE = "unavailable"
# The function of each domain that names the entities that use a blueprint
# (components/automation/__init__.py line 161, components/script/__init__.py line 137
# and components/template/helpers.py line 64). Core's own check of a blueprint's use
# calls the same function (automation/helpers.py lines 13 to 17).
USERS: dict[str, Callable[[HomeAssistant, str], list[str]]] = {
    "automation": automations_with_blueprint,
    "script": scripts_with_blueprint,
    "template": templates_with_blueprint,
}
# The core part that a fault names, for the domain's blueprint object.
CORE_OBJECT = "The domain's blueprint object"


class BlueprintUsed(WriteRefused):
    """A delete that Home Assistant refuses, because entities use the blueprint."""

    def __init__(self, domain: str, path: str, used_by: list[str]) -> None:
        super().__init__(
            "Home Assistant does not delete a blueprint that an entity uses. These "
            f"entities use the {domain} blueprint {path}: {', '.join(used_by)}. "
            "Change or delete each one first."
        )
        self.used_by = used_by


@dataclass(frozen=True, slots=True)
class BlueprintChange:
    """What one call would change for one blueprint file."""

    domain: str
    # The path in the domain's blueprint folder, with its suffix.
    path: str
    # The file's text now and after. None stands for no file.
    now: str | None
    new: str | None
    # Each entity that uses the blueprint now.
    used_by: list[str]
    # True when a save reloads the domain.
    reloads: bool
    # Core's warnings for the new blueprint, such as a newer version that it needs.
    warnings: list[str]
    # The change code of this change.
    code: str

    @property
    def changes(self) -> bool:
        """Return whether the call changes the file."""
        return self.now != self.new


@dataclass(frozen=True, slots=True)
class BlueprintApplied:
    """A call with a change code that ended, with a change or with no change.

    A save changes nothing when the file holds the new text already.
    """

    domain: str
    path: str
    # The file's text after the call, or None for no file.
    after: str | None
    # Each entity that uses the blueprint, with its state after the change.
    used_by: list[dict[str, Any]]
    # True when the domain's reload ran and passed.
    reloaded: bool
    # The record's path, or None when the call changed nothing.
    record_path: str | None
    # False when the file held the new text already, so nothing changed.
    changed: bool = True
    # The reload's error, or None.
    reload_error: str | None = None
    # The error that Home Assistant gave when it loaded the new file, or None.
    load_error: str | None = None
    # Each entity that ran before the reload and is unavailable after it.
    made_unavailable: list[str] = field(default_factory=list)
    # Each fault in a core part after the change, which names the running version.
    faults: list[str] = field(default_factory=list)


def _lock(hass: HomeAssistant) -> asyncio.Lock:
    """Return the one lock of this integration for the blueprint files."""
    lock: asyncio.Lock = hass.data.setdefault(DOMAIN, {}).setdefault(
        f"{RECORD_KIND}_lock", asyncio.Lock()
    )
    return lock


def _domain_blueprints(hass: HomeAssistant, domain: str) -> Any:
    """Return core's blueprint object for a domain, or refuse a domain with none."""
    try:
        check_domain(domain)
    except PathRefused as error:
        raise WriteRefused(str(error)) from error
    try:
        held = hass.data.get(BLUEPRINT_DOMAIN, {}).get(domain)
    except INTERNAL_FAULTS as error:
        raise internal_refusal("The blueprint integration's data", error) from error
    if held is None:
        raise WriteRefused(
            f"Home Assistant holds no blueprints for the domain {domain}: its "
            f"integration {domain} is not loaded."
        )
    return held


def _domain_schema(held: Any) -> Any:
    """Return the schema that the domain loads a blueprint with.

    Core keeps it in the domain object's private attribute, and passes it to Blueprint
    at each load (components/blueprint/models.py lines 240 and 282 to 287).
    """
    try:
        schema = held._blueprint_schema
        if not callable(schema):
            raise TypeError(f"the schema is no callable: {schema!r}")
    except INTERNAL_FAULTS as error:
        raise internal_refusal(CORE_OBJECT, error) from error
    return schema


def _path(path: str) -> str:
    try:
        return blueprint_path(path)
    except PathRefused as error:
        raise WriteRefused(str(error)) from error


def _folder(held: Any) -> Path:
    """Return a domain's blueprint folder."""
    try:
        return Path(held.blueprint_folder)
    except INTERNAL_FAULTS as error:
        raise internal_refusal(CORE_OBJECT, error) from error


def _located(folder: Path, path: str) -> Path:
    """Return a blueprint's file, or refuse a link or a real path outside the folder.

    For the executor, in the job that then reads, writes or removes the file. A path
    that names no file yet has the real path of its first part that exists.
    """
    file = folder / path
    if os.path.islink(file):
        raise WriteRefused(
            f"The blueprint path {path} is a symbolic link. The tool reads, writes "
            "and deletes no file through a link."
        )
    real_folder = os.path.realpath(folder)
    real = os.path.realpath(file)
    try:
        inside = real != real_folder and (
            os.path.commonpath([real_folder, real]) == real_folder
        )
    except ValueError:
        # The two real paths are on different drives.
        inside = False
    if not inside:
        raise WriteRefused(
            f"The blueprint path {path} has a real path outside the domain's blueprint "
            "folder, through a link in one of its folders. The tool does not follow it."
        )
    return file


def _read_at(file: Path, path: str) -> str | None:
    """Return a file's text, or None when no file exists."""
    if not file.exists():
        return None
    if not file.is_file():
        raise WriteRefused(f"The blueprint path {path} is no file.")
    try:
        return file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise WriteRefused(
            f"The blueprint file {path} does not read: {error}"
        ) from error


def _read_text(folder: Path, path: str) -> str | None:
    """Return a blueprint file's text, or None when no file exists. For the executor."""
    return _read_at(_located(folder, path), path)


def _write_if_unchanged(
    folder: Path, path: str, expected: str | None, text: str
) -> None:
    """Write the new text, when the file still holds what the plan read. For the executor.

    The path check, the read, the compare and the write run in one job, with no wait
    between them. A new path's folders come into existence with the file, as core's save
    makes them.
    """
    file = _located(folder, path)
    if _read_at(file, path) != expected:
        raise WriteRefused(
            f"The blueprint file {path} changed after this call read it. Nothing "
            "changed. Make a new dry run."
        )
    file.parent.mkdir(parents=True, exist_ok=True)
    write_utf8_file_atomic(str(file), text)


def _remove(file: Path) -> None:
    """Remove one file."""
    file.unlink()


def _remove_if_unchanged(folder: Path, path: str, expected: str) -> None:
    """Remove the file, when it still holds what the plan read. For the executor.

    The path check, the read, the compare and the removal run in one job.
    """
    file = _located(folder, path)
    if _read_at(file, path) != expected:
        raise WriteRefused(
            "The blueprint file changed while the tool wrote its record, so the tool "
            "changed nothing. Make a new dry run, and use its change code."
        )
    _remove(file)


def _new_text(held: Any, domain: str, text: str) -> tuple[str, list[str]]:
    """Return the text that the file gets, and core's warnings, or refuse the text.

    The tag check runs first, so Home Assistant's loader parses no text with a tag that
    it runs. The domain's own schema renames an old key in place
    (helpers/config_validation.py line 1108), so it checks a copy, and the file gets
    the text that core's save writes from the text as it was given.
    """
    try:
        check_tags(text)
    except TextRefused as error:
        raise WriteRefused(str(error)) from error
    schema = _domain_schema(held)
    try:
        data = parse_yaml(text)
        Blueprint(copy.deepcopy(data), expected_domain=domain, schema=schema)
        made = Blueprint(data, expected_domain=domain, schema=BLUEPRINT_SCHEMA)
    except HomeAssistantError as error:
        raise WriteRefused(f"Home Assistant refuses the blueprint: {error}") from error
    return str(made.yaml()), list(made.validate() or [])


def _used_by(hass: HomeAssistant, domain: str, path: str) -> list[str]:
    """Return each entity that uses the blueprint, as core's own check names them."""
    try:
        return list(USERS[domain](hass, path))
    except INTERNAL_FAULTS as error:
        raise internal_refusal(
            f"The integration {domain}'s blueprint lookup", error
        ) from error


def _state(hass: HomeAssistant, entity_id: str) -> str | None:
    state = hass.states.get(entity_id)
    return None if state is None else str(state.state)


def _states(hass: HomeAssistant, entity_ids: list[str]) -> list[dict[str, Any]]:
    """Return each entity with its state, or None for an entity with no state."""
    return [
        {"entity_id": entity_id, "state": _state(hass, entity_id)}
        for entity_id in entity_ids
    ]


def _kept(change: BlueprintChange, text: str | None) -> dict[str, Any] | None:
    """Return what a record keeps for a blueprint file: its domain, path and text."""
    if text is None:
        return None
    return {"domain": change.domain, "path": change.path, "yaml": text}


def _check_code(change: BlueprintChange, code: str, what: str) -> None:
    if code != change.code:
        raise WriteRefused(
            f"The change code is not the code of this {what}. Either the blueprint "
            "file changed after the dry run, or this call names other values than "
            "the dry run. Make a new dry run, and use its change code."
        )


async def _async_record(
    hass: HomeAssistant,
    context: Context | None,
    tool: str,
    change: BlueprintChange,
    after: str | None,
) -> str:
    """Write the record of a change that is about to happen, and return its path."""
    time = datetime.datetime.now(datetime.UTC)
    key = record_key(change.domain, change.path)
    content = record(
        time=time,
        tool=tool,
        user_id=context.user_id if context else None,
        kind=RECORD_KIND,
        key=key,
        before=_kept(change, change.now),
        after=_kept(change, after),
    )
    path: str = await hass.async_add_executor_job(
        write_record,
        hass.config.path(*RECORD_FOLDER),
        record_name(time, RECORD_KIND, key),
        content,
    )
    return path


async def _async_reset(held: Any, faults: list[str]) -> None:
    """Reset the domain's blueprint cache after a change that is made.

    When the core object faults here, the change is made already, so the fault joins
    the result's faults and stops nothing.
    """
    try:
        await held.async_reset_cache()
    except INTERNAL_FAULTS as error:
        faults.append(str(internal_refusal(CORE_OBJECT, error)))


async def _async_shielded[T](
    hass: HomeAssistant, name: str, change: Coroutine[Any, Any, T]
) -> T:
    """Run a change as a task of Home Assistant, and return its result.

    When the caller's task gets a cancel, such as at the MCP request's 60s limit, the
    change still runs each step from the file write to the reload (finding B7).
    """
    return await asyncio.shield(hass.async_create_task(change, name))


async def async_plan_save(
    hass: HomeAssistant, domain: str, path: str, text: str
) -> BlueprintChange:
    """Return what a save would write, and change nothing."""
    held = _domain_blueprints(hass, domain)
    path = _path(path)
    new, warnings = _new_text(held, domain, text)
    now = await hass.async_add_executor_job(_read_text, _folder(held), path)
    used_by = _used_by(hass, domain, path)
    return BlueprintChange(
        domain=domain,
        path=path,
        now=now,
        new=new,
        used_by=used_by,
        # Core reloads after a save over a file that exists. An entity that names a
        # path with no file loads the blueprint only at a reload, so it gets one too.
        # A save changes nothing when the file holds the new text already.
        reloads=(now is not None or bool(used_by)) and now != new,
        warnings=warnings,
        code=write_code({"domain": domain, "path": path, "now": now}, new),
    )


async def async_save(
    hass: HomeAssistant,
    domain: str,
    path: str,
    text: str,
    code: str,
    *,
    tool: str,
    context: Context | None,
) -> BlueprintApplied:
    """Save the blueprint file, when the code is the change code of this change."""
    return await _async_shielded(
        hass,
        f"{DOMAIN} save blueprint {domain} {path}",
        _async_save(hass, domain, path, text, code, tool=tool, context=context),
    )


async def _async_save(
    hass: HomeAssistant,
    domain: str,
    path: str,
    text: str,
    code: str,
    *,
    tool: str,
    context: Context | None,
) -> BlueprintApplied:
    faults: list[str] = []
    async with _lock(hass):
        change = await async_plan_save(hass, domain, path, text)
        _check_code(change, code, "change")
        assert change.new is not None
        if not change.changes:
            return BlueprintApplied(
                domain=domain,
                path=change.path,
                after=change.now,
                used_by=_states(hass, change.used_by),
                reloaded=False,
                record_path=None,
                changed=False,
            )
        held = _domain_blueprints(hass, domain)
        folder = _folder(held)
        before = {entity_id: _state(hass, entity_id) for entity_id in change.used_by}
        record_path = await _async_record(hass, context, tool, change, change.new)
        try:
            await hass.async_add_executor_job(
                _write_if_unchanged, folder, change.path, change.now, change.new
            )
        except WriteRefused:
            await hass.async_add_executor_job(remove_record, record_path)
            raise
        except (OSError, HomeAssistantError) as error:
            # A failed write, such as on a full disk, changed nothing, so its record
            # goes too (finding B6).
            await hass.async_add_executor_job(remove_record, record_path)
            raise WriteRefused(f"The file write failed: {error}") from error
        await _async_reset(held, faults)
    reload_error: str | None = None
    if change.reloads:
        try:
            await hass.services.async_call(
                domain, RELOAD, {}, blocking=True, context=context
            )
        except HomeAssistantError as error:
            reload_error = str(error) or type(error).__name__
    load_error: str | None = None
    try:
        await held.async_get_blueprint(change.path)
    except HomeAssistantError as error:
        load_error = str(error) or type(error).__name__
    except INTERNAL_FAULTS as error:
        load_error = str(internal_refusal(CORE_OBJECT, error))
    after = await hass.async_add_executor_job(_read_text, folder, change.path)
    try:
        users = _used_by(hass, domain, change.path)
    except WriteRefused as error:
        faults.append(str(error))
        users = list(before)
    return BlueprintApplied(
        domain=domain,
        path=change.path,
        after=after,
        used_by=_states(hass, users),
        reloaded=change.reloads and reload_error is None,
        record_path=record_path,
        reload_error=reload_error,
        load_error=load_error,
        # An entity that ran before the reload and is unavailable after it does not
        # run the new version, such as an automation that lacks a new input.
        made_unavailable=[
            entity_id
            for entity_id in users
            if before.get(entity_id) not in (None, UNAVAILABLE)
            and _state(hass, entity_id) == UNAVAILABLE
        ],
        faults=faults,
    )


async def async_plan_delete(
    hass: HomeAssistant, domain: str, path: str
) -> BlueprintChange:
    """Return the blueprint file that a delete would remove, and change nothing.

    A blueprint that an entity uses is refused, as core refuses it.
    """
    held = _domain_blueprints(hass, domain)
    path = _path(path)
    now = await hass.async_add_executor_job(_read_text, _folder(held), path)
    if now is None:
        raise WriteRefused(
            f"The {domain} blueprint folder holds no blueprint file {path}. Home "
            "Assistant's tool blueprint__list_blueprints names each one."
        )
    used_by = _used_by(hass, domain, path)
    if used_by:
        raise BlueprintUsed(domain, path, used_by)
    return BlueprintChange(
        domain=domain,
        path=path,
        now=now,
        new=None,
        used_by=[],
        reloads=False,
        warnings=[],
        code=write_code({"domain": domain, "path": path, "now": now}, None),
    )


async def async_delete(
    hass: HomeAssistant,
    domain: str,
    path: str,
    code: str,
    *,
    tool: str,
    context: Context | None,
) -> BlueprintApplied:
    """Delete the blueprint file, when the code is the change code of this removal."""
    return await _async_shielded(
        hass,
        f"{DOMAIN} delete blueprint {domain} {path}",
        _async_delete(hass, domain, path, code, tool=tool, context=context),
    )


async def _async_delete(
    hass: HomeAssistant,
    domain: str,
    path: str,
    code: str,
    *,
    tool: str,
    context: Context | None,
) -> BlueprintApplied:
    faults: list[str] = []
    async with _lock(hass):
        change = await async_plan_delete(hass, domain, path)
        _check_code(change, code, "removal")
        assert change.now is not None
        held = _domain_blueprints(hass, domain)
        folder = _folder(held)
        record_path = await _async_record(hass, context, tool, change, None)
        try:
            # The record write waits in the executor, and an entity can start to use
            # the blueprint then. So the use check runs again, as core's removal runs
            # it, and then one job compares the file and removes it. An entity that
            # starts to use the blueprint while that job runs is not seen, as in core's
            # removal, which runs its check before its executor job too
            # (components/blueprint/models.py lines 368 to 374).
            used_by = _used_by(hass, domain, change.path)
            if used_by:
                raise BlueprintUsed(domain, change.path, used_by)
            await hass.async_add_executor_job(
                _remove_if_unchanged, folder, change.path, change.now
            )
        except WriteRefused:
            await hass.async_add_executor_job(remove_record, record_path)
            raise
        except OSError as error:
            # A failed removal leaves the file, so its record goes too.
            await hass.async_add_executor_job(remove_record, record_path)
            raise WriteRefused(f"The file's removal failed: {error}") from error
        # Core's removal clears the path in the domain's cache, and the reset clears
        # each path.
        await _async_reset(held, faults)
        after = await hass.async_add_executor_job(_read_text, folder, change.path)
    return BlueprintApplied(
        domain=domain,
        path=change.path,
        after=after,
        used_by=[],
        reloaded=False,
        record_path=record_path,
        faults=faults,
    )
