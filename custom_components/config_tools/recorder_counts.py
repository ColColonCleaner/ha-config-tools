"""A count of each entity's state rows in a span of time, from the recorder's database.

Core has no function that counts state rows in a span. Its database report,
recorder/database_usage, counts each entity's rows over the whole database with one
select that groups the states table by metadata_id, and reads the entity IDs from the
states_meta table (components/recorder/database_usage.py in 2026.12.2). This count does
the same in a span of time, on the column last_updated_ts, which core indexes. The
function runs in the recorder's executor, as each recorder read does.

The tool modules load this module only inside a call, so the unit tests give the tools a
stand-in for it, and the integration tests prove the count on a real instance.
"""

from __future__ import annotations

from sqlalchemy import func, select

from homeassistant.components.recorder.db_schema import States, StatesMeta
from homeassistant.core import HomeAssistant
from homeassistant.helpers.recorder import session_scope


def count_state_rows(
    hass: HomeAssistant, start: float, end: float, states: list[str]
) -> dict[str, int]:
    """Return each entity ID's count of state rows from `start` to `end`.

    `start` and `end` are POSIX times, and the span holds `start` and not `end`. With
    `states`, only the rows that hold one of these states count. A row whose entity ID
    the states_meta table does not hold is not in the result.
    """
    query = select(States.metadata_id, func.count()).where(
        States.last_updated_ts >= start, States.last_updated_ts < end
    )
    if states:
        query = query.where(States.state.in_(states))
    query = query.group_by(States.metadata_id)
    with session_scope(hass=hass, read_only=True) as session:
        counts: dict[int | None, int] = {
            metadata_id: count for metadata_id, count in session.execute(query).all()
        }
        names: dict[int, str | None] = {
            metadata_id: entity_id
            for metadata_id, entity_id in session.execute(
                select(StatesMeta.metadata_id, StatesMeta.entity_id)
            ).all()
        }
    result: dict[str, int] = {}
    for metadata_id, count in counts.items():
        entity_id = names.get(metadata_id) if metadata_id is not None else None
        if entity_id:
            result[entity_id] = result.get(entity_id, 0) + count
    return result
