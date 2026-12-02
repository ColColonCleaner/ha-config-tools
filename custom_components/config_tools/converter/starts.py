"""Which automations a bounce of an entity can start, with no import from Home Assistant.

A conversion takes an entity through a bounce. The first change, `away`, goes from
the entity's value to `unavailable`, when its YAML definition leaves at a reload. The
helper then takes the entity, and the entity can show `unknown` first, which is the
change `pending`. The last change, `back`, goes to the value. A reload of a YAML
platform does the same to each YAML entity of that platform that stays, and a helper
that reads a bounced entity can follow it. The rules follow the source of Home
Assistant core 2026.12.0b3:

- A State trigger compares the old and the new value, or attribute value, with `from`,
  `to`, `not_from` and `not_to`. A trigger that sets none of these keys fires on each
  change (`components/homeassistant/triggers/state.py`, lines 142 to 209).
- A numeric_state trigger reads `unavailable` as no match, so `away` arms it, and
  `back` fires it when the value lies in its range (`triggers/numeric_state.py`,
  lines 223 to 233, and `helpers/condition/conditions.py`, lines 358 to 364).
- A purpose-specific trigger, such as `lock.locked`, ignores `unavailable` and
  `unknown` on both sides, so a bounce starts none (`helpers/trigger/entity_trigger.py`,
  lines 132 to 138 and 354 to 376).
- A template trigger that names the entity, a device trigger that names its registry
  ID, and another trigger that names the entity can fire. The rules cannot tell when,
  so such a row reads `check`, and a person checks it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
import json
import re
from typing import Any

UNAVAILABLE = "unavailable"
UNKNOWN = "unknown"
NO_VALUE = (None, UNAVAILABLE, UNKNOWN)
# The step of a row whose trigger the rules cannot judge. A person checks such a row.
CHECK = "check"
STATE_KEYS = ("from", "not_from", "to", "not_to")
ENTITY_ID = re.compile(r"^[a-z_][a-z0-9_]*\.[a-z0-9_]+$")
# A template names an entity as the first argument of a state function, or as
# `states.<domain>.<object>`.
TEMPLATE_REF = re.compile(
    r"(?:states|is_state|state_attr|is_state_attr|has_value)\(\s*['\"]"
    r"([a-z0-9_]+\.[a-z0-9_]+)['\"]"
    r"|states\.([a-z0-9_]+)\.([a-z0-9_]+)"
)


def as_list(value: Any) -> list[Any]:
    """Return a list as it is, None as an empty list, and else a list of one."""
    if value is None:
        return []
    return list(value) if isinstance(value, list) else [value]


def template_entity_ids(node: Any) -> set[str]:
    """Return each entity ID that a template text inside `node` names."""
    found: set[str] = set()
    if isinstance(node, Mapping):
        for value in node.values():
            found |= template_entity_ids(value)
    elif isinstance(node, (list, tuple)):
        for value in node:
            found |= template_entity_ids(value)
    elif isinstance(node, str):
        for call, domain, obj in TEMPLATE_REF.findall(node):
            found.add(call or f"{domain}.{obj}")
    return found


def source_entity_ids(node: Any) -> set[str]:
    """Return each entity ID that `node` names in a template or as a whole text value.

    A group's members and a history_stats source are such values.
    """
    found = template_entity_ids(node)
    if isinstance(node, Mapping):
        for value in node.values():
            found |= source_entity_ids(value)
    elif isinstance(node, (list, tuple)):
        for value in node:
            found |= source_entity_ids(value)
    elif isinstance(node, str) and ENTITY_ID.match(node):
        found.add(node)
    return found


def named_in(text: str, entity_ids: Iterable[str]) -> list[str]:
    """Return each entity ID that `text` names whole, so `sensor.a` is not in `sensor.ab`."""
    return sorted(
        entity_id
        for entity_id in entity_ids
        if re.search(r"(?<![a-z0-9_.])" + re.escape(entity_id) + r"(?![a-z0-9_])", text)
    )


def _matcher(
    trigger: Mapping[str, Any], key: str, inverse: str
) -> Callable[[Any], bool]:
    """Return the test for one side of a State trigger, as core builds it.

    Core compares the values as they are. A trigger on the state takes only text, and a
    trigger on an attribute takes any value (`state.py`, lines 73 to 106).
    """
    if trigger.get(key) is not None:
        values = as_list(trigger[key])
        return lambda value: value in values
    if trigger.get(inverse) is not None:
        values = as_list(trigger[inverse])
        return lambda value: value not in values
    return lambda value: True


def state_steps(trigger: Mapping[str, Any], value: Any) -> list[str]:
    """Return the bounce steps at which a State trigger fires, for an entity's value.

    The return can pass through `unknown`. An entity with no value yet shows it, such
    as a filter helper before its source changes, or an MQTT entity before its first
    message. So `pending` is the change from `unavailable` to `unknown`, and `back` is
    the change from `unavailable` or from `unknown` to the value. With `attribute`,
    `value` is that attribute's value, and neither state holds the attribute.
    """
    attribute = trigger.get("attribute")
    gone = None if attribute is not None else UNAVAILABLE
    pending = None if attribute is not None else UNKNOWN
    from_ok = _matcher(trigger, "from", "not_from")
    to_ok = _matcher(trigger, "to", "not_to")
    match_all = not any(key in trigger for key in STATE_KEYS)
    changes = (
        ("away", value, gone),
        ("pending", gone, pending),
        ("back", gone, value),
        ("back", pending, value),
    )
    steps: list[str] = []
    for step, old, new in changes:
        # A change to the same value writes no state, so no trigger sees it.
        if step in steps or old == new:
            continue
        if from_ok(old) and to_ok(new) and (match_all or old != new):
            steps.append(step)
    return steps


def _number(value: Any) -> float | None:
    """Return a number, or None for a value that is no number."""
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def numeric_steps(trigger: Mapping[str, Any], value: Any) -> list[str] | None:
    """Return the bounce steps at which a numeric_state trigger fires, or None.

    None means that the rules cannot tell: the trigger reads a template, an attribute,
    or a limit that another entity holds.
    """
    if trigger.get("value_template") or trigger.get("attribute"):
        return None
    limits = {key: trigger.get(key) for key in ("above", "below")}
    if any(limit is not None and _number(limit) is None for limit in limits.values()):
        return None
    number = None if value in NO_VALUE else _number(value)
    if number is None:
        return []
    above, below = _number(limits["above"]), _number(limits["below"])
    inside = (above is None or number > above) and (below is None or number < below)
    return ["back"] if inside else []


def triggers_of(config: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Return each trigger in an automation's config, under the new or the old key."""
    found = config.get("triggers", config.get("trigger"))
    return [trigger for trigger in as_list(found) if isinstance(trigger, Mapping)]


