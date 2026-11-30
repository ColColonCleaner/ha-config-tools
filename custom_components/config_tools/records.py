"""The record of a write: what an item was before, and what it is after.

A tool that writes keeps one record file for each write, before the write. The record is
what puts an item back by hand. This module imports nothing from Home Assistant, and its
functions that touch a file are for the executor.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import os
from pathlib import Path
import re
from typing import Any

from .items import as_json

# The folder of the records, below the configuration folder of Home Assistant.
RECORD_FOLDER = ("config_tools", "records")
# The longest part of a file name that comes from an item's ID.
KEY_LENGTH = 60


class RecordError(Exception):
    """The record of a write did not reach the disk whole, so the write must not go on."""


def record_name(time: datetime.datetime, kind: str, key: str) -> str:
    """Return the file name of a record: the UTC time, the kind of item and its ID.

    Each character of the ID that is no letter, digit, hyphen or underscore becomes an
    underscore, so the ID of an item is never a path.
    """
    stamp = time.astimezone(datetime.UTC).strftime("%Y%m%dT%H%M%S%fZ")
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", key)[:KEY_LENGTH]
    return f"{stamp}-{kind}-{safe}.json"


def record(
    *,
    time: datetime.datetime,
    tool: str,
    user_id: str | None,
    kind: str,
    key: str,
    before: Any,
    after: Any,
) -> dict[str, Any]:
    """Return the content of a record. None stands for an item that does not exist."""
    return {
        "time": time.astimezone(datetime.UTC).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "tool": tool,
        "user_id": user_id,
        "kind": kind,
        "id": key,
        "before": as_json(before),
        "after": as_json(after),
    }


def remove_record(path: str) -> None:
    """Remove the record of a change that did not happen. A missing file is no error."""
    with contextlib.suppress(FileNotFoundError):
        os.remove(path)


def write_record(folder: str, name: str, content: dict[str, Any]) -> str:
    """Write a record file, read it back, and return its path.

    The file gets its content in one step, from a temporary file beside it. A file that
    does not read back with the same content raises RecordError.
    """
    target = Path(folder)
    path = target / name
    temporary = target / f".{name}.tmp"
    text = json.dumps(content, indent=2, ensure_ascii=False) + "\n"
    try:
        target.mkdir(parents=True, exist_ok=True)
        with open(temporary, "w", encoding="utf-8", newline="\n") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    except OSError as error:
        # A full disk or a refused folder: the change must not go on.
        raise RecordError(
            f"The record {path} does not reach the disk: {error}"
        ) from error
    try:
        read_back = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise RecordError(f"The record {path} does not read back: {error}") from error
    if read_back != content:
        raise RecordError(f"The record {path} holds another content than was written.")
    return str(path)
