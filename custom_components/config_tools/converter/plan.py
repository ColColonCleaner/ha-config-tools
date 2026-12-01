"""Plan a converter batch, with no import from Home Assistant.

The plan joins three inputs: the batch's entity IDs, the YAML entities that the
loader found, and the entity registry's entries. For each entity ID it gives one
item with the proposals that the module mapping makes, or with the reason why the
converter refuses it.

An item is a dict:

    entity_id   the entity ID in the batch
    status      `ready` or `refused`
    reason      why the item is refused, else None
    kind        the YAML entity's kind, with `file`, `line` and `definition`, its
                YAML definition
    unique_id   the YAML entity's unique ID, and `registered`, whether a registry
                entry exists
    proposals   for each helper to make, in order: the module mapping's proposal,
                or for a filter sensor its stages, each with the stage of
                `mapping.cascade` under `stage`
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import re
from typing import Any

from . import mapping

MAX_BATCH = 10
# An entity ID goes into a record's file path, so it holds no path character.
ENTITY_ID = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")
# The registry platform of each kind of YAML entity.
REGISTRY_PLATFORM: dict[str, str] = {
    "template": "template",
    "filter": "filter",
    "history_stats": "history_stats",
    "statistics": "statistics",
}


def registry_name(entry: Mapping[str, Any] | None) -> str | None:
    """Return the name that a person gave the entity, else the name of its integration."""
    if not entry:
        return None
    return entry.get("name") or entry.get("original_name") or None


def find_yaml(
    entity_id: str,
    entry: Mapping[str, Any] | None,
    found: Sequence[dict[str, Any]],
) -> dict[str, Any] | None:
    """Return the YAML entity of an entity ID, or None.

    The search goes by the registry entry's unique ID. For an entity with no
    registry entry, it goes by the definition's `default_entity_id`.
    """
    if entry is not None:
        # The registry keys an entity by its domain, its platform and its unique ID,
        # so one unique ID can name a sensor and a binary sensor of one block.
        domain = entity_id.split(".", 1)[0]
        for item in found:
            if (
                REGISTRY_PLATFORM.get(item["kind"]) == entry.get("platform")
                and item["platform"] == domain
                and item["unique_id"] is not None
                and item["unique_id"] == entry.get("unique_id")
            ):
                return item
        return None
    matches = [
        item
        for item in found
        if item["unique_id"] is None
        and item["definition"].get("default_entity_id") == entity_id
    ]
    return matches[0] if len(matches) == 1 else None


def listing(
    found: Sequence[Mapping[str, Any]], registry: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Return each YAML entity that the loader found, as a caller reads it.

    A row has the entity ID from the registry entry with the entity's unique ID, or
    the `default_entity_id` of a definition with no registry entry. The row holds
    nothing else from the definition.
    """
    by_unique = _by_unique(registry)
    rows: list[dict[str, Any]] = []
    for item in found:
        definition = item["definition"]
        # A template entity in the old form `platform: template` belongs to the
        # integration template too.
        platform = REGISTRY_PLATFORM.get(item["kind"], "template")
        entry = (
            by_unique.get((item["platform"], platform, item["unique_id"]))
            if item["unique_id"] is not None
            else None
        )
        rows.append(
            {
                "entity_id": entry["entity_id"]
                if entry
                else definition.get("default_entity_id"),
                "kind": item["kind"],
                "platform": item["platform"],
                "name": definition.get("name") or registry_name(entry),
                "unique_id": item["unique_id"],
                "defined_at": f"{item['file']}:{item['line']}",
                "has_trigger": bool(item.get("trigger_based")),
            }
        )
    return rows


def _by_unique(
    registry: Sequence[Mapping[str, Any]],
) -> dict[tuple[Any, Any, Any], Mapping[str, Any]]:
    """Return each registry entry by its domain, its platform and its unique ID."""
    return {
        (
            str(entry.get("entity_id", "")).split(".", 1)[0],
            entry.get("platform"),
            entry.get("unique_id"),
        ): entry
        for entry in registry
    }


