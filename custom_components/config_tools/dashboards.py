"""The UI's dashboards: what the tools read, and how a tool changes one.

Home Assistant keeps one object for each dashboard, in the data that its integration
lovelace holds, under the dashboard's URL path. The object loads and saves its
dashboard's whole configuration. The default dashboard has the key None there, or the
key "lovelace" when it has an entry of its own, and a tool names it "lovelace" in both
cases. A dashboard with no stored configuration is one that Home Assistant generates.

A change is a list of operations on configuration parts, as the module pointers
describes them. The tool builds the new whole configuration and saves it, because Home
Assistant saves a dashboard only whole. Home Assistant does not validate the
configuration of a dashboard at a save: a wrong card shows its error in the browser.

A dashboard's settings, such as its title, are in its entry in Home Assistant's
dashboard collection. The tools make, change and delete an entry with the UI's own
commands, as the module dashboard_settings describes them, because the collection has
no other interface. A delete of an entry also deletes its configuration
(components/lovelace/__init__.py lines 193 to 199 of 2026.12.0b3).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import datetime
from typing import Any

import probatio

from homeassistant.components.frontend import async_panel_exists
from homeassistant.components.lovelace.const import (
    LOVELACE_DATA,
    MODE_STORAGE,
    ConfigNotFound,
)
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.yaml import dump

from .commands import async_change, async_send, command_schema
from .const import DOMAIN
from .core_internals import INTERNAL_FAULTS, internal_refusal
from .dashboard_settings import (
    DEFAULT_URL_PATH,
    ENTRY_ID,
    ID_KEY,
    SettingRefused,
    command,
    create_fields,
    find_entry,
    update_fields,
    updated,
)
from .definitions import WriteRefused
from .items import as_json, change_code, write_code
from .parts import Filters, find, part_type
from .pointers import PointerError, changes, outline, resolve
from .records import RECORD_FOLDER, record, record_name, remove_record, write_record

# The default dashboard's name in each tool, which is also its URL path.
DEFAULT_NAME = DEFAULT_URL_PATH
# The kind of item in a record file and in its name: a dashboard's configuration, or a
# whole dashboard in the record of its removal.
RECORD_KIND = "dashboard"
# The kind of item in the record of a change to a dashboard's settings.
SETTINGS_KIND = "dashboard_settings"
# How a caller sees a dashboard after a command with no clear result.
STILL_TEXT = (
    "The command can still change the dashboard, so list the dashboards to see its "
    "state."
)
# The keys of a dashboard's entry that the list of dashboards shows.
ENTRY_KEYS: tuple[str, ...] = ("title", "icon", "show_in_sidebar", "require_admin")


@dataclass(frozen=True, slots=True)
class DashboardChange:
    """What a list of operations would do to one dashboard."""

    name: str
    # The whole configuration now and after the change. None stands for a dashboard
    # with no stored configuration.
    now: dict[str, Any] | None
    new: dict[str, Any] | None
    # One entry for each operation: the kind, the path, and the part now and after.
    parts: list[dict[str, Any]]
    # The change code of this change.
    code: str


@dataclass(frozen=True, slots=True)
class DashboardApplied:
    """A change of a dashboard that is made."""

    name: str
    # The whole configuration that Home Assistant holds after the change, or None.
    after: dict[str, Any] | None
    parts: list[dict[str, Any]]
    record_path: str


@dataclass(frozen=True, slots=True)
class SettingsChange:
    """What one call would change for one dashboard's entry."""

    name: str
    # The dashboard's entry now and after. None stands for no entry.
    now: dict[str, Any] | None
    new: dict[str, Any] | None
    # The fields that the command sends. None stands for a delete.
    sends: dict[str, Any] | None
    # The dashboard's whole configuration now, which a delete removes. None stands for
    # a dashboard that Home Assistant generates.
    config: dict[str, Any] | None
    # The change code of this change.
    code: str


