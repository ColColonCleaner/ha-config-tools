"""Read the YAML configuration of Home Assistant, and find each YAML entity.

This module needs PyYAML and nothing of Home Assistant.

- It follows `!include`, `!include_dir_named`, `!include_dir_merge_named`,
  `!include_dir_list` and `!include_dir_merge_list`, as annotatedyaml 1.0.2 does,
  the YAML loader of Home Assistant 2026.11. A folder that does not exist holds no
  file. An empty file is an empty mapping, and no item of `!include_dir_list`.
- It differs from that loader in three points. It never opens `secrets.yaml`, and
  each other tag, such as `!secret x`, becomes the text `<!secret x>`, a marker with
  no value, which the module mapping refuses. It reads no file outside the
  configuration folder. It reads an included folder's subfolders in name order,
  where that loader takes the operating system's order.
- Each mapping keeps the file and the line where it starts, for the converter's
  record.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
import os
from pathlib import Path
from typing import Any

import yaml

SECRETS = "secrets.yaml"
INCLUDES: tuple[str, ...] = (
    "!include",
    "!include_dir_named",
    "!include_dir_merge_named",
    "!include_dir_list",
    "!include_dir_merge_list",
)
# The keys of a `template:` block that are no entity platform.
# The platforms that a template block can hold (template/const.py, PLATFORMS, in core
# 2026.12.0b3). Another key, such as use_blueprint, holds no entity list.
TEMPLATE_PLATFORMS: frozenset[str] = frozenset(
    {
        "alarm_control_panel",
        "binary_sensor",
        "button",
        "climate",
        "cover",
        "device_tracker",
        "event",
        "fan",
        "image",
        "light",
        "lock",
        "media_player",
        "number",
        "select",
        "sensor",
        "switch",
        "update",
        "vacuum",
        "water_heater",
        "weather",
    }
)
BLOCK_KEYS: tuple[str, ...] = (
    "unique_id",
    "trigger",
    "triggers",
    "condition",
    "conditions",
    "action",
    "actions",
    "variables",
    "trigger_variables",
)
# The platforms under the keys `sensor:` and `binary_sensor:` that the converter knows.
PLATFORMS: tuple[str, ...] = ("filter", "history_stats", "statistics", "template")
# The files that the UI's automation, script and scene editors write. A definition in
# one of them is the UI's, and no YAML-only definition.
UI_FILES: frozenset[str] = frozenset(
    {"automations.yaml", "scripts.yaml", "scenes.yaml"}
)
# The entity domains whose list items take a `platform:` key, as `sensor:` does.
ENTITY_DOMAINS: frozenset[str] = frozenset(
    {
        "air_quality",
        "alarm_control_panel",
        "binary_sensor",
        "button",
        "calendar",
        "camera",
        "climate",
        "cover",
        "date",
        "datetime",
        "device_tracker",
        "event",
        "fan",
        "geo_location",
        "humidifier",
        "image",
        "image_processing",
        "lawn_mower",
        "light",
        "lock",
        "media_player",
        "notify",
        "number",
        "remote",
        "select",
        "sensor",
        "siren",
        "stt",
        "switch",
        "text",
        "time",
        "todo",
        "tts",
        "update",
        "vacuum",
        "valve",
        "wake_word",
        "water_heater",
        "weather",
    }
)
# The YAML helpers and groups: a mapping from each ID to its options.
HELPER_KEYS: frozenset[str] = frozenset(
    {
        "counter",
        "group",
        "input_boolean",
        "input_button",
        "input_datetime",
        "input_number",
        "input_select",
        "input_text",
        "schedule",
        "timer",
        "utility_meter",
    }
)


class LoadError(Exception):
    """The configuration cannot be read as the converter needs it."""


class Located(dict[str, Any]):
    """A YAML mapping, with the file and the line where it starts."""

    file = ""
    line = 0


class _Loader(yaml.SafeLoader):
    """One loader reads one file. `root` is the configuration folder, `path` the file."""

    root: Path
    path: Path


def _mapping(loader: _Loader, node: Any) -> Iterator[Located]:
    data = Located()
    data.file = loader.path.relative_to(loader.root).as_posix()
    data.line = node.start_mark.line + 1
    yield data
    data.update(loader.construct_mapping(node, deep=True))


def _yaml_files(folder: Path) -> list[Path]:
    """Return the YAML files under a folder, in the order in which they load.

    The files of a folder come before the files of its subfolders, and each group is
    in the order of its names. A folder that does not exist holds no file. A file
    counts when its name ends with `.yaml` in lowercase. A file or a subfolder whose
    name starts with a dot does not count, and `secrets.yaml` does not.
    """
    found: list[Path] = []
    for here, folders, names in os.walk(folder, topdown=True):
        folders[:] = sorted(name for name in folders if not name.startswith("."))
        found += [
            Path(here) / name
            for name in sorted(names)
            if name.endswith(".yaml") and not name.startswith(".") and name != SECRETS
        ]
    return found


def _tag(loader: _Loader, suffix: str, node: Any) -> Any:
    """Return an include tag's target content, and a marker for another tag."""
    tag = "!" + suffix
    text = node.value if isinstance(node, yaml.ScalarNode) else ""
    if tag not in INCLUDES:
        return f"<{tag} {text}>".replace(" >", ">")
    if not text:
        # Without this stop, the target is the file's own folder, and a
        # folder tag then loads that file again with no end.
        file = loader.path.relative_to(loader.root).as_posix()
        line = node.start_mark.line + 1
        raise LoadError(f"{file} line {line}: the tag {tag} needs an argument")
    target = loader.path.parent / text
    if tag == "!include":
        content = load_file(loader.root, target)
        return {} if content is None else content
    files = _yaml_files(target)
    if tag == "!include_dir_named":
        named: dict[str, Any] = {}
        for path in files:
            content = load_file(loader.root, path)
            named[path.stem] = {} if content is None else content
        return named
    if tag == "!include_dir_list":
        loaded = [load_file(loader.root, path) for path in files]
        return [content for content in loaded if content is not None]
    if tag == "!include_dir_merge_named":
        merged: dict[str, Any] = {}
        for path in files:
            content = load_file(loader.root, path)
            if isinstance(content, dict):
                merged.update(content)
        return merged
    items: list[Any] = []
    for path in files:
        content = load_file(loader.root, path)
        if isinstance(content, list):
            items.extend(content)
    return items


