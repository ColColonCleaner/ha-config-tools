"""How a caller names a config entry, what a tool shows of one, and its new title.

This module imports nothing from Home Assistant.

A config entry is one helper, or one setup of an integration. A caller names it by its
full entry ID, or by the short form that `config__get_config_entries` of Home Assistant
returns: the domain of its integration, a colon, and the last characters of its entry
ID, such as `template:X001`.

An entry's data can hold its integration's login. So no function here returns a data
value: a tool shows an entry's identity, and a record keeps the options and only the
data's key names.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

# The least number of characters after the colon of a short form.
SHORT_ID_LENGTH = 4
# The name that a tool shows for a device with no name.
NO_NAME = "a device with no name"
# The keys of an entry that a tool shows as they are.
IDENTITY: tuple[str, ...] = (
    "entry_id",
    "domain",
    "title",
    "source",
    "disabled_by",
    "integration_type",
)
# The values that the update tool changes, as core's command config_entries/update
# takes them (components/config/config_entries.py lines 537 to 546 of 2026.12.2).
UPDATE_FIELDS: tuple[str, ...] = (
    "title",
    "pref_disable_polling",
    "pref_disable_new_entities",
)
# The keys of an entity of an entry that a record keeps.
ENTITY_KEYS: tuple[str, ...] = (
    "entity_id",
    "unique_id",
    "name",
    "original_name",
    "platform",
)


class EntryNotFound(Exception):
    """No config entry, or more than one, has the ID that the caller gave."""


class TitleRefused(Exception):
    """A title that the tool does not set for an entry. The message is for the caller."""


def find_entry(entries: Sequence[Mapping[str, Any]], given: str) -> Mapping[str, Any]:
    """Return the one entry that the text names.

    Each entry is a mapping with `entry_id` and `domain`. A full entry ID comes first,
    so an entry whose ID has the shape of a short form is still found by its ID.
    """
    for entry in entries:
        if entry["entry_id"] == given:
            return entry
    domain, colon, end = given.partition(":")
    if not colon or not domain or len(end) < SHORT_ID_LENGTH:
        raise EntryNotFound(
            f"No config entry has the ID {given!r}. Give the full entry ID, or the "
            f"integration's domain, a colon and at least {SHORT_ID_LENGTH} characters "
            "from the entry ID's end."
        )
    # Core's short-form resolver looks the domain up in lower case.
    domain = domain.lower()
    matches = [
        entry
        for entry in entries
        if entry["domain"] == domain and entry["entry_id"].endswith(end)
    ]
    if not matches:
        raise EntryNotFound(
            f"No config entry of {domain} has an ID that ends with {end!r}."
        )
    if len(matches) > 1:
        raise EntryNotFound(
            f"{len(matches)} config entries of {domain} have an ID that ends with "
            f"{end!r}. Give more of its last characters."
        )
    return matches[0]


def described(
    entry: Mapping[str, Any],
    entities: Sequence[Mapping[str, Any]],
    devices: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Return what a tool shows of an entry: its identity, its entities, its devices.

    The view says whether the entry holds setup data, and it holds no data value and
    no option value.
    """
    view: dict[str, Any] = {key: entry.get(key) for key in IDENTITY}
    view["holds_setup_data"] = bool(entry.get("data"))
    view["entities"] = sorted(entity["entity_id"] for entity in entities)
    view["devices"] = sorted(device.get("name") or NO_NAME for device in devices)
    return view


def recorded(
    entry: Mapping[str, Any],
    entities: Sequence[Mapping[str, Any]],
    devices: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Return what a record keeps of an entry before its removal.

    The options are the whole configuration of a helper, so they make the helper
    again. The data keeps only its names.
    """
    kept = described(entry, [], devices)
    kept["options"] = dict(entry.get("options") or {})
    kept["data_keys"] = sorted(entry.get("data") or {})
    kept["entities"] = [
        {key: entity.get(key) for key in ENTITY_KEYS} for entity in entities
    ]
    return kept


def check_title(now: str, new: str) -> str:
    """Return an entry's new title, or refuse an empty title and the title now.

    Core's command for an entry's update takes each text as its title
    (components/config/config_entries.py lines 537 to 546 of 2026.12.0), and the UI's
    rename dialog sends the text as it is. This check refuses a title with no
    character other than a space, as the dashboard tools do, and the title that the
    entry holds, for which core changes nothing (config_entries.py line 2857).
    """
    if not new.strip():
        raise TitleRefused(
            "A config entry's title needs a character other than a space."
        )
    if new == now:
        raise TitleRefused(
            f"The entry has the title {new!r} already, so the call changes nothing."
        )
    return new


def check_changes(now: Mapping[str, Any], given: Mapping[str, Any]) -> dict[str, Any]:
    """Return the values that a call changes, in the order of UPDATE_FIELDS.

    A call gives at least one field. A title passes check_title. A system option must
    differ from its value now, because core changes nothing for the value that an entry
    holds (config_entries.py, `_async_update_entry` in 2026.12.2).
    """
    changes = {field: given[field] for field in UPDATE_FIELDS if field in given}
    if not changes:
        raise TitleRefused(
            "The call gives no change: give at least one of "
            f"{', '.join(UPDATE_FIELDS)}."
        )
    for field, value in changes.items():
        if field == "title":
            check_title(now[field], value)
        elif value == now[field]:
            raise TitleRefused(
                f"The entry has {field} {value} already, so the call changes nothing "
                "for it. Leave it out, or give the other value."
            )
    return changes
