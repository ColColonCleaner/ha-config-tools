"""The exposure of entities to an assistant: what a tool reads, and how it changes it.

An assistant of Home Assistant sees and controls only the entities that are exposed to
it. `conversation` is Assist, and `cloud.alexa` and `cloud.google_assistant` are the
two assistants in Home Assistant Cloud. The UI's voice assistants page sets the same
value, with the same Home Assistant function.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import datetime

from homeassistant.components.homeassistant.const import DATA_EXPOSED_ENTITIES
from homeassistant.components.homeassistant.exposed_entities import (
    KNOWN_ASSISTANTS,
    async_expose_entity,
)
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
from .core_internals import INTERNAL_FAULTS, internal_refusal
from .definitions import WriteRefused
from .items import write_code
from .records import RECORD_FOLDER, record, record_name, write_record

# The kind of item in a record file and in its name.
RECORD_KIND = "exposure"
# The most entities of one call.
MAX_ENTITIES = 100


@dataclass(frozen=True, slots=True)
class ExposureChange:
    """What one call would change for one assistant."""

    assistant: str
    expose: bool
    # For each entity ID in the call, in its order: whether it is exposed now.
    now: dict[str, bool]
    # The change code of this change.
    code: str


@dataclass(frozen=True, slots=True)
class ExposureApplied:
    """An exposure change that is made."""

    assistant: str
    expose: bool
    # For each entity ID: whether Home Assistant holds it as exposed after the change.
    after: dict[str, bool]
    record_path: str


def _lock(hass: HomeAssistant) -> asyncio.Lock:
    """Return the one lock of this integration for the exposure."""
    lock: asyncio.Lock = hass.data.setdefault(DOMAIN, {}).setdefault(
        f"{RECORD_KIND}_lock", asyncio.Lock()
    )
    return lock


def _exposed(
    hass: HomeAssistant, assistant: str, entity_ids: list[str]
) -> dict[str, bool]:
    """Return whether each entity is exposed now. The read stores nothing.

    Core has no public reader that stores nothing, so this reads core's store object
    (components/homeassistant/exposed_entities.py, finding C2).
    """
    try:
        held = hass.data[DATA_EXPOSED_ENTITIES]
        return {
            entity_id: bool(held.async_get_should_expose(assistant, entity_id))
            for entity_id in entity_ids
        }
    except INTERNAL_FAULTS as error:
        raise internal_refusal("The store of exposed entities", error) from error


def plan(
    hass: HomeAssistant, assistant: str, entity_ids: list[str], expose: bool
) -> ExposureChange:
    """Return what the call would change, and change nothing."""
    if not isinstance(expose, bool):
        # Home Assistant stores the value as it gets it and returns it as stored, so
        # the text "false" would read as true.
        raise WriteRefused(
            f"The value of expose is true or false, and this call has {expose!r}."
        )
    if assistant not in KNOWN_ASSISTANTS:
        raise WriteRefused(
            f"Home Assistant has no assistant {assistant!r}. The assistants are "
            f"{', '.join(KNOWN_ASSISTANTS)}."
        )
    if not entity_ids or len(entity_ids) > MAX_ENTITIES:
        raise WriteRefused(
            f"One call takes 1 to {MAX_ENTITIES} entities, and this one has "
            f"{len(entity_ids)}."
        )
    if len(set(entity_ids)) != len(entity_ids):
        raise WriteRefused("The call names an entity two times.")
    upper = [entity_id for entity_id in entity_ids if entity_id != entity_id.lower()]
    if upper:
        # The state machine finds an ID in any letter case, and the exposure would be
        # stored under the text as given.
        raise WriteRefused(
            f"An entity ID is lower case, and this call has {', '.join(upper)}."
        )
    registry = er.async_get(hass)
    unknown = [
        entity_id
        for entity_id in entity_ids
        if registry.async_get(entity_id) is None and hass.states.get(entity_id) is None
    ]
    if unknown:
        # Home Assistant keeps the exposure of each text that it gets as an entity ID,
        # so the tool takes only an entity that exists.
        raise WriteRefused(f"Home Assistant holds no entity {', '.join(unknown)}.")
    now = _exposed(hass, assistant, entity_ids)
    code = write_code({"assistant": assistant, "now": now}, expose)
    return ExposureChange(assistant=assistant, expose=expose, now=now, code=code)


async def async_apply(
    hass: HomeAssistant,
    assistant: str,
    entity_ids: list[str],
    expose: bool,
    code: str,
    *,
    tool: str,
    context: Context | None,
) -> ExposureApplied:
    """Make the change, when the code is the change code of this change."""
    async with _lock(hass):
        change = plan(hass, assistant, entity_ids, expose)
        if code != change.code:
            raise WriteRefused(
                "The change code is not the code of this change. Either the exposure "
                "of an entity changed after the dry run, or this call names other "
                "values than the dry run. Make a new dry run, and use its change code."
            )
        time = datetime.datetime.now(datetime.UTC)
        content = record(
            time=time,
            tool=tool,
            user_id=context.user_id if context else None,
            kind=RECORD_KIND,
            key=assistant,
            before=change.now,
            after=dict.fromkeys(entity_ids, expose),
        )
        record_path: str = await hass.async_add_executor_job(
            write_record,
            hass.config.path(*RECORD_FOLDER),
            record_name(time, RECORD_KIND, assistant),
            content,
        )
        for entity_id in entity_ids:
            async_expose_entity(hass, assistant, entity_id, expose)
        after = _exposed(hass, assistant, entity_ids)
    return ExposureApplied(
        assistant=assistant, expose=expose, after=after, record_path=record_path
    )