@dataclass(frozen=True, slots=True)
class SettingsApplied:
    """A change of a dashboard's entry that is made."""

    name: str
    # The entry that Home Assistant holds after the change, or None for no entry.
    after: dict[str, Any] | None
    record_path: str


def shown(value: Any) -> Any:
    """Return a part of a configuration as a caller reads it.

    An object and a list become YAML text, as the UI editor shows them. A text,
    a number, a truth value and None stay as they are.
    """
    return str(dump(as_json(value))) if isinstance(value, (dict, list)) else value


def _data(hass: HomeAssistant) -> Any:
    """Return the integration lovelace's data, or refuse when it is not loaded."""
    data = hass.data.get(LOVELACE_DATA)
    if data is None:
        raise WriteRefused(
            "Home Assistant holds no dashboards: its integration lovelace is not loaded."
        )
    return data


def _named(hass: HomeAssistant) -> dict[str, Any]:
    """Return each dashboard object under the name that a tool uses for it.

    The default dashboard with no entry of its own gets the name "lovelace", unless a
    dashboard with an entry has that URL path.
    """
    dashboards = _data(hass).dashboards
    found: dict[str, Any] = {
        key: dashboard for key, dashboard in dashboards.items() if key is not None
    }
    if DEFAULT_NAME not in found and None in dashboards:
        found = {DEFAULT_NAME: dashboards[None], **found}
    return found


def _find(hass: HomeAssistant, name: str) -> Any:
    dashboard = _named(hass).get(name)
    if dashboard is None:
        raise WriteRefused(
            f"No dashboard has the URL path {name!r}. The tool that lists the "
            "dashboards names each one."
        )
    return dashboard


async def _async_config(dashboard: Any) -> dict[str, Any] | None:
    """Return the stored configuration of a dashboard, or None when it has none."""
    try:
        config: dict[str, Any] = await dashboard.async_load(False)
    except ConfigNotFound:
        return None
    return config


def _lock(hass: HomeAssistant) -> asyncio.Lock:
    """Return the one lock of this integration for the dashboards."""
    lock: asyncio.Lock = hass.data.setdefault(DOMAIN, {}).setdefault(
        f"{RECORD_KIND}_lock", asyncio.Lock()
    )
    return lock


