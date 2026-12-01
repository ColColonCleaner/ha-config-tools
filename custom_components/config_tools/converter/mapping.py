"""Map a YAML entity of Home Assistant to the steps of its helper form.

This module imports nothing from Home Assistant. The converter reads a YAML definition,
asks this module for a proposal, and sends each proposal step to Home Assistant's
flow manager.

The option keys are the keys in Home Assistant's helper forms: the files
`config_flow.py` in the components template, history_stats, statistics and filter. A
release can change a form, so the converter stops on a version other than
TESTED_VERSION.

A proposal is a dict:

    handler   the flow's integration: template, history_stats, statistics or filter
    steps     the input for each flow step, in order. A menu step is
              `{"next_step_id": ...}`
    name      the helper's name
    lost      each option that has no field, and that the caller accepted to lose
    registry  each setting that goes into the new entity's registry entry, such
              as an icon
    notes     each value that the mapping changed, with the reason
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import hashlib
import json
import re
from typing import Any

# The Home Assistant version whose forms the converter's tests ran against.
TESTED_VERSION = "2026.12.0b3"

# The converter's loader turns a tag such as `!secret x` into the text
# `<!secret x>`.
MARKER = "<!"

_CLOCK = re.compile(r"^(\d+):(\d{1,2})(?::(\d{1,2}))?$")
_UNIT_SECONDS: dict[str, int] = {
    "days": 86400,
    "hours": 3600,
    "minutes": 60,
    "seconds": 1,
}

# For each template form: the keys that take the YAML value as it is, and the keys that
# the form needs.
_TEMPLATE_FORMS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "sensor": (
        ("state", "device_class", "state_class", "unit_of_measurement"),
        ("state",),
    ),
    "binary_sensor": (("state", "device_class"), ("state",)),
    "lock": (("state", "lock", "unlock", "open", "code_format"), ("lock", "unlock")),
    "cover": (
        (
            "state",
            "open_cover",
            "close_cover",
            "stop_cover",
            "position",
            "set_cover_position",
            "device_class",
        ),
        (),
    ),
}
_ACTION_KEYS: tuple[str, ...] = (
    "lock",
    "unlock",
    "open",
    "open_cover",
    "close_cover",
    "stop_cover",
    "set_cover_position",
)
# The converter keeps the entity ID itself, so these keys of a definition are no form
# values.
_NOT_A_FIELD: tuple[str, ...] = ("name", "unique_id", "default_entity_id")
# The decimals of a filter helper whose YAML filter rounds nothing.
NO_ROUNDING = 10
# The template form refuses the device class `water` with a flow unit. The device class
# `volume_flow_rate` takes `gal/min` and `gal/h`.
FLOW_UNITS: dict[str, str] = {
    "gal/min": "gal/min",
    "gal/hr": "gal/h",
    "gal/h": "gal/h",
}


class Refusal(Exception):
    """The converter refuses the entity. The text says why."""


def is_template(value: object) -> bool:
    """Return True for a text that holds a template mark."""
    return isinstance(value, str) and any(mark in value for mark in ("{{", "{%", "{#"))


def no_marker(value: object, path: str = "") -> None:
    """Refuse a definition that holds a tag, such as `!secret`. The UI takes no tag."""
    if isinstance(value, str) and value.startswith(MARKER):
        raise Refusal(
            f"{path or 'the definition'} holds the tag {value}, and the UI takes no tag"
        )
    if isinstance(value, dict):
        for key, item in value.items():
            no_marker(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            no_marker(item, f"{path}[{index}]")


def seconds_of(value: object) -> int:
    """Return the whole seconds of a constant YAML duration.

    The duration is a number of seconds, `HH:MM`, `HH:MM:SS`, or a dict of days, hours,
    minutes and seconds.
    """
    total: float
    if isinstance(value, bool):
        raise Refusal(f"the duration {value!r} is no duration")
    if isinstance(value, (int, float)):
        total = value
    elif isinstance(value, str):
        match = _CLOCK.match(value.strip())
        if not match:
            raise Refusal(
                f"the duration {value!r} is no constant in the form HH:MM or HH:MM:SS"
            )
        total = int(match[1]) * 3600 + int(match[2]) * 60 + int(match[3] or 0)
    elif isinstance(value, dict):
        unknown = sorted(set(value) - set(_UNIT_SECONDS))
        if unknown or not value:
            raise Refusal(
                f"the duration {value!r} holds the keys {unknown}, which the form "
                "does not take"
            )
        if any(
            isinstance(v, bool) or not isinstance(v, (int, float))
            for v in value.values()
        ):
            raise Refusal(f"the duration {value!r} holds a value that is no number")
        total = sum(v * _UNIT_SECONDS[k] for k, v in value.items())
    else:
        raise Refusal(f"the duration {value!r} is no duration")
    if total < 0 or total != int(total):
        raise Refusal(f"the duration {value!r} is no whole number of seconds from 0 up")
    return int(total)


def duration(value: object, *, days: bool) -> dict[str, int]:
    """Return the value of a duration field. With no days, the hours can pass 24."""
    total = seconds_of(value)
    out: dict[str, int] = {}
    if days:
        out["days"], total = divmod(total, 86400)
    hours, rest = divmod(total, 3600)
    out["hours"] = hours
    out["minutes"], out["seconds"] = divmod(rest, 60)
    return out


def _name(definition: Mapping[str, Any], fallback: str | None) -> str:
    name = definition.get("name") or fallback
    if not isinstance(name, str) or not name.strip():
        raise Refusal("the entity has no name, and the form needs one")
    if is_template(name):
        raise Refusal("the name is a template, and the form takes a constant name")
    return name


def _proposal(
    handler: str,
    steps: list[dict[str, Any]],
    name: str,
    *,
    lost: list[str] | None = None,
    registry: dict[str, Any] | None = None,
    notes: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "handler": handler,
        "steps": steps,
        "name": name,
        "lost": lost or [],
        "registry": registry or {},
        "notes": notes or [],
    }


def template_entity(
    platform: str,
    definition: Mapping[str, Any],
    *,
    fallback_name: str | None = None,
    accept: Sequence[str] = (),
    state: str | None = None,
) -> dict[str, Any]:
    """Return the proposal for a template entity.

    `accept` names each loss that the caller accepted: `icon template`, `attributes` or
    `picture`.

    `state` is for an entity with a trigger, whose helper form has no trigger. It is
    the helper's state template, which reads the helper that stores the trigger's
    value. It replaces the YAML entity's state, and a binary sensor's `auto_off`. The proposal names both as lost.
    """
    if platform not in _TEMPLATE_FORMS:
        raise Refusal(
            f"the converter has no mapping for the template form {platform!r}"
        )
    no_marker(definition)
    plain, required = _TEMPLATE_FORMS[platform]
    values: dict[str, Any] = {"name": _name(definition, fallback_name)}
    extra: dict[str, Any] = {}
    lost: list[str] = []
    registry: dict[str, Any] = {}
    notes: list[str] = []
    if state is not None:
        if not is_template(state):
            raise Refusal(
                "the state for an entity with a trigger holds no template, and the "
                "helper needs one that reads its storing helper"
            )
        lost = [key for key in ("auto_off",) if key in definition] + ["trigger"]
        definition = {
            **{key: value for key, value in definition.items() if key != "auto_off"},
            "state": state,
        }
    for key, value in definition.items():
        if key in _NOT_A_FIELD:
            continue
        if key in plain:
            values[key] = (
                [value] if key in _ACTION_KEYS and isinstance(value, dict) else value
            )
        elif key in ("delay_on", "delay_off") and platform == "binary_sensor":
            if is_template(value):
                raise Refusal(
                    f"{key} is a template, and the form takes a constant duration"
                )
            extra[key] = duration(value, days=False)
        elif key == "availability":
            extra[key] = value
        elif key == "icon":
            if is_template(value):
                lost.append("icon template")
            else:
                registry["icon"] = value
        elif key in ("attributes", "picture"):
            if value:
                lost.append(key)
        else:
            raise Refusal(
                f"the option {key!r} has no field in the template form of a {platform}"
            )
    missing = [key for key in required if key not in values]
    if missing:
        raise Refusal(f"the form of a template {platform} needs {', '.join(missing)}")
    if platform == "cover" and ("open_cover" in values) != ("close_cover" in values):
        raise Refusal(
            "the cover form takes open_cover and close_cover together, or neither"
        )
    # A given state is the caller's consent to lose the trigger and auto_off.
    given = ("auto_off", "trigger") if state is not None else ()
    refused = [loss for loss in lost if loss not in (*accept, *given)]
    if refused:
        raise Refusal(
            f"the form has no field for: {', '.join(refused)}. Accept the loss, or "
            "keep the entity in YAML"
        )
    unit = values.get("unit_of_measurement")
    if (
        platform == "sensor"
        and values.get("device_class") == "water"
        and unit in FLOW_UNITS
    ):
        values["device_class"] = "volume_flow_rate"
        values["unit_of_measurement"] = FLOW_UNITS[unit]
        notes.append(
            f"device class water with {unit} became volume_flow_rate with "
            f"{FLOW_UNITS[unit]}, because the form refuses a flow unit for water"
        )
    if extra:
        values["additional_options"] = extra
    return _proposal(
        "template",
        [{"next_step_id": platform}, values],
        values["name"],
        lost=lost,
        registry=registry,
        notes=notes,
    )


def _only(definition: Mapping[str, Any], allowed: Sequence[str], kind: str) -> None:
    unknown = sorted(set(definition) - set(allowed) - {"platform", "unique_id"})
    if unknown:
        raise Refusal(
            f"the option(s) {', '.join(unknown)} have no field in the {kind} form"
        )


def _entity(definition: Mapping[str, Any]) -> str:
    entity_id = definition.get("entity_id")
    if not isinstance(entity_id, str) or "." not in entity_id:
        raise Refusal("the definition has no source entity")
    return entity_id


def history_stats(
    definition: Mapping[str, Any], *, fallback_name: str | None = None
) -> dict[str, Any]:
    """Return the proposal for a history_stats sensor."""
    no_marker(definition)
    _only(
        definition,
        (
            "name",
            "entity_id",
            "state",
            "type",
            "start",
            "end",
            "duration",
            "min_state_duration",
            "state_class",
        ),
        "history_stats",
    )
    kind = definition.get("type", "time")
    if kind not in ("time", "ratio", "count"):
        raise Refusal(f"the type {kind!r} is none of time, ratio and count")
    states = definition.get("state")
    states = states if isinstance(states, list) else [states]
    if not states or any(not isinstance(s, str) for s in states):
        raise Refusal(
            "each state must be text. Put a state such as on in quotation marks"
        )
    options: dict[str, Any] = {
        key: definition[key] for key in ("start", "end") if key in definition
    }
    if "duration" in definition:
        options["duration"] = duration(definition["duration"], days=True)
    if len(options) != 2:
        raise Refusal("the form needs exactly two of start, end and duration")
    # YAML defaults to measurement and takes null (history_stats/sensor.py), and the
    # form's state_class field is optional (history_stats/config_flow.py).
    state_class = definition.get("state_class", "measurement")
    if state_class is not None:
        options["state_class"] = state_class
    if "min_state_duration" in definition:
        # The options step holds it in its section additional_settings
        # (components/history_stats/config_flow.py lines 150 to 153 in 2026.12.0b3).
        options["additional_settings"] = {
            "min_state_duration": duration(definition["min_state_duration"], days=True)
        }
    name = _name(definition, fallback_name)
    return _proposal(
        "history_stats",
        [
            {"name": name, "entity_id": _entity(definition), "type": kind},
            {"state": states},
            options,
        ],
        name,
    )


def statistics(
    definition: Mapping[str, Any], *, fallback_name: str | None = None
) -> dict[str, Any]:
    """Return the proposal for a statistics sensor."""
    no_marker(definition)
    _only(
        definition,
        (
            "name",
            "entity_id",
            "state_characteristic",
            "sampling_size",
            "max_age",
            "keep_last_sample",
            "percentile",
            "precision",
        ),
        "statistics",
    )
    if not isinstance(definition.get("state_characteristic"), str):
        raise Refusal("the form needs a state characteristic")
    options: dict[str, Any] = {
        "keep_last_sample": bool(definition.get("keep_last_sample", False)),
        "percentile": definition.get("percentile", 50),
        "precision": definition.get("precision", 2),
    }
    if "sampling_size" in definition:
        options["sampling_size"] = definition["sampling_size"]
    if "max_age" in definition:
        options["max_age"] = duration(definition["max_age"], days=False)
    if "sampling_size" not in options and "max_age" not in options:
        raise Refusal("the form needs a maximum age or a sampling size")
    if options["keep_last_sample"] and "max_age" not in options:
        raise Refusal("keep_last_sample needs a maximum age")
    name = _name(definition, fallback_name)
    return _proposal(
        "statistics",
        [
            {"name": name, "entity_id": _entity(definition)},
            {"state_characteristic": definition["state_characteristic"]},
            options,
        ],
        name,
    )


def filter_step(spec: Any) -> tuple[str, dict[str, Any]]:
    """Return the filter and the values of its form, for one filter of a filter sensor."""
    if not isinstance(spec, dict) or not isinstance(spec.get("filter"), str):
        raise Refusal(f"{spec!r} is no filter")
    params = {key: value for key, value in spec.items() if key != "filter"}
    name: str = spec["filter"]
    precision = params.pop("precision", None)
    if precision is None:
        # In YAML, lowpass and time_simple_moving_average round to 2 decimals by
        # default, and the other filters round nothing (filter/sensor.py). The form
        # always rounds, and its field has no maximum, so NO_ROUNDING decimals keep
        # each real value as it was.
        precision = (
            2 if name in ("lowpass", "time_simple_moving_average") else NO_ROUNDING
        )

    def events(default: int = 1) -> int:
        size = params.pop("window_size", default)
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise Refusal(f"the window size {size!r} of {name} is no count of states")
        return size

    values: dict[str, Any]
    if name in ("outlier", "lowpass"):
        values = {"window_size": events()}
        if name == "outlier":
            values["radius"] = params.pop("radius", 2.0)
        else:
            values["time_constant"] = params.pop("time_constant", 10)
    elif name == "range":
        values = {
            key: params.pop(key)
            for key in ("lower_bound", "upper_bound")
            if key in params
        }
        # Core's YAML schema coerces a bound with Coerce(float) (filter/sensor.py).
        for key, bound in values.items():
            if isinstance(bound, (int, float)) and not isinstance(bound, bool):
                continue
            try:
                values[key] = float(bound)
            except (TypeError, ValueError):
                raise Refusal(f"the {key} {bound!r} of range is no number") from None
    elif name == "throttle":
        values = {"window_size": events()}
    elif name in ("time_simple_moving_average", "time_throttle"):
        if "window_size" not in params:
            raise Refusal(f"{name} needs a window size")
        values = {"window_size": duration(params.pop("window_size"), days=False)}
        if name == "time_simple_moving_average":
            if params.pop("type", "last") != "last":
                raise Refusal("the moving average form takes the type last only")
            values["type"] = "last"
    else:
        raise Refusal(f"the filter {name!r} has no form")
    if params:
        raise Refusal(
            f"the parameter(s) {', '.join(sorted(params))} of {name} have no field"
        )
    values["precision"] = precision
    return name, values


def cascade(
    sensors: Sequence[Mapping[str, Any]], failed: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    """Return the filter helpers for the YAML filter sensors, in the order to make them.

    Each sensor is a dict with `name`, `entity_id` (its source), `filters` and `old_id`
    (its entity ID of today). A stage is one filter helper on the stage before it, so a
    chain of three filters becomes three helpers. The last stage takes the sensor's name
    and old entity ID. A stage before it takes the name `<name> - <filter>`.
    Sensors with the same source and the same first filters share those stages, and the
    list's first such sensor names them.

    Each stage is a dict: `key`, `name`, `filter`, `values`, `old_id` (the last stage
    only), and either `source` (an entity ID) or `parent` (the previous stage's key).

    With `failed`, a sensor that the mapping refuses gets its reason there, by its
    `old_id`, and the other sensors go on. With no `failed`, the first refusal stops.
    """
    stages: dict[str, dict[str, Any]] = {}
    for sensor in sensors:
        try:
            no_marker(sensor)
            _only(sensor, ("name", "entity_id", "filters", "old_id"), "filter")
            name, source, old_id = (
                _name(sensor, None),
                _entity(sensor),
                sensor.get("old_id"),
            )
            filters = sensor.get("filters")
            if not isinstance(filters, list) or not filters:
                raise Refusal("the filter sensor has no filter")
            steps = [filter_step(spec) for spec in filters]
        except Refusal as error:
            if failed is None:
                raise
            failed[str(sensor.get("old_id"))] = str(error)
            continue
        parent: str | None = None
        for index, (filter_name, values) in enumerate(steps):
            last = index == len(steps) - 1
            key = (
                f"last:{old_id}"
                if last
                else json.dumps([source, steps[: index + 1]], sort_keys=True)
            )
            if key in stages:
                if last:
                    raise Refusal(f"two filter sensors have the entity ID {old_id}")
                parent = key
                continue
            earlier = sum(1 for other, _ in steps[:index] if other == filter_name)
            numbered = f" {earlier + 1}" if earlier else ""
            stage: dict[str, Any] = {
                "key": key,
                "filter": filter_name,
                "values": values,
                "name": name if last else f"{name} - {filter_name}{numbered}",
            }
            if last:
                stage["old_id"] = old_id
            if parent is None:
                stage["source"] = source
            else:
                stage["parent"] = parent
            stages[key] = stage
            parent = key
    return list(stages.values())


def filter_proposal(
    stage: Mapping[str, Any], source_entity_id: str | None
) -> dict[str, Any]:
    """Return the proposal for one stage of `cascade`, on the entity that it reads."""
    return _proposal(
        "filter",
        [
            {
                "name": stage["name"],
                "entity_id": source_entity_id,
                "filter": stage["filter"],
            },
            dict(stage["values"]),
        ],
        stage["name"],
    )


def batch_code(entity_ids: Sequence[str], proposals: object, unique: str) -> str:
    """Return the code of a dry run.

    `unique` is a string that no other dry run has, such as Home Assistant's start with
    the dry run's number. So each dry run has its own code, and a convert never finds
    the records that an earlier batch for the same entities wrote.
    """
    text = json.dumps(
        [sorted(entity_ids), proposals, unique], sort_keys=True, default=str
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
