"""The files that the converter keeps, with no import from Home Assistant.

All files are JSON, in the folder `config_tools/converter` of the configuration folder:

    <batch>.json                         the proposal of a dry run
    records/<batch>/<entity ID>.json     the record of one entity, before each change
    stages.json                          the filter stages that exist, by their keys

The converter never writes a YAML file.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

# The folder of the converter's files, as the parts of its path in the configuration
# folder.
FOLDER: tuple[str, ...] = ("config_tools", "converter")


def folder(config_dir: Path) -> Path:
    """Return the folder of the converter's files."""
    return Path(config_dir).joinpath(*FOLDER)


def proposal_path(config_dir: Path, batch: str) -> Path:
    """Return the path of the proposal of a dry run."""
    return folder(config_dir) / f"{batch}.json"


def record_path(config_dir: Path, batch: str, entity_id: str) -> Path:
    """Return the path of the record of one entity of a batch."""
    return folder(config_dir) / "records" / batch / f"{entity_id}.json"


def stages_path(config_dir: Path) -> Path:
    """Return the path of the file that holds the filter stages."""
    return folder(config_dir) / "stages.json"


def plain(value: Any) -> Any:
    """Return the value as JSON gives it back.

    A value then compares equal to its stored copy. A value that JSON cannot hold,
    such as a set, becomes its text.
    """
    return json.loads(json.dumps(value, sort_keys=True, default=str))


def write_json(path: Path, value: Any) -> None:
    """Write the file whole, through a second file, so that a stop leaves no half file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_text(
        json.dumps(value, indent=1, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(part, path)


def read_json(path: Path) -> Any:
    """Return the content of the file, or None when the file does not exist."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def batch_started(config_dir: Path, batch: str) -> bool:
    """Return True when a convert wrote a record of this batch before."""
    records = folder(config_dir) / "records" / batch
    return records.is_dir() and any(records.glob("*.json"))


def read_stages(config_dir: Path) -> dict[str, Any]:
    """Return the filter stages that exist. A file of another shape counts as empty."""
    stages = read_json(stages_path(config_dir))
    return stages if isinstance(stages, dict) else {}


def save_stage(config_dir: Path, key: str, made: dict[str, Any] | None) -> None:
    """Keep one stage, or forget it when `made` is None."""
    stages = read_stages(config_dir)
    if made is None:
        stages.pop(key, None)
    else:
        stages[key] = made
    write_json(stages_path(config_dir), stages)
