"""The settings of a dashboard, with no import from Home Assistant.

A dashboard that the UI makes has an entry in Home Assistant's dashboard collection. The
UI's dialog for a dashboard edits the entry's settings: the URL path, the title, the
icon, whether only an administrator can open it, and whether the sidebar shows it. A
dashboard's configuration, with its views and cards, is apart from its settings.

The UI lists, makes, changes and deletes an entry with four WebSocket API commands
(components/lovelace/__init__.py lines 250 to 256 of 2026.12.0b3). This module checks
the settings that a tool gets, and builds those commands.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import re
from typing import Any

# The type of each command starts with this text.
COMMAND_PREFIX = "lovelace/dashboards"
# The key that names a dashboard's entry in an update and in a delete command.
ID_KEY = "dashboard_id"
# The key of an entry's ID in the UI's dashboard list. Core makes the ID from the URL
# path when it makes the entry (components/lovelace/dashboard.py lines 305 to 309).
ENTRY_ID = "id"
URL_PATH = "url_path"
TITLE = "title"
ICON = "icon"
# The settings, in the order that the UI's dialog shows them, and the mode, which core
# keeps in each entry.
SETTING_KEYS: tuple[str, ...] = (
    URL_PATH,
    TITLE,
    ICON,
    "require_admin",
    "show_in_sidebar",
    "mode",
)
# The settings that a call can give. Core's update command takes no URL path and no
# mode (components/lovelace/const.py lines 80 to 98).
GIVEN_KEYS: tuple[str, ...] = (TITLE, ICON, "require_admin", "show_in_sidebar")
# The default dashboard's URL path.
DEFAULT_URL_PATH = "lovelace"
# The mode of each dashboard that the UI makes and edits.
MODE_STORAGE = "storage"
# The form of a new URL path: letters, digits and "_", with one or more hyphens between
# two such runs, and no hyphen at either end. The UI dialog's own form takes the same
# characters with a hyphen at either end too (frontend 20261028.5, file
# src/panels/config/lovelace/dashboards/dialog-lovelace-dashboard-detail.ts, line 354).
URL_PATH_FORM = re.compile(r"[A-Za-z0-9_]+(?:-+[A-Za-z0-9_]+)+")


class SettingRefused(Exception):
    """Settings that the tools do not send. The message is for the caller."""


def command(
    action: str,
    dashboard_id: str | None = None,
    fields: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return one command with no message ID: list, create, update or delete."""
    built: dict[str, Any] = {"type": f"{COMMAND_PREFIX}/{action}"}
    if dashboard_id is not None:
        built[ID_KEY] = dashboard_id
    built.update(fields or {})
    return built


def check_url_path(url_path: str) -> str:
    """Return a new dashboard's URL path, or refuse one that the UI's dialog refuses.

    Core refuses a URL path with no hyphen (components/lovelace/dashboard.py lines 291
    to 294). The UI's dialog also refuses each character other than a letter, a digit,
    "_" and "-", so the URL path fits a browser's address. This tool also refuses a
    hyphen at either end, so a hyphen always stands between two other characters.
    """
    if url_path == DEFAULT_URL_PATH or not URL_PATH_FORM.fullmatch(url_path):
        raise SettingRefused(
            f"The URL path {url_path!r} does not fit: a URL path holds letters, "
            "digits, _ and -, with a hyphen between two other characters, such as "
            "house-plan."
        )
    return url_path


def remake_warning(url_path: str) -> str | None:
    """Return a warning for a dashboard that the creation tool cannot make again.

    Core makes a dashboard with a URL path of no hyphen only for its own needs, such as
    the map of onboarding (components/lovelace/__init__.py lines 293 to 312), and the
    creation command refuses such a URL path. None stands for no warning.
    """
    try:
        check_url_path(url_path)
    except SettingRefused:
        return (
            f"After the removal, config_tools__create_dashboard cannot make the "
            f"dashboard {url_path!r} again, because its URL path does not fit a new "
            "dashboard. The record keeps its settings and its configuration all the "
            "same."
        )
    return None


def given_settings(arguments: Mapping[str, Any]) -> dict[str, Any]:
    """Return the settings that a call's arguments give."""
    return {key: arguments[key] for key in GIVEN_KEYS if key in arguments}


def _check_title(fields: Mapping[str, Any]) -> None:
    """Refuse a title with no character other than a space, as the UI's dialog does."""
    if TITLE in fields and not str(fields[TITLE]).strip():
        raise SettingRefused(
            "A dashboard's title needs a character other than a space."
        )


def create_fields(url_path: str, given: Mapping[str, Any]) -> dict[str, Any]:
    """Return the fields for the command that makes a dashboard.

    The fields are what the UI's dialog sends: the URL path, the given settings, and
    the mode storage. An empty icon sends no icon, as the dialog does. A setting that
    the call does not give takes core's default when the command's schema runs.
    """
    check_url_path(url_path)
    if TITLE not in given:
        raise SettingRefused("A new dashboard needs a title.")
    _check_title(given)
    fields: dict[str, Any] = {URL_PATH: url_path, **given, "mode": MODE_STORAGE}
    if not fields.get(ICON):
        fields.pop(ICON, None)
    return fields


def update_fields(given: Mapping[str, Any]) -> dict[str, Any]:
    """Return the fields for the command that changes a dashboard's settings.

    An empty icon sends the icon None, which removes the icon from the entry
    (components/lovelace/dashboard.py lines 311 to 320).
    """
    if not given:
        raise SettingRefused(
            "Give at least one setting to change: "
            f"{', '.join(GIVEN_KEYS)}. A URL path does not change."
        )
    _check_title(given)
    fields = dict(given)
    if fields.get(ICON) == "":
        fields[ICON] = None
    return fields


def updated(entry: Mapping[str, Any], fields: Mapping[str, Any]) -> dict[str, Any]:
    """Return a dashboard's entry after a change, as core makes it.

    Core puts the changed fields over the entry, and an icon None removes the icon
    (components/lovelace/dashboard.py lines 311 to 320).
    """
    result = {**entry, **fields}
    if ICON in result and result[ICON] is None:
        del result[ICON]
    return result


def settings_of(entry: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Return the settings that an entry holds, in the dialog's order. None stays None."""
    if entry is None:
        return None
    return {key: entry[key] for key in SETTING_KEYS if key in entry}


def find_entry(
    entries: Sequence[Mapping[str, Any]], url_path: str
) -> Mapping[str, Any] | None:
    """Return the entry with this URL path in the UI's dashboard list, or None."""
    for entry in entries:
        if entry.get(URL_PATH) == url_path:
            return entry
    return None
