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
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import datetime
from typing import Any

from homeassistant.components.lovelace.const import (
    LOVELACE_DATA,
    MODE_STORAGE,
    ConfigNotFound,
)
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.yaml import dump

from .const import DOMAIN
from .core_internals import INTERNAL_FAULTS, internal_refusal
from .definitions import WriteRefused
from .items import as_json, change_code, write_code
from .pointers import PointerError, changes, outline, resolve
from .records import RECORD_FOLDER, record, record_name, remove_record, write_record

# The default dashboard's name in each tool, which is also its URL path.
DEFAULT_NAME = "lovelace"
# The kind of item in a record file and in its name.
RECORD_KIND = "dashboard"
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