def helpers_reading(
    entries: Sequence[Mapping[str, Any]], entity_ids: Iterable[str]
) -> list[dict[str, Any]]:
    """Return each config entry whose stored text names a bounced entity.

    An entry is `{"title", "text", "entities"}`, where `text` is its data and options as
    JSON. A row is `{"title", "reads", "entities"}`. It holds no part of `text`.
    """
    wanted = list(entity_ids)
    rows = []
    for entry in entries:
        reads = named_in(entry["text"], wanted)
        if reads:
            rows.append(
                {
                    "title": entry["title"],
                    "reads": reads,
                    "entities": list(entry["entities"]),
                }
            )
    return rows


def starts(
    automations: Sequence[Mapping[str, Any]], bounced: Mapping[str, Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Return a row for each trigger that a bounce can start, in an automation that is on.

    An automation is `{"entity_id", "alias", "on", "config"}`. A bounced entity maps to
    `{"value", "attributes", "registry_id", "cause"}`. A row is `{"automation", "alias",
    "entity", "cause", "trigger", "fires_at"}`, where `fires_at` lists `away`, `pending`
    and `back`, or holds `check`.
    """
    by_registry_id = {
        info["registry_id"]: entity_id
        for entity_id, info in bounced.items()
        if info.get("registry_id")
    }
    rows: list[dict[str, Any]] = []
    for automation in automations:
        if not automation.get("on"):
            continue
        for trigger in triggers_of(automation.get("config") or {}):
            kind = str(trigger.get("trigger", trigger.get("platform")))
            for entity_id, fires_at in _fires(kind, trigger, bounced, by_registry_id):
                rows.append(
                    {
                        "automation": automation["entity_id"],
                        "alias": automation.get("alias"),
                        "entity": entity_id,
                        "cause": bounced[entity_id]["cause"],
                        "trigger": kind,
                        "fires_at": fires_at,
                    }
                )
    return rows


def _fires(
    kind: str,
    trigger: Mapping[str, Any],
    bounced: Mapping[str, Mapping[str, Any]],
    by_registry_id: Mapping[str, str],
) -> list[tuple[str, list[str]]]:
    """Return (entity, steps) for each bounced entity at which one trigger can fire."""
    if "." in kind:
        return []
    names = [name for name in as_list(trigger.get("entity_id")) if name in bounced]
    found: list[tuple[str, list[str]]] = []
    if kind in ("state", "numeric_state"):
        for name in names:
            info = bounced[name]
            attribute = trigger.get("attribute")
            value = (
                (info.get("attributes") or {}).get(attribute)
                if attribute
                else info.get("value")
            )
            steps = (
                state_steps(trigger, value)
                if kind == "state"
                else numeric_steps(trigger, value)
            )
            if steps is None:
                found.append((name, [CHECK]))
            elif steps:
                found.append((name, steps))
        return found
    if kind == "device":
        registry_id = trigger.get("entity_id")
        if isinstance(registry_id, str) and registry_id in by_registry_id:
            return [(by_registry_id[registry_id], [CHECK])]
        return []
    text = json.dumps(trigger, default=str, sort_keys=True)
    return [(name, [CHECK]) for name in named_in(text, bounced)]
