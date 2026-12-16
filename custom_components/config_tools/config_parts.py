"""Find parts of automations, scripts, scenes and blueprints, with no import from Home Assistant.

The search rules are those that the module parts gives the dashboard search. This module
gives each item kind its layout. A part is the item itself, a trigger, a condition, an
action, an option in a `choose` action, a script's field, a scene's entity, or a
blueprint's input. Each key that holds triggers, conditions or actions, in the forms of
Home Assistant's automation and script schemas (helpers/config_validation.py of
2026.12.2), holds parts: a list of them, or one mapping in an older form. A key that
holds a text, such as the key `action` in one action, holds no part. A scene's entities
and a script's fields are mappings, and the key of each entry names its part, such as a
scene's entity ID. A blueprint's inputs are a mapping under the key `input` in its
`blueprint` key, and a section of inputs holds its own key `input`. Inside a field, an
entity and an input, no key holds a part, apart from a section's inputs.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

from .parts import Filters, Layout, Part, content, matches, pairs, walk

ITEM_KINDS = ("automation", "script", "scene", "blueprint")
PART_KINDS = (
    "item",
    "trigger",
    "condition",
    "action",
    "option",
    "field",
    "entity",
    "input",
)
# The kind that names the whole item as a part.
ITEM = "item"
# The keys that hold triggers, conditions, actions and a choose action's options.
_STEPS: dict[str, str] = {
    **dict.fromkeys(("triggers", "trigger", "wait_for_trigger"), "trigger"),
    **dict.fromkeys(("conditions", "condition", "if", "while", "until"), "condition"),
    **dict.fromkeys(
        ("actions", "action", "sequence", "then", "else", "default", "parallel"),
        "action",
    ),
    "choose": "option",
}
# The keys that name the action that an action calls, in the new and the old form.
ACTION_KEYS = ("action", "service")
# The keys that make an action of each other kind, in the order that names its type.
_ACTION_KINDS = (
    "choose",
    "if",
    "repeat",
    "parallel",
    "sequence",
    "condition",
    "delay",
    "wait_template",
    "wait_for_trigger",
    "event",
    "scene",
    "stop",
    "variables",
    "device_id",
    "set_conversation_response",
)
_NONE = Layout()
_INPUTS = Layout(keyed={"input": "input"})
LAYOUTS: dict[str, Layout] = {
    "automation": Layout(lists=_STEPS, ones=_STEPS),
    "script": Layout(
        lists=_STEPS, ones=_STEPS, keyed={"fields": "field"}, within={"field": _NONE}
    ),
    "scene": Layout(keyed={"entities": "entity"}, within={"entity": _NONE}),
    "blueprint": Layout(
        lists=_STEPS,
        ones=_STEPS,
        keyed={"fields": "field", "input": "input"},
        within={"field": _NONE, "input": _INPUTS},
    ),
}


def item_parts(kind: str, config: Any) -> Iterator[Part]:
    """Yield each part in one item of a kind, the item first, in document order."""
    yield from walk(config, LAYOUTS[kind], ITEM)


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def part_type(part: Part) -> str | None:
    """Return a part's type, or None for a part that has no type.

    A trigger's type is its trigger, or its platform in the older form. A condition's
    type is its condition, and a text is a template. An action's type is the action
    that it calls, or else the key that makes its kind, such as `choose` or `delay`.
    """
    value = part.value
    if part.kind == "condition" and isinstance(value, str):
        return "template"
    if not isinstance(value, Mapping):
        return None
    if part.kind == "trigger":
        return _text(value.get("trigger")) or _text(value.get("platform"))
    if part.kind == "condition":
        return _text(value.get("condition"))
    if part.kind == "action":
        for key in ACTION_KEYS:
            if (called := _text(value.get(key))) is not None:
                return called
        return next((key for key in _ACTION_KINDS if key in value), None)
    return None


def action_named(called: str, actions: frozenset[str]) -> bool:
    """Return whether an action is one of these, or in a domain that these name.

    A text with no dot, such as `hassio`, names each action in its domain.
    """
    return called in actions or called.partition(".")[0] in actions


def action_wanted(part: Part, layout: Layout, actions: frozenset[str]) -> bool:
    """Return whether a part's own content calls an action that the set names.

    An empty set wants each part.
    """
    if not actions:
        return True
    return any(
        key in ACTION_KEYS and isinstance(item, str) and action_named(item, actions)
        for key, item in pairs(content(part, layout))
    )


def find(
    kind: str, config: Any, filters: Filters, actions: frozenset[str] = frozenset()
) -> list[Part]:
    """Return each part in one item that matches the filters and the actions."""
    layout = LAYOUTS[kind]
    return [
        part
        for part in item_parts(kind, config)
        if matches(part, filters, layout) and action_wanted(part, layout, actions)
    ]
