"""The tool that finds parts of automations, scripts, scenes and blueprints.

The automations, scripts and scenes come from the UI editors' files, as the tools that
save and delete an item read them (module definitions). The blueprints come from core's
blueprint object for each domain, as Home Assistant's own tool blueprint__list_blueprints
reads them (components/blueprint/llm.py of 2026.12.2). The module config_parts holds the
search, with the dashboard search's rules.

A blueprint holds an `!input` tag as core's object Input. The search reads it as the
text `!input <name>`, and the YAML text of a part keeps the tag, as core's dump writes it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import probatio

from homeassistant.components.blueprint import DOMAIN as BLUEPRINT_DOMAIN, Blueprint
from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.llm import LLMContext, ToolResult
from homeassistant.util.yaml import Input, dump

from .blueprint_paths import BLUEPRINT_DOMAINS
from .config_parts import ITEM_KINDS, PART_KINDS, find, part_type
from .const import DOMAIN, TOOL_PREFIX
from .core_internals import INTERNAL_FAULTS, internal_refusal
from .dashboards import shown
from .definitions import (
    AUTOMATION,
    SCENE,
    SCRIPT,
    Kind,
    WriteRefused,
    async_items,
    entity_id_of,
)
from .items import as_json
from .parts import Filters, value_of
from .pointers import resolve
from .tools import READS, CheckedTool

FIND_LIMIT = 200
UI_KINDS: dict[str, Kind] = {"automation": AUTOMATION, "script": SCRIPT, "scene": SCENE}
# The key that holds an item's name, for each kind with a UI file.
NAME_KEYS = {"automation": "alias", "script": "alias", "scene": "name"}
TEXTS = {
    "kinds": (
        "The kinds of item to search: automation, script, scene and blueprint. With "
        "none, the tool searches each kind. Automations, scripts and scenes come from "
        "the UI editors' files, and blueprints from each domain's blueprint folder."
    ),
    "items": (
        "The items to search, each by its entity ID, such as automation.morning, or "
        "by its ID: an automation's or a scene's ID, a script's object ID, or a "
        "blueprint's domain, a slash and its path, such as "
        "automation/homeassistant/motion_light.yaml. With none, the tool searches "
        "each item."
    ),
    "parts": (
        f"The kinds of part to return: {', '.join(PART_KINDS)}. The item is the "
        "whole item, an option is one option in a choose action, a field is a "
        "script's field, an entity is a scene's entity, and an input is a "
        "blueprint's input or section."
    ),
    "entities": (
        "Entity IDs. A part matches when it holds one of them as a whole value, at any "
        "key and any depth, such as entity_id: light.porch, or as the key that names "
        "a scene's entity. An entity ID inside a template matches only the filter text."
    ),
    "domains": (
        "Domains, such as light. A part matches when it holds a whole value in the "
        "form domain.name for one of them, such as an entity ID or an action."
    ),
    "actions": (
        "Actions, such as hassio.host_reboot, or domains, such as hassio, for each "
        "action in the domain. A part matches when it calls one of them under the key "
        "action, or under the older key service."
    ),
    "key": (
        "A key, such as mode. A part matches when its own content holds this key at "
        "any depth. The item's own content holds its top keys, such as mode, alias "
        "and max."
    ),
    "value": (
        "With key: the key's value. JSON text, such as true or 5, is that JSON value, "
        "and other text, such as queued, is that text."
    ),
    "text": (
        "Text that a part holds anywhere, keys and templates included, with no regard "
        "to case. A blueprint's !input tag reads as the text !input and its name."
    ),
    "include_config": "True to return each matching part as YAML text.",
    "limit": f"The most matches to return, from 1 to 500. The default is {FIND_LIMIT}.",
}


@dataclass(frozen=True, slots=True)
class Item:
    """One automation, script, scene or blueprint, as the search reads it."""

    kind: str
    # The ID, the object ID, or a blueprint's domain, a slash and its path.
    id: str | None
    entity_id: str | None
    name: str | None
    # The item with only what JSON holds, which the search reads.
    config: Any
    # A blueprint's domain, its path, and its data with each Input object.
    domain: str | None = None
    path: str | None = None
    original: Any = None

    def named(self, name: str) -> bool:
        """Return whether a caller's name names this item."""
        return name in (self.id, self.entity_id)


def _refused(text: str) -> ToolResult:
    return ToolResult(data={"error": text}, error=True)


