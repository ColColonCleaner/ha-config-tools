"""The delay report: the time from a trigger until each target of its actions changes.

This module holds the arithmetic and no Home Assistant code. The recorder's rows come
in as plain values, from `delay_rows.py`, and a figure goes out for each source,
automation and target.

A run is one automation run or one manual action. Both have a context. An automation
run's context has the context of its trigger as its parent: the context of the state
change that started the run. An action call in the run, and each state change that the
call causes, carry the run's context. So the join of a run with its calls and its target
changes goes by the context ID. A target that no state change joins by context takes the
first change of its state after the call, within a time limit.

A delay has two parts. Home Assistant's part runs from the trigger to the call that names
the target. The device's part runs from that call to the target's change. The recorder
holds neither the time from a person's motion to a device's report, nor a panel that a
person used.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import math
import re
from typing import Final

MANUAL: Final = "manual"
# The words of a trigger's description that precede its entity, such as "state of".
_DESCRIPTION_ENTITY = re.compile(r"[a-z_]+\.[a-z0-9_]+")


@dataclass(frozen=True, slots=True)
class Run:
    """One automation run, or one manual action, with its context.

    `trigger_id` is the context ID of the state change that started an automation run.
    A manual action has no automation, and `t` is the time of its first call.
    """

    context_id: bytes
    t: float
    automation: str
    description: str | None = None
    trigger_id: bytes | None = None
    user_id: str | None = None


@dataclass(frozen=True, slots=True)
class Call:
    """One action call that the recorder holds, with the entity IDs that it names."""

    t: float
    context_id: bytes
    entities: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Change:
    """One state row of a target: its time, its context and whether its state changed."""

    t: float
    entity_id: str
    context_id: bytes | None
    changed: bool


@dataclass(frozen=True, slots=True)
class Trigger:
    """One state row with a context that a run names as its parent."""

    t: float
    entity_id: str
    context_id: bytes


@dataclass(frozen=True, slots=True)
class Sample:
    """The delay of one run to one target, in seconds."""

    source: str
    automation: str
    target: str
    t: float
    ha: float
    device: float
    total: float


@dataclass(slots=True)
class Figures:
    """The figures of one source, automation and target, in milliseconds."""

    source: str
    automation: str
    target: str
    runs: int
    p50: int
    p90: int
    longest: int
    ha_p90: int
    device_p90: int
    unchanged: int = 0


@dataclass(slots=True)
class Report:
    """What `build_report` returns: the figures and the slowest samples."""

    figures: list[Figures] = field(default_factory=list)
    slowest: list[Sample] = field(default_factory=list)
    runs: int = 0
    manual_runs: int = 0
    samples: int = 0
    unchanged: int = 0


def nearest_rank(values: list[float], percent: float) -> float:
    """Return the nearest-rank percentile of a non-empty list.

    The percentile is the value at rank `ceil(percent / 100 * n)` of the sorted list,
    counted from 1. It is a value of the list, and it needs no interpolation.
    """
    ordered = sorted(values)
    rank = max(1, math.ceil(percent / 100 * len(ordered)))
    return ordered[rank - 1]


def milliseconds(seconds: float) -> int:
    """Return a time in seconds as a whole number of milliseconds."""
    return round(seconds * 1000)


def source_of(
    run: Run, triggers: dict[bytes, list[Trigger]], users: dict[str, str]
) -> tuple[str, float]:
    """Return the source of a run, and the time that its delay counts from.

    An automation run's source is the entity of the state change that carries the run's
    parent context. Where several entities changed under that context, the entity that
    the run's trigger description names wins, and the first change is the other choice.
    A run with no such change takes its trigger description. A manual action takes the
    user's name.
    """
    if run.automation == MANUAL:
        name = users.get(run.user_id or "", run.user_id or "unknown user")
        return f"user {name}", run.t
    candidates = triggers.get(run.trigger_id, []) if run.trigger_id else []
    if candidates:
        named = set(_DESCRIPTION_ENTITY.findall(run.description or ""))
        for candidate in candidates:
            if candidate.entity_id in named:
                return candidate.entity_id, candidate.t
        first = candidates[0]
        return first.entity_id, first.t
    return run.description or "unknown trigger", run.t


def first_changes(
    run: Run,
    entities: dict[str, float],
    changes: dict[str, list[Change]],
    fallback: float,
) -> dict[str, float | None]:
    """Return the time of the first change of each target after its call, or None.

    A change with the run's context counts first, whatever its kind. A target with none
    takes its first change of state within `fallback` seconds after the call.
    """
    found: dict[str, float | None] = {}
    for entity_id, called in entities.items():
        rows = [row for row in changes.get(entity_id, []) if row.t >= called]
        by_context = [row for row in rows if row.context_id == run.context_id]
        if by_context:
            found[entity_id] = by_context[0].t
            continue
        late = [row for row in rows if row.changed and row.t <= called + fallback]
        found[entity_id] = late[0].t if late else None
    return found


def build_report(
    runs: list[Run],
    calls: list[Call],
    changes: list[Change],
    triggers: list[Trigger],
    users: dict[str, str],
    fallback: float,
    slowest: int,
) -> Report:
    """Return the report of the runs: one row of figures for each source, automation and target.

    A run's targets are the entities that its calls name. Its calls are the calls with
    its context. A target that never changes counts in `unchanged` and gives no delay.
    The rows of figures come slowest first by the 90th percentile.
    """
    calls_by_context: dict[bytes, list[Call]] = defaultdict(list)
    for call in calls:
        calls_by_context[call.context_id].append(call)
    changes_by_entity: dict[str, list[Change]] = defaultdict(list)
    for change in sorted(changes, key=lambda row: row.t):
        changes_by_entity[change.entity_id].append(change)
    triggers_by_context: dict[bytes, list[Trigger]] = defaultdict(list)
    for trigger in sorted(triggers, key=lambda row: row.t):
        triggers_by_context[trigger.context_id].append(trigger)

    report = Report()
    groups: dict[tuple[str, str, str], list[Sample]] = defaultdict(list)
    unchanged: dict[tuple[str, str, str], int] = defaultdict(int)
    for run in runs:
        own = calls_by_context.get(run.context_id, [])
        called: dict[str, float] = {}
        for call in own:
            for entity_id in call.entities:
                called[entity_id] = min(call.t, called.get(entity_id, call.t))
        if not called:
            continue
        report.runs += 1
        if run.automation == MANUAL:
            report.manual_runs += 1
        source, started = source_of(run, triggers_by_context, users)
        found = first_changes(run, called, changes_by_entity, fallback)
        for entity_id, calling in called.items():
            key = (source, run.automation, entity_id)
            changed = found[entity_id]
            if changed is None:
                unchanged[key] += 1
                report.unchanged += 1
                continue
            groups[key].append(
                Sample(
                    source=source,
                    automation=run.automation,
                    target=entity_id,
                    t=started,
                    ha=calling - started,
                    device=changed - calling,
                    total=changed - started,
                )
            )
    for key in groups.keys() | unchanged.keys():
        samples = groups.get(key, [])
        if samples:
            report.figures.append(
                Figures(
                    *key,
                    runs=len(samples),
                    p50=milliseconds(nearest_rank([s.total for s in samples], 50)),
                    p90=milliseconds(nearest_rank([s.total for s in samples], 90)),
                    longest=milliseconds(max(s.total for s in samples)),
                    ha_p90=milliseconds(nearest_rank([s.ha for s in samples], 90)),
                    device_p90=milliseconds(
                        nearest_rank([s.device for s in samples], 90)
                    ),
                    unchanged=unchanged.get(key, 0),
                )
            )
        else:
            report.figures.append(
                Figures(
                    *key,
                    runs=0,
                    p50=0,
                    p90=0,
                    longest=0,
                    ha_p90=0,
                    device_p90=0,
                    unchanged=unchanged[key],
                )
            )
        report.samples += len(samples)
    report.figures.sort(
        key=lambda row: (-row.p90, row.source, row.automation, row.target)
    )
    everything = [sample for samples in groups.values() for sample in samples]
    everything.sort(key=lambda row: (-row.total, row.t))
    report.slowest = everything[:slowest]
    return report