async def async_list(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Return each dashboard with its name, its mode and what its entry holds."""
    listed: list[dict[str, Any]] = []
    for name, dashboard in _named(hass).items():
        entry: dict[str, Any] = {"dashboard": name, "mode": dashboard.mode}
        for key in ENTRY_KEYS:
            if dashboard.config and key in dashboard.config:
                entry[key] = dashboard.config[key]
        try:
            config = await _async_config(dashboard)
        except (HomeAssistantError, OSError) as error:
            # A YAML dashboard whose file does not parse, or whose file is gone after
            # a load, fails only its own row.
            entry["error"] = f"Home Assistant cannot load the dashboard: {error}"
            listed.append(entry)
            continue
        if config is None:
            entry["generated"] = True
        else:
            entry["views"] = len(outline(config)["views"])
        listed.append(entry)
    return listed


async def async_get(hass: HomeAssistant, name: str, path: str | None) -> dict[str, Any]:
    """Return the outline of a dashboard, or the part that a path names.

    Both forms hold the whole configuration's change code.
    """
    dashboard = _find(hass, name)
    try:
        config = await _async_config(dashboard)
    except (HomeAssistantError, OSError) as error:
        # A YAML dashboard whose file does not parse, or whose file is gone after a
        # load: core's getmtime raises FileNotFoundError (finding C5).
        raise WriteRefused(
            f"Home Assistant cannot load the dashboard: {error}"
        ) from error
    result: dict[str, Any] = {
        "dashboard": name,
        "mode": dashboard.mode,
        "generated": config is None,
        "change_code": change_code(config),
    }
    if config is None:
        return result
    if path is None:
        # A YAML dashboard can hold a value that JSON cannot, such as a date.
        return {**result, **as_json(outline(config))}
    try:
        part = resolve(config, path)
    except PointerError as error:
        raise WriteRefused(str(error)) from error
    # as_json first, so a scalar part such as a date also comes back as text (C5).
    plain = as_json(part)
    return {**result, "path": path, "config": plain, "yaml": shown(plain)}


async def async_find_parts(
    hass: HomeAssistant,
    names: list[str] | None,
    views: list[str],
    filters: Filters,
    include_config: bool,
    limit: int,
) -> dict[str, Any]:
    """Return each matching part in the named dashboards, or in each dashboard.

    The result holds at most `limit` matches, and the count of all matches. A dashboard
    that Home Assistant generates, or that does not load, is in the list `skipped`.
    """
    named = _named(hass)
    unknown = [name for name in names or [] if name not in named]
    if unknown:
        raise WriteRefused(
            f"No dashboard has the URL path {unknown[0]!r}. The tool that lists the "
            "dashboards names each one."
        )
    matches: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    count = 0
    for name in names or list(named):
        try:
            config = await _async_config(named[name])
        except (HomeAssistantError, OSError) as error:
            skipped.append(
                {"dashboard": name, "error": f"Home Assistant cannot load it: {error}"}
            )
            continue
        if config is None:
            skipped.append({"dashboard": name, "generated": True})
            continue
        # A YAML dashboard can hold a value that JSON cannot, such as a date.
        for part in find(as_json(config), filters, views):
            count += 1
            if len(matches) >= limit:
                continue
            row: dict[str, Any] = {
                "dashboard": name,
                "pointer": part.pointer,
                "kind": part.kind,
                "type": part_type(part),
                "view_title": part.view_title,
            }
            if include_config:
                row["yaml"] = shown(part.value)
            matches.append(row)
    return {"matches": matches, "count": count, "skipped": skipped}


async def _async_plan(
    hass: HomeAssistant, name: str, operations: list[Any]
) -> tuple[DashboardChange, Any]:
    dashboard = _find(hass, name)
    if dashboard.mode != MODE_STORAGE:
        raise WriteRefused(
            f"The dashboard {name!r} is in the mode {dashboard.mode!r}: a YAML file "
            "holds it, the UI cannot edit it, and this tool does not change it."
        )
    now = await _async_config(dashboard)
    try:
        new, parts = changes(as_json(now), operations)
    except PointerError as error:
        raise WriteRefused(str(error)) from error
    if new is not None and not isinstance(new, dict):
        raise WriteRefused("The whole configuration of a dashboard is an object.")
    code = write_code({"dashboard": name, "now": now}, new)
    return DashboardChange(
        name=name, now=now, new=new, parts=parts, code=code
    ), dashboard


async def async_plan(
    hass: HomeAssistant, name: str, operations: list[Any]
) -> DashboardChange:
    """Return what the operations would change, and change nothing."""
    return (await _async_plan(hass, name, operations))[0]


async def async_apply(
    hass: HomeAssistant,
    name: str,
    operations: list[Any],
    code: str,
    *,
    tool: str,
    context: Context | None,
) -> DashboardApplied:
    """Make the change, when the code is the change code of this change.

    The dashboard changes under the lock, after the record of its whole configuration.
    A change that leaves no configuration deletes the stored one, so Home Assistant
    generates the dashboard again.
    """
    async with _lock(hass):
        change, dashboard = await _async_plan(hass, name, operations)
        if code != change.code:
            raise WriteRefused(
                "The change code is not the code of this change. Either the dashboard "
                "changed after the dry run, or this call names other operations than "
                "the dry run. Make a new dry run, and use its change code."
            )
        time = datetime.datetime.now(datetime.UTC)
        content = record(
            time=time,
            tool=tool,
            user_id=context.user_id if context else None,
            kind=RECORD_KIND,
            key=name,
            before=change.now,
            after=change.new,
        )
        record_path: str = await hass.async_add_executor_job(
            write_record,
            hass.config.path(*RECORD_FOLDER),
            record_name(time, RECORD_KIND, name),
            content,
        )
        # The record write waits in the executor, and the UI's editor can save the
        # dashboard meanwhile, outside this lock (finding C1). A loaded dashboard's
        # async_load and the start of async_save do not wait, so the new read and the
        # save below run with no other code between them.
        if await _async_config(dashboard) != change.now:
            await hass.async_add_executor_job(remove_record, record_path)
            raise WriteRefused(
                "The dashboard changed while the tool wrote its record, so the tool "
                "changed nothing. Make a new dry run, and use its change code."
            )
        if change.new is None:
            await dashboard.async_delete()
        else:
            await dashboard.async_save(change.new)
        after = await _async_config(dashboard)
    return DashboardApplied(
        name=name,
        after=after,
        parts=change.parts,
        record_path=record_path,
    )


async def async_resources(hass: HomeAssistant) -> dict[str, Any]:
    """Return the resource mode, and each resource that the dashboards load."""
    data = _data(hass)
    try:
        resources = data.resources
        if getattr(resources, "loaded", True):
            listed = resources.async_items() or []
        else:
            # The collection's first load moves an old default dashboard's resources
            # into the resource store and saves both files
            # (components/lovelace/resources.py lines 97 to 130 of 2026.11.3). This
            # tool only reads, so it reads the store and leaves the load to Home
            # Assistant. The store has no public reader (finding C2).
            stored = await resources.store.async_load()
            listed = (stored or {}).get("items", [])
        mode = data.resource_mode
    except INTERNAL_FAULTS as error:
        raise internal_refusal("The dashboard resource collection", error) from error
    return {
        "resource_mode": mode,
        "resources": [as_json(item) for item in listed],
    }


def _user(context: Context | None) -> str | None:
    return context.user_id if context else None


async def _async_entries(
    hass: HomeAssistant, context: Context | None
) -> list[dict[str, Any]]:
    """Return the UI's dashboard list: each entry, as the list command gives it.

    The command runs as the call's user, so a call with no user is refused here,
    before a record exists.
    """
    entries: list[dict[str, Any]] = await async_send(
        hass, _user(context), command("list")
    )
    return entries


def _checked(hass: HomeAssistant, message: dict[str, Any]) -> dict[str, Any]:
    """Return a command's fields as the schema of Home Assistant gives them back.

    The schema is the one that Home Assistant validates the command with, so a dry run
    refuses what the command would refuse, and it shows each default value.
    """
    schema = command_schema(hass, message["type"])
    if schema is None:
        raise WriteRefused(
            f"Home Assistant has no command {message['type']}. Its integration "
            "lovelace is not loaded, or Home Assistant runs in its recovery mode."
        )
    try:
        checked: dict[str, Any] = schema({"id": 1, **message})
    except probatio.Invalid as error:
        raise WriteRefused(f"Home Assistant refuses the settings: {error}") from error
    return {
        key: value
        for key, value in checked.items()
        if key not in ("id", "type", ID_KEY)
    }


async def _async_held(
    hass: HomeAssistant, context: Context | None, name: str, action: str
) -> tuple[Any, dict[str, Any]]:
    """Return a dashboard and its entry, or refuse one with no settings to edit.

    A dashboard of a YAML file has no entry that the UI edits, and nor has the default
    dashboard while Home Assistant holds it with no entry.
    """
    dashboard = _find(hass, name)
    if dashboard.mode != MODE_STORAGE:
        raise WriteRefused(
            f"The dashboard {name!r} is in the mode {dashboard.mode!r}: a YAML file "
            f"holds it, the UI cannot edit it, and this tool does not {action} it."
        )
    entry = find_entry(await _async_entries(hass, context), name)
    if entry is None or ENTRY_ID not in entry:
        raise WriteRefused(
            f"Home Assistant holds the dashboard {name!r} itself, with no entry in its "
            f"dashboard list, so this tool does not {action} its settings."
        )
    return dashboard, dict(entry)


def _settings_refusal(error: SettingRefused) -> WriteRefused:
    return WriteRefused(str(error))


def _entry_after(hass: HomeAssistant, name: str) -> dict[str, Any] | None:
    """Return the entry that Home Assistant holds for a dashboard now, or None."""
    dashboard = _named(hass).get(name)
    if dashboard is None or not dashboard.config:
        return None
    return dict(dashboard.config)


async def _async_record(
    hass: HomeAssistant,
    context: Context | None,
    tool: str,
    kind: str,
    key: str,
    before: Any,
    after: Any,
) -> str:
    """Write the record of a change that is about to happen, and return its path."""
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


def _check_code(change: SettingsChange, code: str, what: str) -> None:
    if code != change.code:
        raise WriteRefused(
            f"The change code is not the code of this {what}. Either the dashboard "
            "changed after the dry run, or this call names other values than the dry "
            "run. Make a new dry run, and use its change code."
        )


async def _async_unchanged(
    hass: HomeAssistant,
    context: Context | None,
    change: SettingsChange,
    record_path: str,
    with_config: bool,
) -> None:
    """Refuse when the dashboard changed while the tool wrote its record.

    The record write waits in the executor, and the UI can change the dashboard then,
    outside this integration's lock (finding C1).
    """
    entry = find_entry(await _async_entries(hass, context), change.name)
    same = entry is not None and dict(entry) == change.now
    if same and with_config:
        try:
            same = await _async_config(_find(hass, change.name)) == change.config
        except (WriteRefused, HomeAssistantError, OSError):
            same = False
    if not same:
        await hass.async_add_executor_job(remove_record, record_path)
        raise WriteRefused(
            "The dashboard changed while the tool wrote its record, so the tool "
            "changed nothing. Make a new dry run, and use its change code."
        )


async def async_plan_create(
    hass: HomeAssistant,
    context: Context | None,
    url_path: str,
    given: dict[str, Any],
) -> SettingsChange:
    """Return the entry that a new dashboard would get, and change nothing.

    The dry run runs each check that the command runs before a change: the UI dialog's
    form, the URL path's hyphen, a panel at the URL path, and the schema
    (components/lovelace/dashboard.py lines 286 to 303).
    """
    _data(hass)
    try:
        fields = create_fields(url_path, given)
    except SettingRefused as error:
        raise _settings_refusal(error) from error
    entries = await _async_entries(hass, context)
    if (
        async_panel_exists(hass, url_path)
        or url_path in _named(hass)
        or find_entry(entries, url_path) is not None
    ):
        raise WriteRefused(
            f"The URL path {url_path!r} is in use already: a dashboard or a page of "
            "Home Assistant has it. Give another URL path."
        )
    new = _checked(hass, command("create", fields=fields))
    return SettingsChange(
        name=url_path,
        now=None,
        new=new,
        sends=fields,
        config=None,
        code=write_code({"dashboard": url_path, "now": None}, new),
    )


async def async_create(
    hass: HomeAssistant,
    context: Context | None,
    url_path: str,
    given: dict[str, Any],
    code: str,
    *,
    tool: str,
) -> SettingsApplied:
    """Make the dashboard, when the code is the change code of this change."""
    async with _lock(hass):
        change = await async_plan_create(hass, context, url_path, given)
        _check_code(change, code, "change")
        record_path = await _async_record(
            hass, context, tool, SETTINGS_KIND, url_path, None, change.new
        )
        await async_change(
            hass,
            _user(context),
            command("create", fields=change.sends),
            record_path,
            STILL_TEXT,
        )
        after = _entry_after(hass, url_path)
    return SettingsApplied(name=url_path, after=after, record_path=record_path)


async def async_plan_update(
    hass: HomeAssistant, context: Context | None, name: str, given: dict[str, Any]
) -> SettingsChange:
    """Return a dashboard's entry now and after a change, and change nothing.

    Core puts the changed settings over the entry (components/lovelace/dashboard.py
    lines 311 to 320), so a call gives only the settings to change.
    """
    _dashboard, entry = await _async_held(hass, context, name, "change")
    try:
        fields = update_fields(given)
    except SettingRefused as error:
        raise _settings_refusal(error) from error
    checked = _checked(hass, command("update", entry[ENTRY_ID], fields))
    new = updated(entry, checked)
    return SettingsChange(
        name=name,
        now=entry,
        new=new,
        sends=fields,
        config=None,
        code=write_code({"dashboard": name, "now": entry}, new),
    )


async def async_update(
    hass: HomeAssistant,
    context: Context | None,
    name: str,
    given: dict[str, Any],
    code: str,
    *,
    tool: str,
) -> SettingsApplied:
    """Change the dashboard's settings, when the code is the change code of this change."""
    async with _lock(hass):
        change = await async_plan_update(hass, context, name, given)
        _check_code(change, code, "change")
        assert change.now is not None
        record_path = await _async_record(
            hass, context, tool, SETTINGS_KIND, name, change.now, change.new
        )
        await _async_unchanged(hass, context, change, record_path, with_config=False)
        await async_change(
            hass,
            _user(context),
            command("update", change.now[ENTRY_ID], change.sends),
            record_path,
            STILL_TEXT,
        )
        after = _entry_after(hass, name)
    return SettingsApplied(name=name, after=after, record_path=record_path)


async def async_plan_delete(
    hass: HomeAssistant, context: Context | None, name: str
) -> SettingsChange:
    """Return the dashboard that a delete would remove, and change nothing.

    The default dashboard stays: Home Assistant holds it itself, and registers its
    panel again after the removal of its entry (components/lovelace/__init__.py lines
    196 to 198).
    """
    _data(hass)
    if name == DEFAULT_NAME:
        raise WriteRefused(
            "This tool does not delete the default dashboard, which Home Assistant "
            "holds itself."
        )
    dashboard, entry = await _async_held(hass, context, name, "delete")
    try:
        config = await _async_config(dashboard)
    except (HomeAssistantError, OSError) as error:
        # A storage file that does not parse or does not read: the record could not
        # keep the configuration, so the delete stops here.
        raise WriteRefused(
            f"Home Assistant cannot load the dashboard's configuration: {error}. The "
            "tool deletes no dashboard whose configuration its record cannot keep."
        ) from error
    return SettingsChange(
        name=name,
        now=entry,
        new=None,
        sends=None,
        config=config,
        code=write_code(
            {"dashboard": name, "now": {"settings": entry, "config": config}}, None
        ),
    )


async def async_delete(
    hass: HomeAssistant,
    context: Context | None,
    name: str,
    code: str,
    *,
    tool: str,
) -> SettingsApplied:
    """Delete the dashboard with its configuration, when the code fits this removal.

    The record keeps the entry and the whole configuration, from which the tools that
    make a dashboard and save its configuration can make it again.
    """
    async with _lock(hass):
        change = await async_plan_delete(hass, context, name)
        _check_code(change, code, "removal")
        assert change.now is not None
        record_path = await _async_record(
            hass,
            context,
            tool,
            RECORD_KIND,
            name,
            {"settings": change.now, "config": change.config},
            None,
        )
        await _async_unchanged(hass, context, change, record_path, with_config=True)
        await async_change(
            hass,
            _user(context),
            command("delete", change.now[ENTRY_ID]),
            record_path,
            STILL_TEXT,
        )
        after = _entry_after(hass, name)
    return SettingsApplied(name=name, after=after, record_path=record_path)
