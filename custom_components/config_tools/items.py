"""What the tools do with an item of a UI file, with no import from Home Assistant.

An item is one automation, script or scene, as the file of the UI's editor holds it.
"""

from __future__ import annotations

from collections.abc import Sequence
import hashlib
import json
from typing import Any

# The key that holds the ID of an item in a file that is a list of items.
ID_KEY = "id"
# The number of hexadecimal characters of a change code.
CHANGE_CODE_LENGTH = 16


def as_json(value: Any) -> Any:
    """Return the value with only what JSON holds.

    A value that JSON cannot hold, such as a date that YAML read, becomes its text.
    """
    return json.loads(json.dumps(value, default=str))


def change_code(value: Any) -> str:
    """Return the change code of an item: a short code of its content.

    Two items have the same code only when their content is the same, whatever the
    order of their keys. A tool that writes an item takes the code of the item that its
    caller read, and refuses the write when the item has another code by then.
    """
    text = json.dumps(
        as_json(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:CHANGE_CODE_LENGTH]


def find_by_id(items: Sequence[Any], key: str) -> dict[str, Any] | None:
    """Return the first item of the list whose ID is the key, or None."""
    for item in items:
        if isinstance(item, dict) and str(item.get(ID_KEY)) == key:
            return item
    return None
