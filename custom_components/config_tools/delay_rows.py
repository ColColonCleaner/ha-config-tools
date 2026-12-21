"""The recorder's rows that the delay report needs, read in one pass.

The read runs in the recorder's executor, as each recorder read does. It takes the
events `automation_triggered` and `call_service` of the span, then the state rows of each
entity that a call names, and the state rows that carry the context of a run's trigger.
It selects by the indexes that core keeps: the event type with the time, the entity's
metadata ID with the time, and the context ID.

The tool module loads this module only inside a call, so the unit tests give the tool a
stand-in for it, and the integration tests prove the read on a real instance.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Iterator
import json
from typing import Any

from sqlalchemy import select

from homeassistant.components.recorder.db_schema import (
    EventData,
    Events,
    EventTypes,
    States,
    StatesMeta,
)
from homeassistant.components.recorder.models.context import bytes_to_uuid_hex_or_none
from homeassistant.core import HomeAssistant
from homeassistant.helpers.recorder import session_scope

from .delay_report import MANUAL, Call, Change, Run, Trigger

AUTOMATION_RUN = "automation_triggered"
CALL = "call_service"
# The most values that one `IN` list holds. SQLite refuses more than 32766 values in a
# statement, and a short list keeps each statement quick.
CHUNK = 500
# How far before the span a trigger's state change can lie: the run's own start comes
# after its trigger by a few milliseconds, and a chained run by seconds at most.
TRIGGER_LEAD = 60.0


def _chunks(values: list[Any]) -> Iterator[list[Any]]:
    for index in range(0, len(values), CHUNK):
        yield values[index : index + CHUNK]


def _entities(service_data: Any) -> tuple[str, ...]:
    """Return the entity IDs that a call's data names, as text or as a list."""
    if not isinstance(service_data, dict):
        return ()
    value = service_data.get("entity_id")
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list):
        return ()
    names = (item.strip() for item in value if isinstance(item, str))
    return tuple(dict.fromkeys(name for name in names if "." in name))


def _data(text: str | None) -> dict[str, Any]:
    if not text:
        return {}
    try:
        loaded = json.loads(text)
    except ValueError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def read_delay_rows(
    hass: HomeAssistant, start: float, end: float, fallback: float, manual: bool
) -> tuple[list[Run], list[Call], list[Change], list[Trigger]]:
    """Return the runs, the calls, the target changes and the trigger changes of a span.

    `start` and `end` are POSIX times, and the span holds `start` and not `end`. With
    `manual`, a context that holds a call with a user and no parent counts as a manual
    action. A state row of a target counts from `start` to `end + fallback`.
    """
    runs: list[Run] = []
    calls: list[Call] = []
    manual_calls: dict[bytes, list[tuple[float, str | None]]] = defaultdict(list)
    with session_scope(hass=hass, read_only=True) as session:
        type_ids: dict[int, str] = {
            type_id: name
            for type_id, name in session.execute(
                select(EventTypes.event_type_id, EventTypes.event_type).where(
                    EventTypes.event_type.in_([AUTOMATION_RUN, CALL])
                )
            ).all()
        }
        if not type_ids:
            return [], [], [], []
        query = (
            select(
                Events.time_fired_ts,
                Events.event_type_id,
                Events.context_id_bin,
                Events.context_parent_id_bin,
                Events.context_user_id_bin,
                EventData.shared_data,
            )
            .outerjoin(EventData, Events.data_id == EventData.data_id)
            .where(
                Events.event_type_id.in_(list(type_ids)),
                Events.time_fired_ts >= start,
                Events.time_fired_ts < end,
            )
            .order_by(Events.time_fired_ts)
        )
        for fired, type_id, context, parent, user, shared in session.execute(query):
            if context is None or fired is None:
                continue
            data = _data(shared)
            if type_ids[type_id] == AUTOMATION_RUN:
                runs.append(
                    Run(
                        context_id=context,
                        t=fired,
                        automation=str(data.get("entity_id") or data.get("name") or ""),
                        description=data.get("source"),
                        trigger_id=parent,
                    )
                )
                continue
            entities = _entities(data.get("service_data"))
            calls.append(Call(t=fired, context_id=context, entities=entities))
            user_id = bytes_to_uuid_hex_or_none(user)
            if manual and user_id is not None and parent is None:
                manual_calls[context].append((fired, user_id))
        run_contexts = {run.context_id for run in runs}
        for context, rows in manual_calls.items():
            if context not in run_contexts:
                runs.append(
                    Run(
                        context_id=context,
                        t=rows[0][0],
                        automation=MANUAL,
                        user_id=rows[0][1],
                    )
                )
        run_contexts = {run.context_id for run in runs}
        targets = sorted(
            {
                entity
                for call in calls
                if call.context_id in run_contexts
                for entity in call.entities
            }
        )
        changes = _read_changes(session, targets, start, end + fallback)
        triggers = _read_triggers(
            session,
            [run.trigger_id for run in runs if run.trigger_id is not None],
            start - TRIGGER_LEAD,
            end,
        )
    return runs, calls, changes, triggers


def _read_changes(
    session: Any, targets: list[str], start: float, end: float
) -> list[Change]:
    """Return each state row of the target entities from `start` to `end`."""
    changes: list[Change] = []
    for names in _chunks(targets):
        ids = {
            metadata_id: entity_id
            for metadata_id, entity_id in session.execute(
                select(StatesMeta.metadata_id, StatesMeta.entity_id).where(
                    StatesMeta.entity_id.in_(names)
                )
            ).all()
        }
        if not ids:
            continue
        query = select(
            States.metadata_id,
            States.last_updated_ts,
            States.last_changed_ts,
            States.context_id_bin,
        ).where(
            States.metadata_id.in_(list(ids)),
            States.last_updated_ts >= start,
            States.last_updated_ts < end,
        )
        for metadata_id, updated, changed_at, context in session.execute(query):
            if updated is None:
                continue
            # A row stores no last_changed when it equals last_updated: the state changed.
            changes.append(
                Change(
                    t=updated,
                    entity_id=ids[metadata_id],
                    context_id=context,
                    changed=changed_at is None or changed_at == updated,
                )
            )
    return changes


def _read_triggers(
    session: Any, contexts: Iterable[bytes], start: float, end: float
) -> list[Trigger]:
    """Return each state row that carries one of the contexts."""
    triggers: list[Trigger] = []
    for held in _chunks(sorted(set(contexts))):
        query = (
            select(States.last_updated_ts, States.context_id_bin, StatesMeta.entity_id)
            .join(StatesMeta, States.metadata_id == StatesMeta.metadata_id)
            .where(
                States.context_id_bin.in_(held),
                States.last_updated_ts >= start,
                States.last_updated_ts < end,
            )
        )
        for updated, context, entity_id in session.execute(query):
            if updated is not None and context is not None and entity_id:
                triggers.append(
                    Trigger(t=updated, entity_id=entity_id, context_id=context)
                )
    return triggers
