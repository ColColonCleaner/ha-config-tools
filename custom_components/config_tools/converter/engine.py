"""The dry run, the proof and the steps of a convert, with no import from Home Assistant.

This module decides what happens and in which order, and it checks the result of each
step. It reaches Home Assistant only through an `Api` object, so its tests
run with a stand-in. The module api holds the real one. A call of that object that
fails raises `ApiError`.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
import logging
from pathlib import Path
import re
from typing import Any, NoReturn, Protocol

from . import mapping, plan, starts, storage

_LOGGER = logging.getLogger(__name__)

# The old registry entry stays until the helper exists, so a helper whose flow stops
# leaves the entity as it was (T0305 finding H3). `move` then gives the old registry
# entry to the helper.
STEPS: tuple[str, ...] = (
    "precheck",
    "record",
    "make",
    "move",
    "settings",
    "check",
)
# How often a step reads the registry and the state while it waits for a change, with a
# tenth of a second between two reads.
WAIT_TRIES = 50
NO_STATE: tuple[str, ...] = ("unknown", "unavailable")
SETTINGS: tuple[str, ...] = (
    "name",
    "icon",
    "area_id",
    "labels",
    "aliases",
    "device_class",
    "hidden_by",
    "categories",
    "options",
)
# The option keys that a loaded entity writes into its own registry entry after each
# update of that entry. A sensor writes its suggested precision so (core 2026.12.0b3,
# components/sensor/entity.py, lines 813 to 833 and 863 to 868).
ENTITY_OPTION_KEYS: dict[str, tuple[str, ...]] = {
    "sensor": ("suggested_display_precision",)
}
UNIT = "unit_of_measurement"
ATTRIBUTES: tuple[str, ...] = (UNIT, "state_class", "device_class")
# How often the check reads the state of a sensor after a change of its display unit,
# with half a second between two reads.
UNIT_TRIES = 20


class Api(Protocol):
    """Home Assistant, as the engine sees it."""

    # The version of Home Assistant, and a text that changes at each of its starts.
    version: str
    boot: str
    # The configuration folder, and a dict that lives as long as Home Assistant runs.
    config_dir: Path
    memory: dict[Any, Any]

    async def load_entities(self) -> list[dict[str, Any]]:
        """Return `loader.entities` for the YAML files as they are now."""

    async def load_definitions(self) -> list[dict[str, Any]]:
        """Return `loader.definitions` for the YAML files as they are now."""

    def registry_entries(self) -> list[dict[str, Any]]:
        """Return each registry entry, in the form that the module plan takes."""

    def registry_entry(self, entity_id: str) -> dict[str, Any] | None:
        """Return one registry entry with its settings, or None."""

    def state(self, entity_id: str) -> dict[str, Any] | None:
        """Return `{"state": ..., "attributes": {...}}` of an entity, or None."""

    def automations(self) -> list[dict[str, Any]]:
        """Return each automation as `{"entity_id", "alias", "on", "config"}`."""

    def entry_texts(self) -> list[dict[str, Any]]:
        """Return each config entry as `{"title", "text", "entities"}`.

        `text` is the entry's data and options as JSON. It can hold a secret, so no
        output holds any part of it.
        """

    async def statistics_meta(self, entity_id: str) -> dict[str, Any] | None:
        """Return the entity ID's statistics metadata, or None."""

    def slug_id(self, domain: str, name: str) -> str:
        """Return the entity ID that a name gives."""

    async def flow_check(self, handler: str, steps: list[dict[str, Any]]) -> list[str]:
        """Return the faults that a flow's steps find. The call makes nothing."""

    async def flow_create(
        self, handler: str, steps: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Make a helper, and return `{"entry_id": ..., "entity_id": ...}`."""

    def entry_entity(self, entry_id: str) -> str | None:
        """Return the entity ID when a config entry has exactly one entity, or None."""

    def has_entry(self, entry_id: str) -> bool:
        """Return True while Home Assistant holds the config entry."""

    async def remove_entry(self, entry_id: str) -> None:
        """Delete a config entry."""

    def remove_entity(self, entity_id: str) -> None:
        """Remove a registry entry."""

    def rename_entity(self, entity_id: str, new_id: str) -> None:
        """Change an entity ID."""

    def move_entity(
        self, entity_id: str, platform: str, entry_id: str, unique_id: str
    ) -> None:
        """Link the registry entry of an entity that is not loaded to a config entry.

        The entry takes the platform and the unique ID of that config entry's entity.
        """

    async def reload_entry(self, entry_id: str) -> None:
        """Reload a config entry, which then sets up its entities."""

    def apply_settings(self, entity_id: str, settings: dict[str, Any]) -> None:
        """Write settings into a registry entry."""

    def read_settings(self, entity_id: str) -> dict[str, Any]:
        """Return the settings of a registry entry."""

    async def sleep(self, seconds: float) -> None:
        """Wait."""

    async def io(self, function: Callable[..., Any], *arguments: Any) -> Any:
        """Run a function that reads or writes a file, and return its result."""


class ApiError(Exception):
    """A call of Home Assistant failed."""


class EntryWithoutEntity(ApiError):
    """A flow made its entry, and the entry's one entity did not come in the wait."""

    def __init__(self, entry_id: str) -> None:
        super().__init__(f"the new entry {entry_id} has no entity, or more than one")
        self.entry_id = entry_id


class Stop(Exception):
    """A check failed, so the run stops. Nothing after it runs."""

    def __init__(
        self,
        check: str,
        *,
        entity_id: str | None = None,
        step: str | None = None,
        record: str | None = None,
    ) -> None:
        where = "".join(
            f"{label} {value}. "
            for label, value in (("Entity", entity_id), ("Step", step))
            if value
        )
        super().__init__(f"{where}{check}" + (f". Record: {record}" if record else ""))
        self.check, self.entity_id, self.step, self.record = (
            check,
            entity_id,
            step,
            record,
        )


def _reads_back(key: str, wanted: Any, now: Any) -> bool:
    """Return True when a setting of a registry entry reads back as it was written.

    The step writes the options for each domain in the old entry. The entry can hold
    further domains, which the helper's own integration wrote, and those stay. A key
    of `ENTITY_OPTION_KEYS` is the entity's own, so the compare leaves it out.
    """
    if key != "options":
        return bool(now == wanted)
    held = now if isinstance(now, dict) else {}
    return all(
        _without_entity_keys(domain, held.get(domain))
        == _without_entity_keys(domain, options)
        for domain, options in wanted.items()
    )


def _without_entity_keys(domain: str, options: Any) -> Any:
    """Return the options of a domain without the keys that the entity writes itself."""
    if not isinstance(options, dict):
        return options
    own = ENTITY_OPTION_KEYS.get(domain, ())
    return {key: value for key, value in options.items() if key not in own}


def _no_entity(state: Mapping[str, Any] | None) -> bool:
    """Return True for no state, or for the state that a start restores with no entity."""
    return state is None or state["attributes"].get("restored") is True


def _steps(proposal: Mapping[str, Any], source: str | None) -> list[dict[str, Any]]:
    """Return the steps of a proposal. A filter stage gets them on its source entity."""
    if "stage" in proposal:
        steps: list[dict[str, Any]] = mapping.filter_proposal(
            proposal["stage"], source
        )["steps"]
        return steps
    return list(proposal["steps"])


def _tested_version(api: Api) -> None:
    """Stop on a version of Home Assistant that the converter is not tested with.

    The dry run, the proof and the convert call private functions of core, which a
    release can change.
    """
    if api.version != mapping.TESTED_VERSION:
        raise Stop(
            f"the converter is tested with Home Assistant {mapping.TESTED_VERSION}, "
            f"and this is {api.version}"
        )


async def dry_run(
    api: Api,
    entity_ids: Sequence[str],
    accept: Mapping[str, Sequence[str]] | None = None,
    states: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Plan the batch, check each form with no entry made, and keep the proposal.

    A later stage in a filter cascade does not exist yet, so its check reads the chain's
    source. `accept` and `states` are inputs for `plan.plan_batch`.
    """
    _tested_version(api)
    found = await api.load_entities()
    items = plan.plan_batch(entity_ids, found, api.registry_entries(), accept, states)
    for item in items:
        entity_id = item["entity_id"]
        item["state"] = api.state(entity_id)
        item["registry"] = api.registry_entry(entity_id)
        item["statistics"] = await api.statistics_meta(entity_id)
        item["sources_without_entity"] = _sources_without_entity(api, item, entity_ids)
        if item["status"] != "ready":
            continue
        faults: list[str] = []
        for proposal in item["proposals"]:
            source = (
                item["proposals"][0]["stage"]["source"] if "stage" in proposal else None
            )
            faults += await api.flow_check(
                proposal["handler"], _steps(proposal, source)
            )
        if faults:
            item["status"] = "refused"
            item["reason"] = "the form refuses the values: " + "; ".join(faults)
            continue
        item["new_id"] = api.slug_id(
            entity_id.split(".")[0], item["proposals"][-1]["name"]
        )
        item["rename"] = item["new_id"] != entity_id
    plain_items = storage.plain(items)
    # Each dry run gets its own code. With one code for two dry runs on the same
    # entities in the same state, a convert after the second one would find the first
    # one's complete records, and it would make nothing.
    number = api.memory["dry runs"] = api.memory.get("dry runs", 0) + 1
    batch = mapping.batch_code(entity_ids, plain_items, f"{api.boot} {number}")
    document: dict[str, Any] = {
        "batch": batch,
        "version": api.version,
        "entity_ids": list(entity_ids),
        "items": plain_items,
        "automations_that_can_start": _starts(api, found, entity_ids),
    }
    await api.io(
        storage.write_json, storage.proposal_path(api.config_dir, batch), document
    )
    api.memory[("dry", frozenset(entity_ids))] = batch
    _LOGGER.debug(
        "Dry run %s: %s, %d automation trigger(s) that the bounce can start",
        batch,
        ", ".join(f"{item['entity_id']} {item['status']}" for item in plain_items),
        len(document["automations_that_can_start"]),
    )
    return document


def summary(document: Mapping[str, Any]) -> dict[str, Any]:
    """Return the part of a dry run for a caller: no definition and no state.

    A refused entity gets no helper, so its row names none, also when a form refused
    the entity's proposal.
    """
    rows: list[dict[str, Any]] = []
    for item in document["items"]:
        proposals = item["proposals"] if item["status"] == "ready" else []
        rows.append(
            {
                "entity_id": item["entity_id"],
                "status": item["status"],
                "reason": item["reason"],
                "kind": item["kind"],
                "defined_at": f"{item['file']}:{item['line']}"
                if item["file"]
                else None,
                "helpers": [f"{p['handler']}: {p['name']}" for p in proposals],
                "lost": sorted({loss for p in proposals for loss in p.get("lost", [])}),
                "notes": [note for p in proposals for note in p.get("notes", [])],
                "entity_id_from_name": item.get("new_id"),
                "needs_rename": item.get("rename"),
                "sources_without_entity": item.get("sources_without_entity", []),
            }
        )
    return {
        "batch": document["batch"],
        "home_assistant": document["version"],
        "entities": rows,
        "automations_that_can_start": document.get("automations_that_can_start", []),
    }


def _sources_without_entity(
    api: Api, item: Mapping[str, Any], entity_ids: Sequence[str]
) -> list[str]:
    """Return each entity that an item's helpers read and that has no entity.

    A form names a source in a template or as a value, and a filter cascade reads the
    source of its first stage. A source has no entity when it shows no state, or only a
    state that a start restored with no integration behind it. The batch's own
    entities do not count.
    """
    proposals = item.get("proposals") or []
    named = starts.source_entity_ids([proposal.get("steps") for proposal in proposals])
    if proposals and (source := (proposals[0].get("stage") or {}).get("source")):
        named.add(source)
    named -= set(entity_ids)
    return sorted(name for name in named if _no_entity(api.state(name)))


def _starts(
    api: Api, found: Sequence[dict[str, Any]], entity_ids: Sequence[str]
) -> list[dict[str, Any]]:
    """Return each automation trigger that the batch's bounce can start.

    The convert bounces each entity in the batch. The reload that removes their YAML
    definitions bounces each other YAML entity that has the same kind. A helper whose
    config entry names a bounced entity can follow it, one level deep.
    """
    batch = set(entity_ids)
    rows = plan.listing(found, api.registry_entries())
    kinds = {row["kind"] for row in rows if row["entity_id"] in batch}
    causes: dict[str, str] = {}
    for row in rows:
        entity_id = row["entity_id"]
        if entity_id in batch:
            causes[entity_id] = "convert"
        elif entity_id and row["kind"] in kinds:
            causes[entity_id] = f"reload: {row['kind']}"
    for helper in starts.helpers_reading(api.entry_texts(), list(causes)):
        for entity_id in helper["entities"]:
            causes.setdefault(
                entity_id,
                f"helper {helper['title']} reads {', '.join(helper['reads'])}",
            )
    bounced: dict[str, dict[str, Any]] = {}
    for entity_id, cause in causes.items():
        state = api.state(entity_id) or {}
        entry = api.registry_entry(entity_id) or {}
        bounced[entity_id] = {
            "value": state.get("state"),
            "attributes": state.get("attributes") or {},
            "registry_id": entry.get("id"),
            "cause": cause,
        }
    return starts.starts(api.automations(), bounced)


async def _document(
    api: Api, entity_ids: Sequence[str], batch: str | None
) -> dict[str, Any]:
    """Return a batch code's proposal, after the code passes its checks."""
    if not batch:
        raise Stop("this call needs the batch code of a dry run")
    if not re.fullmatch(r"[0-9a-f]{8}", batch):
        # The code goes into file paths, so it must have the form that a dry run gives.
        raise Stop(
            "the batch code of a dry run has 8 characters, each one of 0 to 9 and a "
            "to f"
        )
    document: dict[str, Any] | None = await api.io(
        storage.read_json, storage.proposal_path(api.config_dir, batch)
    )
    if document is None:
        raise Stop(f"no dry run has the batch code {batch}")
    if sorted(document["entity_ids"]) != sorted(entity_ids):
        raise Stop("the batch code belongs to a dry run of other entities")
    started = await api.io(storage.batch_started, api.config_dir, batch)
    if not started and api.memory.get(("dry", frozenset(entity_ids))) != batch:
        raise Stop(
            "the batch code is not from the newest dry run of these entities since the "
            "last start of Home Assistant. Start the dry run again"
        )
    _tested_version(api)
    refused = [
        item["entity_id"] for item in document["items"] if item["status"] != "ready"
    ]
    if refused:
        raise Stop(
            f"the dry run refused {', '.join(refused)}. Remove each one from the batch"
        )
    return document


class _Run:
    """The steps for one entity.

    Each step checks its result, and a step that the record shows as passed does not
    run again.
    """

    def __init__(
        self,
        api: Api,
        batch: str,
        item: dict[str, Any],
        timeout: int,
        found: Callable[[], Awaitable[list[dict[str, Any]]]],
    ) -> None:
        self.api, self.batch, self.item, self.timeout = api, batch, item, timeout
        # The YAML entities of now, which one parse serves for each entity of a batch.
        self.found = found
        self.entity_id: str = item["entity_id"]
        self.path = storage.record_path(api.config_dir, batch, self.entity_id)
        self._record: dict[str, Any] | None = None
        self.warnings: list[str] = []

    @property
    def record(self) -> dict[str, Any]:
        """Return the record of this entity, which exists from the step record on."""
        assert self._record is not None
        return self._record

    async def save(self) -> None:
        await self.api.io(storage.write_json, self.path, self._record)

    async def fail(self, step: str, check: str) -> NoReturn:
        _LOGGER.debug("Convert %s: step %s stops: %s", self.entity_id, step, check)
        if self._record is not None:
            self._record["failed"] = {"step": step, "check": check}
            try:
                await self.save()
            except Exception as error:  # noqa: BLE001
                check += f". The record could not take the fault: {error!r}"
        raise Stop(
            check,
            entity_id=self.entity_id,
            step=step,
            record=str(self.path) if self._record is not None else None,
        )

    async def go(self) -> dict[str, Any]:
        self._record = await self.api.io(storage.read_json, self.path)
        if self._record is None:
            await self.precheck()
            await self.write_record()
        elif all(self.record["steps"].get(step) == "ok" for step in STEPS):
            # The record of a complete conversion is true only while its helper holds
            # the entity ID.
            last = self.record["made"][str(len(self.record["proposals"]) - 1)]
            if self.api.entry_entity(last["entry_id"]) != self.entity_id:
                raise Stop(
                    "the record of this batch says that the entity is converted, and "
                    "its helper is not there. Make a new plan",
                    entity_id=self.entity_id,
                    record=str(self.path),
                )
        else:
            await self.resume_check()
        for step in STEPS[2:]:
            if self.record["steps"].get(step) == "ok":
                continue
            action: Callable[[], Awaitable[None]] = getattr(self, step)
            _LOGGER.debug("Convert %s: step %s starts", self.entity_id, step)
            try:
                await action()
            except Stop:
                raise
            except ApiError as error:
                await self.fail(step, f"Home Assistant refused the call: {error}")
            except Exception as error:  # noqa: BLE001
                # A file error or another fault leaves Home Assistant changed by the
                # steps before. The record must say where the run stopped.
                await self.fail(step, f"the step failed: {error!r}")
            self.record["steps"][step] = "ok"
            self.record.pop("failed", None)
            await self.save()
            _LOGGER.debug("Convert %s: step %s ok", self.entity_id, step)
        return {
            "entity_id": self.entity_id,
            "steps": dict(self.record["steps"]),
            "helpers": [
                made["entity_id"] for _, made in sorted(self.record["made"].items())
            ],
            "warnings": self.warnings,
            "record": str(self.path),
        }

    async def precheck(self) -> None:
        api, entry = self.api, self.api.registry_entry(self.entity_id)
        still = plan.find_yaml(self.entity_id, entry, await self.found())
        if still is not None:
            await self.fail(
                "precheck",
                f"the file {still['file']} still defines the entity at line "
                f"{still['line']}. Remove the definition, and reload the YAML domain",
            )
        if entry is not None and entry.get("config_entry_id"):
            await self.fail("precheck", "the entity belongs to a config entry already")
        before = self.item.get("registry")
        if (entry or {}).get("unique_id") != (before or {}).get("unique_id"):
            await self.fail(
                "precheck", "the entity's registry entry changed after the dry run"
            )
        if entry is not None and before is not None:
            # The record and the settings step take the settings as they are now, so
            # a change after the dry run, such as a new name, stays. The keys that
            # name the entry stay from the dry run, for the move step's check.
            live = storage.plain(entry)
            self.item["registry"] = {
                **before,
                **{key: live[key] for key in SETTINGS if key in live},
            }
        state = api.state(self.entity_id)
        if state is not None and not (
            state["state"] == "unavailable"
            and state["attributes"].get("restored") is True
        ):
            await self.fail(
                "precheck",
                "the entity still has a state from its YAML definition. Reload the "
                "YAML domain",
            )

    async def resume_check(self) -> None:
        """Check a run that a record continues, before a helper is made.

        When the YAML definition came back since the first run, a reload made the
        entity again, and `move` cannot take a loaded entity. A record that an earlier
        converter version wrote can follow the old registry entry's removal, so
        the YAML lookup goes by the unique ID that the record holds.
        """
        if self.record["steps"].get("make") == "ok":
            return
        still = plan.find_yaml(
            self.entity_id, self.record.get("registry"), await self.found()
        )
        if still is not None:
            await self.fail(
                "precheck",
                f"the file {still['file']} still defines the entity at line "
                f"{still['line']}. Remove the definition, and reload the YAML domain",
            )

    async def write_record(self) -> None:
        item = self.item
        self._record = storage.plain(
            {
                "entity_id": self.entity_id,
                "batch": self.batch,
                "yaml": {
                    key: item.get(key)
                    for key in (
                        "kind",
                        "file",
                        "line",
                        "unique_id",
                        "definition",
                        "block",
                    )
                },
                "registry": item.get("registry"),
                "state": item.get("state"),
                "statistics": item.get("statistics"),
                "proposals": item["proposals"],
                "steps": {"precheck": "ok"},
                "made": {},
            }
        )
        await self.save()
        if await self.api.io(storage.read_json, self.path) != self._record:
            await self.fail("record", "the record does not read back equal")
        self.record["steps"]["record"] = "ok"
        await self.save()

    async def make(self) -> None:
        api, proposals = self.api, self.record["proposals"]
        made_all: dict[str, Any] = self.record["made"]
        stages = await api.io(storage.read_stages, api.config_dir)
        for index, proposal in enumerate(proposals):
            last, stage = index == len(proposals) - 1, proposal.get("stage")
            made = made_all.get(str(index))
            if made is None and stage is not None and not last:
                # A stage that an earlier entity made.
                made = stages.get(stage["key"])
            if made is not None and api.entry_entity(made["entry_id"]) is not None:
                made_all[str(index)] = dict(
                    made, entity_id=api.entry_entity(made["entry_id"])
                )
                continue
            if made is not None and api.has_entry(made["entry_id"]):
                # A second entry would be a second helper with the same settings.
                await self.fail(
                    "make",
                    f"the helper {proposal['name']!r}'s entry {made['entry_id']} "
                    "still has no entity. Check the entry in the UI, and run the "
                    "convert again",
                )
            proof = stages.get(f"proof:{self.entity_id}")
            if last and stage is not None and proof is not None:
                # The UI can delete the proof helper before the convert.
                if api.has_entry(proof["entry_id"]):
                    await api.remove_entry(proof["entry_id"])
                await api.io(
                    storage.save_stage, api.config_dir, f"proof:{self.entity_id}", None
                )
            source = None
            if stage is not None:
                source = stage.get("source") or made_all[str(index - 1)]["entity_id"]
            try:
                made = await api.flow_create(
                    proposal["handler"], _steps(proposal, source)
                )
            except EntryWithoutEntity as error:
                # The record keeps the entry, so a second run waits for its entity and
                # makes no second entry.
                made_all[str(index)] = {"entry_id": error.entry_id, "entity_id": None}
                await self.save()
                raise
            if api.entry_entity(made["entry_id"]) is None:
                await self.fail(
                    "make",
                    f"the helper {proposal['name']!r}'s entry has no entity",
                )
            made_all[str(index)] = made
            await self.save()
            if stage is not None and not last:
                await api.io(storage.save_stage, api.config_dir, stage["key"], made)

    async def move(self) -> None:
        """Give the helper the entity ID, with the old registry entry where one exists.

        While the old registry entry holds the entity ID, the helper's entity gets
        another ID. The step then removes the helper's new registry entry, links the
        old entry to the helper's config entry under the helper's platform and unique
        ID, and reloads the helper. The entity keeps its registry entry, its settings,
        its entity ID and so its history. With no old registry entry, the helper's
        entity takes the entity ID by a rename.
        """
        api = self.api
        made = self.record["made"][str(len(self.record["proposals"]) - 1)]
        entry_id = made["entry_id"]
        old, current = api.registry_entry(self.entity_id), api.entry_entity(entry_id)
        if old is not None and old.get("config_entry_id") == entry_id:
            pass  # An earlier run moved the entry.
        elif old is None:
            if current is None:
                await self.fail("move", "the helper's entry has no entity")
            if current != self.entity_id:
                api.rename_entity(current, self.entity_id)
        else:
            before = self.record.get("registry") or {}
            if old.get("config_entry_id") or (old["platform"], old["unique_id"]) != (
                before.get("platform"),
                before.get("unique_id"),
            ):
                await self.fail(
                    "move",
                    "the entity's registry entry changed after the record",
                )
            if current is not None:
                new = api.registry_entry(current) or {}
                # The record keeps the helper's keys, so a run after a stop between
                # the removal and the move still knows them.
                made["moved_from"] = {
                    "entity_id": current,
                    "platform": new.get("platform"),
                    "unique_id": new.get("unique_id"),
                }
                await self.save()
                api.remove_entity(current)
                await self._wait(
                    lambda: (
                        api.registry_entry(current) is None
                        and api.state(current) is None
                    ),
                    f"{current} is still in use after the removal of its registry entry",
                )
            target = made.get("moved_from")
            if not target or not target["platform"] or not target["unique_id"]:
                await self.fail(
                    "move",
                    "the helper's entry has no entity, and the record holds no "
                    "unique ID of one",
                )
            api.move_entity(
                self.entity_id, target["platform"], entry_id, target["unique_id"]
            )
        if _no_entity(api.state(self.entity_id)):
            await api.reload_entry(entry_id)
        await self._wait(
            lambda: (
                api.entry_entity(entry_id) == self.entity_id
                and not _no_entity(api.state(self.entity_id))
            ),
            f"the helper does not show {self.entity_id} after its reload",
        )
        # The move keeps the registry entry, so each reference by its registry ID,
        # such as a device trigger, keeps working.
        before_id = (self.record.get("registry") or {}).get("id")
        if (
            before_id
            and (api.registry_entry(self.entity_id) or {}).get("id") != before_id
        ):
            await self.fail("move", "the move changed the entity's registry ID")
        made["entity_id"] = self.entity_id

    async def _wait(self, done: Callable[[], bool], message: str) -> None:
        """Wait until a change shows, and stop the run with the message if it does not."""
        for _ in range(WAIT_TRIES):
            if done():
                return
            await self.api.sleep(0.1)
        await self.fail("move", message)

    async def settings(self) -> None:
        old = self.record.get("registry") or {}
        wanted = {key: old[key] for key in SETTINGS if key in old}
        icon = self.record["proposals"][-1].get("registry", {}).get("icon")
        if icon and not wanted.get("icon"):
            wanted["icon"] = icon
        if not wanted:
            return
        self.api.apply_settings(self.entity_id, wanted)
        now = storage.plain(self.api.read_settings(self.entity_id))
        differ = [
            key
            for key in wanted
            if not _reads_back(key, storage.plain(wanted[key]), now.get(key))
        ]
        if differ:
            await self.fail(
                "settings",
                f"these settings do not read back equal: {', '.join(differ)}",
            )

    async def check(self) -> None:
        api, proposal = self.api, self.record["proposals"][-1]
        waited, state = 0, api.state(self.entity_id)
        old = self.record.get("state")
        while state is None or state["state"] in NO_STATE:
            if waited >= self.timeout:
                if proposal["handler"] == "filter":
                    self.warnings.append(
                        f"no state arrived in {self.timeout} s. A filter helper can "
                        "stay unknown until its source changes"
                    )
                    return
                if old is None or old["state"] in NO_STATE:
                    # The helper shows what the YAML entity showed: no state, such as
                    # for a source that is unavailable now.
                    self.warnings.append(
                        f"no state arrived in {self.timeout} s, and the YAML entity "
                        "had no state at the plan either. The unit and the classes "
                        "are not compared"
                    )
                    return
                await self.fail("check", f"no state arrived in {self.timeout} s")
            await api.sleep(1)
            waited += 1
            state = api.state(self.entity_id)
        if old is None:
            self.warnings.append(
                "the dry run saw no state, so the unit and the classes are not compared"
            )
            return
        form = proposal["steps"][1] if proposal["handler"] == "template" else {}
        old_unit = old["attributes"].get(UNIT)
        if (
            old_unit is not None
            and form.get(UNIT) is not None
            and form[UNIT] == mapping.FLOW_UNITS.get(old_unit)
        ):
            # The plan gave the form core's flow unit, such as gal/h for gal/hr, and
            # core takes no display unit gal/hr. So the form's unit is the one to keep.
            old_unit = form[UNIT]
        if old_unit is not None:
            state = await self.keep_unit(old_unit, state)
        differ = []
        for key in ATTRIBUTES:
            now = storage.plain(state["attributes"].get(key))
            if key == UNIT and old_unit is not None:
                # The helper must show the unit that the YAML entity showed. The form's
                # unit can differ from it, where Home Assistant converts the unit.
                if now != old_unit:
                    differ.append(
                        f"{key} is {now!r}, and the YAML entity had {old_unit!r}"
                    )
                continue
            want = form[key] if key in form else old["attributes"].get(key)
            if now == want:
                continue
            if want is None:
                # A sensor that takes this value from its source can show none when the
                # plan runs. The record then holds nothing to compare with.
                self.warnings.append(
                    f"the YAML entity showed no {key} at the plan, and the helper has "
                    f"{now!r}. The two are not compared"
                )
                continue
            differ.append(f"{key} is {now!r}, and the record gives {want!r}")
        if differ:
            await self.fail("check", "; ".join(differ))

    async def keep_unit(self, old_unit: str, state: dict[str, Any]) -> dict[str, Any]:
        """Give a sensor the display unit of its YAML entity, and return its state.

        Home Assistant shows a sensor with a device class in a unit that the instance's
        unit system holds, such as L/min for gal/min. The entity's display unit is an
        option in its registry entry, and it sets the unit that the state shows. When
        the unit does not follow the option, the options go back to what they were.
        """
        api = self.api
        shown = storage.plain(state["attributes"].get(UNIT))
        # A helper that shows no unit yet can get its unit a moment later, and an
        # option set now would stay after that. The check then stops on the unit,
        # and a later call compares again.
        if (
            shown is None
            or shown == old_unit
            or not self.entity_id.startswith("sensor.")
        ):
            return state
        options = api.read_settings(self.entity_id).get("options") or {}
        before: dict[str, Any] = dict(options.get("sensor") or {})
        api.apply_settings(
            self.entity_id, {"options": {"sensor": {**before, UNIT: old_unit}}}
        )
        for _ in range(UNIT_TRIES):
            now = api.state(self.entity_id)
            if now is not None and now["attributes"].get(UNIT) == old_unit:
                self.warnings.append(
                    f"Home Assistant showed the helper in {shown}, a unit that this "
                    f"instance's unit system holds. The entity now has the display unit "
                    f"{old_unit}, which the YAML entity showed"
                )
                return now
            await api.sleep(0.5)
        api.apply_settings(self.entity_id, {"options": {"sensor": before}})
        return api.state(self.entity_id) or state


async def _locked(
    api: Api, action: Callable[[], Awaitable[dict[str, Any]]]
) -> dict[str, Any]:
    if api.memory.get("running"):
        raise Stop("a converter run is in progress")
    api.memory["running"] = True
    try:
        return await action()
    finally:
        api.memory["running"] = False


async def convert(
    api: Api, entity_ids: Sequence[str], batch: str | None, timeout: int = 120
) -> dict[str, Any]:
    """Make the helpers of a batch.

    The run stops at the first check that fails, and it undoes nothing. A second call
    with the same batch code continues from the records.
    """

    loaded: list[list[dict[str, Any]]] = []

    async def found() -> list[dict[str, Any]]:
        # One YAML parse serves each entity in the batch. The definitions leave the YAML
        # files before the convert, so the parse at its start is current.
        if not loaded:
            loaded.append(await api.load_entities())
        return loaded[0]

    async def action() -> dict[str, Any]:
        document = await _document(api, entity_ids, batch)
        assert batch is not None
        results = [
            await _Run(api, batch, item, timeout, found).go()
            for item in document["items"]
        ]
        return {"batch": batch, "converted": results}

    return await _locked(api, action)


async def proof(
    api: Api, entity_ids: Sequence[str], batch: str | None
) -> dict[str, Any]:
    """Make the cascade of each filter sensor beside its YAML chain.

    The last stage gets the entity ID `<old ID>_proof`. A convert later deletes that
    stage, and keeps the other stages.
    """

    async def action() -> dict[str, Any]:
        document = await _document(api, entity_ids, batch)
        for item in document["items"]:
            if "stage" not in item["proposals"][-1]:
                raise Stop(
                    "a proof takes filter sensors only", entity_id=item["entity_id"]
                )
        rows: list[dict[str, Any]] = []
        for item in document["items"]:
            stages = await api.io(storage.read_stages, api.config_dir)
            previous: dict[str, Any] | None = None
            for index, proposal in enumerate(item["proposals"]):
                last = index == len(item["proposals"]) - 1
                stage = proposal["stage"]
                key = f"proof:{item['entity_id']}" if last else stage["key"]
                made = stages.get(key)
                if made is None or api.entry_entity(made["entry_id"]) is None:
                    shown = (
                        dict(proposal, stage=dict(stage, name=stage["name"] + " proof"))
                        if last
                        else proposal
                    )
                    source = stage.get("source")
                    if source is None and previous is not None:
                        source = previous["entity_id"]
                    made = await api.flow_create("filter", _steps(shown, source))
                    # The stage holds the helper before the rename, so a failed
                    # rename leaves no helper that no stage names.
                    await api.io(storage.save_stage, api.config_dir, key, made)
                else:
                    made = dict(made, entity_id=api.entry_entity(made["entry_id"]))
                target = item["entity_id"] + "_proof"
                if last and made["entity_id"] != target:
                    api.rename_entity(made["entity_id"], target)
                    made = dict(made, entity_id=target)
                    await api.io(storage.save_stage, api.config_dir, key, made)
                previous = made
            assert previous is not None
            rows.append(
                {"entity_id": item["entity_id"], "proof": previous["entity_id"]}
            )
        return {"batch": batch, "proof": rows}

    return await _locked(api, action)