def filter_sensors(
    found: Sequence[dict[str, Any]], registry: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Return each YAML filter sensor in the form that `mapping.cascade` takes.

    All of them go into one cascade, so that a shared stage has the same key and the
    same name in each batch.
    """
    by_unique = _by_unique(registry)
    sensors: list[dict[str, Any]] = []
    for item in found:
        if item["kind"] != "filter":
            continue
        entry = (
            by_unique.get(("sensor", "filter", item["unique_id"]))
            if item["unique_id"] is not None
            else None
        )
        definition = item["definition"]
        sensors.append(
            {
                "name": definition.get("name") or registry_name(entry),
                "entity_id": definition.get("entity_id"),
                "filters": definition.get("filters"),
                "old_id": entry["entity_id"]
                if entry
                else f"sensor.no_registry_entry_line_{item['line']}",
            }
        )
    return sensors


def stages_of(old_id: str, stages: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the stages of one filter sensor, from the one on its source to its last."""
    by_key = {stage["key"]: stage for stage in stages}
    chain = [by_key[f"last:{old_id}"]]
    while "parent" in chain[0]:
        chain.insert(0, by_key[chain[0]["parent"]])
    return chain


def _item(
    entity_id: str,
    found_item: Mapping[str, Any] | None,
    entry: Mapping[str, Any] | None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "entity_id": entity_id,
        "status": "refused",
        "reason": None,
        "proposals": [],
        "kind": None,
        "file": None,
        "line": None,
        "unique_id": None,
        "definition": None,
        "block": None,
        "registered": entry is not None,
    }
    if found_item:
        # The definition goes into the converter's record. A convert runs after
        # the definition left the YAML file, so the dry run must keep it. A template
        # block's own keys, such as its triggers, go with it.
        item.update(
            kind=found_item["kind"],
            file=found_item["file"],
            line=found_item["line"],
            unique_id=found_item["unique_id"],
            definition=found_item["definition"],
            block=found_item.get("block"),
        )
    return item


def plan_batch(
    entity_ids: Sequence[str],
    found: Sequence[dict[str, Any]],
    registry: Sequence[Mapping[str, Any]],
    accept: Mapping[str, Sequence[str]] | None = None,
    states: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Return one item for each entity ID in the batch.

    `accept` names, for an entity ID, each loss that the caller accepts for it, such as
    `icon template`. `states` gives, for an entity with a trigger, its helper's state
    template by the entity ID. A fault in the batch itself is a `Refusal`.
    """
    if not entity_ids or len(entity_ids) > MAX_BATCH:
        raise mapping.Refusal(
            f"a batch holds 1 to {MAX_BATCH} entities, and this one holds "
            f"{len(entity_ids)}"
        )
    if len(set(entity_ids)) != len(entity_ids):
        raise mapping.Refusal("the batch names an entity two times")
    for entity_id in entity_ids:
        if not isinstance(entity_id, str) or not ENTITY_ID.match(entity_id):
            raise mapping.Refusal(f"{entity_id!r} is no entity ID")
    by_id = {entry["entity_id"]: entry for entry in registry}
    cascade: list[dict[str, Any]] | None = None
    # Each filter sensor that the mapping refuses, with its own reason (finding A5).
    failed_filters: dict[str, str] = {}
    items: list[dict[str, Any]] = []
    for entity_id in entity_ids:
        entry = by_id.get(entity_id)
        found_item = find_yaml(entity_id, entry, found)
        item = _item(entity_id, found_item, entry)
        items.append(item)
        try:
            if entry is not None and entry.get("config_entry_id"):
                raise mapping.Refusal(
                    "the entity belongs to a config entry, so it is no YAML entity"
                )
            if found_item is None:
                raise mapping.Refusal(
                    "no YAML file defines an entity with the unique ID of this entity"
                )
            if entry is not None and entry.get("disabled_by"):
                # Core adds no entity for a disabled registry entry
                # (helpers/entity_platform.py), so the helper would never show it.
                raise mapping.Refusal(
                    "the entity is disabled, so its helper would never show it. Enable "
                    "it first"
                )
            kind, platform = found_item["kind"], found_item["platform"]
            definition = found_item["definition"]
            name = registry_name(entry)
            state = (states or {}).get(entity_id)
            triggered = bool(found_item.get("trigger_based"))
            if kind == "template" and triggered and state is None:
                raise mapping.Refusal(
                    "the entity is trigger-based. It needs a storing helper and an "
                    "automation first, and the converter does not make them. Then "
                    "give the state template of its helper in state_templates"
                )
            if state is not None and not (kind == "template" and triggered):
                raise mapping.Refusal(
                    "the entity has no trigger, so its helper takes the state of its "
                    "YAML definition. Take it out of state_templates"
                )
            if kind == "template" and "variables" in (found_item.get("block") or {}):
                # Core merges a block's variables into each entity that the block
                # holds (template/config.py), and the helper form has no field for them.
                raise mapping.Refusal(
                    "its template block holds variables, and the helper form has no "
                    "field for them"
                )
            if kind == "template":
                item["proposals"] = [
                    mapping.template_entity(
                        platform,
                        definition,
                        fallback_name=name,
                        accept=tuple((accept or {}).get(entity_id, ())),
                        state=state,
                    )
                ]
            elif kind == "history_stats":
                item["proposals"] = [
                    mapping.history_stats(definition, fallback_name=name)
                ]
            elif kind == "statistics":
                item["proposals"] = [mapping.statistics(definition, fallback_name=name)]
            elif kind == "filter":
                if entry is None:
                    raise mapping.Refusal(
                        "the filter sensor has no registry entry, so it has no entity "
                        "ID to keep"
                    )
                if cascade is None:
                    cascade = mapping.cascade(
                        filter_sensors(found, registry), failed=failed_filters
                    )
                if entity_id in failed_filters:
                    raise mapping.Refusal(failed_filters[entity_id])
                item["proposals"] = [
                    {"handler": "filter", "name": stage["name"], "stage": stage}
                    for stage in stages_of(entity_id, cascade)
                ]
            else:
                raise mapping.Refusal(
                    f"the converter has no mapping for the kind {kind}"
                )
            item["status"] = "ready"
        except mapping.Refusal as error:
            item["reason"] = str(error)
    return items
