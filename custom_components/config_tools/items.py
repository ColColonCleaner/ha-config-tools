"""What the tools do with an item of a UI file, with no import from Home Assistant.

An item is one automation, script or scene, as the UI editor's file holds it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import datetime
import hashlib
import json
from typing import Any, TypeGuard
import uuid

# The key that holds the ID of an item in a file that is a list of items.
ID_KEY = "id"
# The number of hexadecimal characters of a change code.
CHANGE_CODE_LENGTH = 16
# An automation's keys that come first in the file, in this order, after the ID. The
# UI's automation editor writes an automation in this order.
AUTOMATION_KEY_ORDER: tuple[str, ...] = (
    "alias",
    "description",
    "triggers",
    "trigger",
    "conditions",
    "condition",
    "actions",
    "action",
)
# The same for a scene, as the UI's scene editor writes it.
SCENE_KEY_ORDER: tuple[str, ...] = ("name", "entities")


def as_json(value: Any) -> Any:
    """Return the value with only what JSON holds.

    A value that JSON cannot hold, such as a date that YAML read, becomes its text. So
    does such a mapping key, which `default` does not reach (finding B6).
    """
    return json.loads(json.dumps(_text_keys(value), default=_text))


def _text_keys(value: Any) -> Any:
    """Return the value with each mapping key that JSON cannot hold as its text."""
    if isinstance(value, dict):
        return {
            key
            if key is None or isinstance(key, (str, int, float, bool))
            else str(key): (_text_keys(item))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_text_keys(item) for item in value]
    return value


def _text(value: Any) -> str:
    """Return the text of a value that JSON cannot hold.

    A duration takes the form of Home Assistant's timer, with whole hours, such as
    24:00:00 for one day (components/timer/entity.py lines 36 to 40 of 2026.11.3).
    """
    if isinstance(value, datetime.timedelta):
        hours, rest = divmod(int(value.total_seconds()), 3600)
        minutes, seconds = divmod(rest, 60)
        return f"{hours}:{minutes:02}:{seconds:02}"
    return str(value)


def change_code(value: Any) -> str:
    """Return the change code of an item: a short code of its content.

    Two items have the same code only when their content is the same, whatever the
    order of their keys. A tool that writes an item takes the code for the item that its
    caller read, and refuses the write when the item has another code by then.
    """
    text = json.dumps(
        as_json(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:CHANGE_CODE_LENGTH]


def _has_id(item: Any, key: str) -> TypeGuard[dict[str, Any]]:
    """Return whether a list entry is an item whose ID is the key.

    An item with no ID gives no text, so the key "None" names no such item. A find, a
    put and a remove use this one test, so a dry run and its write agree (finding B2).
    """
    return isinstance(item, dict) and ID_KEY in item and str(item[ID_KEY]) == key


def find_by_id(items: Sequence[Any], key: str) -> dict[str, Any] | None:
    """Return the list's first item whose ID is the key, or None."""
    for item in items:
        if _has_id(item, key):
            return item
    return None


def write_code(now: Any, new: Any) -> str:
    """Return one write's change code: for the item as it is now, and as it will be.

    A dry run returns this code, and the write takes it back. The write goes on only
    when the item is still as the dry run saw it, and when the new content is the
    dry run's content. None stands for an item that does not exist.
    """
    return change_code({"now": now, "new": new})


def new_key() -> str:
    """Return an ID for a new item, which no file holds yet."""
    return uuid.uuid4().hex


def ordered_item(
    key: str, config: Mapping[str, Any], key_order: Sequence[str]
) -> dict[str, Any]:
    """Return the item for a file: the ID, then the ordered keys, then each other key.

    The item always gets the given ID, also when the configuration names another one.
    """
    item: dict[str, Any] = {ID_KEY: key}
    for name in key_order:
        if name in config:
            item[name] = config[name]
    for name, value in config.items():
        if name != ID_KEY and name not in item:
            item[name] = value
    return item


def put_item(items: Sequence[Any], key: str, item: dict[str, Any]) -> list[Any]:
    """Return the list with the item replacing the first item that has that ID.

    With no item of that ID, the new item is the last one. Each other entry stays as it
    is, also an entry that is no item.
    """
    result = list(items)
    for index, existing in enumerate(result):
        if _has_id(existing, key):
            result[index] = item
            return result
    result.append(item)
    return result


def remove_item(items: Sequence[Any], key: str) -> list[Any]:
    """Return the list without the first item of that ID. Each other entry stays."""
    result = list(items)
    for index, existing in enumerate(result):
        if _has_id(existing, key):
            del result[index]
            break
    return result


def find_by_key(items: Mapping[str, Any], key: str) -> dict[str, Any] | None:
    """Return the item that a mapping file holds under the key, or None.

    The script file is such a mapping: the key is the script's object ID, and the item
    holds no ID of its own.
    """
    item = items.get(key)
    return item if isinstance(item, dict) else None


def put_keyed(
    items: Mapping[str, Any], key: str, item: dict[str, Any]
) -> dict[str, Any]:
    """Return the mapping with the item under the key.

    An item that exists keeps its place, and a new item is the last one. The item
    replaces the old one whole.
    """
    result = dict(items)
    result[key] = item
    return result


def remove_keyed(items: Mapping[str, Any], key: str) -> dict[str, Any]:
    """Return the mapping without the key. Each other entry stays."""
    return {name: value for name, value in items.items() if name != key}