_Loader.add_constructor("tag:yaml.org,2002:map", _mapping)
_Loader.add_multi_constructor("!", _tag)


def load_file(root: Path, path: Path) -> Any:
    """Return the content of one YAML file under the configuration folder `root`."""
    root, path = Path(root).resolve(), Path(path).resolve()
    if path.name == SECRETS:
        raise LoadError("the loader never opens secrets.yaml")
    if root != path and root not in path.parents:
        raise LoadError(f"{path} is outside the configuration folder")
    if not path.is_file():
        raise LoadError(f"the file {path} does not exist")
    with path.open(encoding="utf-8") as stream:
        loader = _Loader(stream)
        loader.root, loader.path = root, path
        try:
            return loader.get_single_data()
        except yaml.YAMLError as error:
            raise LoadError(f"{path.relative_to(root).as_posix()}: {error}") from error
        finally:
            loader.dispose()


def load_config(root: Path) -> dict[str, Any]:
    """Return the content of `configuration.yaml`, with each include in place."""
    config = load_file(root, Path(root) / "configuration.yaml")
    if not isinstance(config, dict):
        raise LoadError("configuration.yaml holds no mapping")
    return config


def _items(value: object) -> list[Any]:
    """Return a list as it is, one mapping as a list of one, and else no item."""
    if isinstance(value, list):
        return value
    return [value] if isinstance(value, dict) else []


