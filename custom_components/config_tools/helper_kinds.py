"""The helpers of a storage collection: their kinds and their commands.

This module imports nothing from Home Assistant.

A storage helper is a helper that the UI makes with no config entry: Home Assistant
keeps the helpers of one kind together in one file of its storage. The kind is the
domain of the helper's integration, and it is also the domain of the helper's entity.
The UI makes, changes, deletes and lists the helpers of a kind with four commands of
the WebSocket API, and this module builds those commands.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

KINDS: tuple[str, ...] = (
    "counter",
    "input_boolean",
    "input_button",
    "input_datetime",
    "input_number",
    "input_select",
    "input_text",
    "schedule",
    "timer",
)
ACTIONS: tuple[str, ...] = ("list", "create", "update", "delete")
# The key of a helper's ID in an item of a list.
ID = "id"
# The keys of a command that are no field of a helper.
COMMAND_KEYS: tuple[str, ...] = ("id", "type")


class NoKind(Exception):
    """The text is no kind of a storage helper."""


def check_kind(kind: str) -> str:
    """Return the kind, or refuse a text that is none."""
    if kind not in KINDS:
        raise NoKind(
            f"{kind!r} is no kind of a storage helper. The kinds are {', '.join(KINDS)}."
        )
    return kind


def id_key(kind: str) -> str:
    """Return the key that names a helper in an update and in a delete command."""
    return f"{kind}_id"


def command_type(kind: str, action: str) -> str:
    """Return the type of the command for an action on a kind."""
    return f"{check_kind(kind)}/{action}"


def reserved_keys(kind: str) -> tuple[str, ...]:
    """Return the keys that the fields of a caller must not hold."""
    return (*COMMAND_KEYS, id_key(kind))


def command(
    kind: str,
    action: str,
    helper_id: str | None = None,
    fields: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the command for an action, with no message ID.

    An update and a delete name their helper, and a create and an update hold fields.
    """
    built: dict[str, Any] = {"type": command_type(kind, action)}
    if helper_id is not None:
        built[id_key(kind)] = helper_id
    built.update(fields or {})
    return built


def find_helper(
    items: Sequence[Mapping[str, Any]], helper_id: str
) -> Mapping[str, Any] | None:
    """Return the helper of the ID in a list of a kind, or None."""
    for item in items:
        if item.get(ID) == helper_id:
            return item
    return None


def merged(now: Mapping[str, Any], changes: Mapping[str, Any]) -> dict[str, Any]:
    """Return the whole fields of a helper after a change of some of them.

    The update command of Home Assistant takes the whole fields of a helper, and a
    field that it does not get goes back to its default, or leaves the helper when it
    has none. So a change of some fields goes out with each other field of now. A field
    with the value None is not sent.
    """
    return {
        key: value for key, value in {**now, **changes}.items() if value is not None
    }


def fields_of(values: Mapping[str, Any], kind: str) -> dict[str, Any]:
    """Return the fields of a helper: an item or a command with no key of a command."""
    return {
        key: value for key, value in values.items() if key not in reserved_keys(kind)
    }
