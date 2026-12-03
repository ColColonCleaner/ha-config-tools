"""The domains and the file paths of blueprints, with no import from Home Assistant.

Home Assistant keeps a domain's blueprints in the folder blueprints/<domain> in its
configuration folder. It names each blueprint by its file's path in that folder, with
"/" between folders, such as homeassistant/motion_light.yaml. Three integrations of
core have blueprints: automation, script and template (components/automation/helpers.py,
components/script/helpers.py and components/template/helpers.py of 2026.12.0b3).
"""

from __future__ import annotations

import re

BLUEPRINT_DOMAINS: tuple[str, ...] = ("automation", "script", "template")
# Each blueprint file has this suffix. Core's save adds it to a path that lacks it
# (components/blueprint/websocket_api.py lines 189 and 190).
SUFFIX = ".yaml"
# Core's safe path rule: no "~" and no run of two or more dots (util/__init__.py line
# 18, which helpers/config_validation.py applies to a blueprint's path).
UNSAFE = re.compile(r"~|\.\.")
# A path from the root, or from a drive letter.
ABSOLUTE = re.compile(r"^(/|[A-Za-z]:)")
# A control character: each character below 0x20, and 0x7f.
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class PathRefused(Exception):
    """A domain or a path that names no blueprint file. The message is for the caller."""


def check_domain(domain: str) -> str:
    """Return the domain, or refuse a domain that has no blueprints."""
    if domain not in BLUEPRINT_DOMAINS:
        raise PathRefused(
            f"The domain {domain!r} has no blueprints. The domains with blueprints "
            f"are {', '.join(BLUEPRINT_DOMAINS)}."
        )
    return domain


def blueprint_path(path: str) -> str:
    """Return a blueprint's path in its domain's folder, with the suffix .yaml.

    The path is in the form that Home Assistant lists: relative to the folder, with "/"
    between folders and no empty part or "." part. A path that can leave the folder is
    refused, as core refuses it. A control character, such as the null character, is
    refused, because no file name in the folder holds one.
    """
    if CONTROL.search(path):
        raise PathRefused(
            f"The blueprint path {path!r} holds a control character, which no "
            "blueprint path holds."
        )
    if "\\" in path:
        raise PathRefused(
            f"The blueprint path {path!r} holds a backslash. Write / between folders."
        )
    parts = path.split("/")
    if (
        not path
        or ABSOLUTE.match(path)
        or UNSAFE.search(path)
        or any(part in ("", ".") for part in parts)
    ):
        raise PathRefused(
            f"The blueprint path {path!r} names no file in the domain's blueprint "
            "folder. Give the path as Home Assistant lists it, such as "
            "homeassistant/motion_light.yaml."
        )
    return path if path.endswith(SUFFIX) else f"{path}{SUFFIX}"


def record_key(domain: str, path: str) -> str:
    """Return the ID of a blueprint in a record: its domain and its path."""
    return f"{domain}-{path}"