def _parts(config: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Return the main configuration, then each package."""
    parts: list[Mapping[str, Any]] = [config]
    core = config.get("homeassistant")
    packages = core.get("packages") if isinstance(core, dict) else None
    if isinstance(packages, dict):
        parts += [package for package in packages.values() if isinstance(package, dict)]
    return parts


def _place(definition: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "file": getattr(definition, "file", ""),
        "line": getattr(definition, "line", 0),
    }


def entities(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return each YAML entity that the converter knows, in file order.

    Each one is a dict: `kind` (`template`, `filter`, `history_stats`, `statistics` or
    `legacy_template`), `platform` (the entity domain), `unique_id`, `definition`,
    `file`, `line`, and for a template entity `trigger_based` and `block`, the keys of
    its block that are no platform. Home Assistant puts the `unique_id` of a block
    before the one of its entity, with a hyphen between them.
    """
    found: list[dict[str, Any]] = []
    for part in _parts(config):
        for key, value in part.items():
            # `sensor kitchen:` is a second key of `sensor:`.
            domain = str(key).split()[0]
            if domain == "template":
                for block in _items(value):
                    if isinstance(block, dict):
                        found.extend(_template_entities(block))
            elif domain in ("sensor", "binary_sensor"):
                for definition in _items(value):
                    if (
                        isinstance(definition, dict)
                        and definition.get("platform") in PLATFORMS
                    ):
                        kind = definition["platform"]
                        found.append(
                            {
                                "kind": "legacy_template"
                                if kind == "template"
                                else kind,
                                "platform": domain,
                                "unique_id": _text(definition.get("unique_id")),
                                "definition": definition,
                                **_place(definition),
                            }
                        )
    return found


def _row(
    kind: str, name: Any, definition: Any, parent: Mapping[str, Any]
) -> dict[str, Any]:
    """Return one definition's row, placed at its mapping or else at its parent's."""
    place = _place(definition if isinstance(definition, Located) else parent)
    return {"kind": kind, "name": _text(name), **place}


def _from_ui_file(definition: Any) -> bool:
    return isinstance(definition, Located) and (Path(definition.file).name in UI_FILES)


def _platform_items(
    kind: str, block: Mapping[str, Any], keys: frozenset[str] | None
) -> list[dict[str, Any]]:
    """Return a row for each entity of each platform in one template or MQTT block."""
    rows: list[dict[str, Any]] = []
    for platform, group in block.items():
        if keys is not None and platform not in keys:
            continue
        rows += [
            _row(f"{kind}/{platform}", item.get("name"), item, block)
            for item in _items(group)
            if isinstance(item, dict)
        ]
    return rows


def definitions(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return each definition that the UI cannot edit, in file order.

    Each one is a dict: `kind`, `name`, `file` and `line`. The kinds follow the
    workspace's YAML check: `<domain>/<platform>` for a platform item,
    `template/<domain>` and `template-trigger/<domain>`, `mqtt/<domain>`,
    `automation`, `script`, `scene`, `zone`, each helper key, and `customize`. A
    definition in automations.yaml, scripts.yaml or scenes.yaml is the UI's, and
    does not count.
    """
    found: list[dict[str, Any]] = []
    for part in _parts(config):
        for key, value in part.items():
            domain = str(key).split()[0]
            if domain == "homeassistant":
                customize = value.get("customize") if isinstance(value, dict) else None
                if isinstance(customize, dict):
                    found += [
                        _row("customize", name, item, customize)
                        for name, item in customize.items()
                    ]
            elif domain == "template":
                for block in _items(value):
                    if isinstance(block, dict):
                        triggered = "trigger" in block or "triggers" in block
                        kind = "template-trigger" if triggered else "template"
                        found += _platform_items(kind, block, TEMPLATE_PLATFORMS)
            elif domain == "mqtt":
                for block in _items(value):
                    if isinstance(block, dict):
                        found += _platform_items("mqtt", block, None)
            elif domain in ("automation", "scene", "zone"):
                found += [
                    _row(domain, item.get("alias") or item.get("name"), item, part)
                    for item in _items(value)
                    if isinstance(item, dict) and not _from_ui_file(item)
                ]
            elif domain == "script" or domain in HELPER_KEYS:
                if isinstance(value, dict) and not _from_ui_file(value):
                    found += [
                        _row(domain, name, item, value) for name, item in value.items()
                    ]
            elif domain in ENTITY_DOMAINS:
                found += [
                    _row(f"{domain}/{item['platform']}", item.get("name"), item, part)
                    for item in _items(value)
                    if isinstance(item, dict) and item.get("platform")
                ]
    return found


def _text(value: Any) -> str | None:
    """Return a unique ID as core stores it: text, as cv.string makes each scalar."""
    return None if value is None else str(value)


def _template_entities(block: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return each entity in one block under the key `template:`."""
    found: list[dict[str, Any]] = []
    meta = {key: block[key] for key in BLOCK_KEYS if key in block}
    triggered = "trigger" in block or "triggers" in block
    for platform, group in block.items():
        if platform not in TEMPLATE_PLATFORMS:
            continue
        for definition in _items(group):
            if not isinstance(definition, dict):
                continue
            unique_id = _text(definition.get("unique_id"))
            if unique_id is not None and block.get("unique_id") is not None:
                unique_id = f"{block['unique_id']}-{unique_id}"
            found.append(
                {
                    "kind": "template",
                    "platform": platform,
                    "unique_id": unique_id,
                    "definition": definition,
                    "trigger_based": triggered,
                    "block": meta,
                    **_place(definition),
                }
            )
    return found