def _with_tags(value: Any) -> Any:
    """Return a value with each Input object as its tag's text."""
    if isinstance(value, Input):
        return f"!input {value.name}"
    if isinstance(value, Mapping):
        return {key: _with_tags(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_with_tags(item) for item in value]
    return value


def _name(value: Any) -> str | None:
    return value if isinstance(value, str) else None


async def _async_ui_items(
    hass: HomeAssistant, kind: str
) -> tuple[list[Item], list[dict[str, Any]]]:
    """Return the items in one kind's UI file, or the reason why the file is skipped."""
    held = UI_KINDS[kind]
    try:
        found = await async_items(hass, held)
    except WriteRefused as error:
        return [], [{"kind": kind, "error": str(error)}]
    return [
        Item(
            kind=kind,
            id=key,
            entity_id=None if key is None else entity_id_of(hass, held, key),
            name=_name(item.get(NAME_KEYS[kind])),
            config=as_json(item),
        )
        for key, item in found
    ], []


async def _async_blueprints(
    hass: HomeAssistant,
) -> tuple[list[Item], list[dict[str, Any]]]:
    """Return each blueprint that loads, and each one that does not, with its fault."""
    try:
        held = dict(hass.data.get(BLUEPRINT_DOMAIN, {}))
    except INTERNAL_FAULTS as error:
        raise internal_refusal("The blueprint integration's data", error) from error
    items: list[Item] = []
    skipped: list[dict[str, Any]] = []
    for domain in BLUEPRINT_DOMAINS:
        if domain not in held:
            continue
        try:
            found = await held[domain].async_get_blueprints()
            loaded = sorted(found.items())
        except INTERNAL_FAULTS as error:
            raise internal_refusal("The domain's blueprint object", error) from error
        for path, value in loaded:
            key = f"{domain}/{path}"
            if value is None:
                continue
            if not isinstance(value, Blueprint):
                skipped.append({"kind": "blueprint", "id": key, "error": str(value)})
                continue
            data = value.data
            metadata = data.get("blueprint") if isinstance(data, Mapping) else None
            items.append(
                Item(
                    kind="blueprint",
                    id=key,
                    entity_id=None,
                    name=_name((metadata or {}).get("name")),
                    config=as_json(_with_tags(data)),
                    domain=domain,
                    path=path,
                    original=data,
                )
            )
    return items, skipped


def _yaml(item: Item, pointer: str, value: Any) -> Any:
    """Return a part as YAML text. A blueprint's part keeps each !input tag."""
    if item.original is None:
        return shown(value)
    original = resolve(item.original, pointer)
    return str(dump(original)) if isinstance(original, (dict, list)) else value


class FindConfigPartsTool(CheckedTool):
    """Return each part in an automation, a script, a scene or a blueprint that matches."""

    name = f"{TOOL_PREFIX}find_config_parts"
    title = "Find configuration parts"
    description = (
        "Searches the automations, scripts and scenes in the UI editors' files, and "
        "the blueprints, for parts by what each part holds: the item itself, a "
        "trigger, a condition, an action, an option in a choose action, a script's "
        "field, a scene's entity, or a blueprint's input. Each filter that the call "
        "sets must hold, and a filter with a list matches any of its values. A part "
        "matches on its own content, without the parts inside it, so a choose action "
        "does not match for its actions. Each match has its item's kind, ID, entity "
        "ID and name, its JSON Pointer in the item, its part kind and its type: a "
        "trigger's trigger, a condition's condition, or an action's action or kind. "
        "The result holds count, the count of all matches, limited, which is true "
        "when the limit cut matches, and skipped, each file or blueprint that does "
        "not load. An item in another YAML file, such as a package, is not in a UI "
        "editor's file."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            **{
                probatio.Optional(key, description=TEXTS[key]): [str]
                for key in ("kinds", "items", "parts", "entities", "domains", "actions")
            },
            probatio.Optional("key", description=TEXTS["key"]): str,
            probatio.Optional("value", description=TEXTS["value"]): str,
            probatio.Optional("text", description=TEXTS["text"]): str,
            probatio.Optional(
                "include_config", description=TEXTS["include_config"]
            ): bool,
            probatio.Optional("limit", description=TEXTS["limit"]): probatio.All(
                int, probatio.Range(min=1, max=500)
            ),
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Read the items, and return each matching part or the reason for none."""
        kinds = list(arguments.get("kinds") or ITEM_KINDS)
        if not set(kinds) <= set(ITEM_KINDS):
            return _refused(f"A kind is one of {', '.join(ITEM_KINDS)}.")
        wanted = frozenset(arguments.get("parts", []))
        if not wanted <= set(PART_KINDS):
            return _refused(f"A part kind is one of {', '.join(PART_KINDS)}.")
        if "value" in arguments and "key" not in arguments:
            return _refused("A value needs the key that holds it.")
        filters = Filters(
            entities=frozenset(arguments.get("entities", [])),
            domains=frozenset(arguments.get("domains", [])),
            kinds=wanted,
            key=arguments.get("key"),
            has_value="value" in arguments,
            value=value_of(arguments["value"]) if "value" in arguments else None,
            text=arguments.get("text"),
        )
        items: list[Item] = []
        skipped: list[dict[str, Any]] = []
        try:
            for kind in ITEM_KINDS:
                if kind not in kinds:
                    continue
                found, missed = await (
                    _async_blueprints(hass)
                    if kind == "blueprint"
                    else _async_ui_items(hass, kind)
                )
                items += found
                skipped += missed
        except WriteRefused as error:
            return _refused(str(error))
        names: list[str] = arguments.get("items", [])
        unknown = [name for name in names if not any(i.named(name) for i in items)]
        if unknown:
            return _refused(
                f"No {' or '.join(kinds)} has the entity ID or the ID {unknown[0]!r}."
            )
        if names:
            items = [item for item in items if any(item.named(n) for n in names)]
        actions = frozenset(arguments.get("actions", []))
        include = arguments.get("include_config") is True
        limit: int = arguments.get("limit", FIND_LIMIT)
        matches: list[dict[str, Any]] = []
        count = 0
        for item in items:
            for part in find(item.kind, item.config, filters, actions):
                count += 1
                if len(matches) >= limit:
                    continue
                row: dict[str, Any] = {
                    "kind": item.kind,
                    "id": item.id,
                    "entity_id": item.entity_id,
                    "name": item.name,
                }
                if item.domain is not None:
                    row.update({"domain": item.domain, "path": item.path})
                row.update(
                    {
                        "pointer": part.pointer,
                        "part": part.kind,
                        "type": part_type(part),
                    }
                )
                if include:
                    row["yaml"] = _yaml(item, part.pointer, part.value)
                matches.append(row)
        data: dict[str, Any] = {
            "matches": matches,
            "count": count,
            "limited": count > limit,
            "skipped": skipped,
        }
        return ToolResult(data=data)


def config_part_tools() -> list[llm.Tool]:
    """Return one instance: the tool that finds parts in items."""
    return [FindConfigPartsTool()]
