"""The converter's three tools, which make a UI helper from a YAML entity.

One tool plans a conversion, which is the dry run for the other two. One tool makes the
helpers of a filter sensor beside its YAML sensor, for a comparison. One tool makes the
helpers of a plan. The package converter holds what the tools do.

A proof and a conversion can take longer than one request of an MCP client may take, so
each one runs as a task of Home Assistant. A call waits for the task for a limited time.
A call that the task outlives returns that the run goes on, and a second call with the
same arguments waits for the same task.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
import json
from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.llm import LLMContext, ToolAnnotations, ToolResult

from .const import DOMAIN, SHOW_PLAN_TEXT, TOOL_PREFIX
from .converter import engine, mapping, plan
from .converter.api import Api
from .tools import READS, WRITES, CheckedTool

# How long one call waits for a run, in seconds. The MCP server of Home Assistant ends a
# request after 60 seconds.
WAIT = 45
# The longest and the shortest wait for the first state of a new helper, in seconds.
MIN_STATE_WAIT = 10
MAX_STATE_WAIT = 600
DEFAULT_STATE_WAIT = 120
# A plan changes nothing in Home Assistant, and it writes its proposal file. Each plan
# has its own batch code, and it makes the earlier plan's code invalid.
PLANS = ToolAnnotations(
    read_only=False, destructive=False, idempotent=False, open_world=False
)
# A proof makes helpers, and it changes nothing that exists.
ADDS = ToolAnnotations(
    read_only=False, destructive=False, idempotent=False, open_world=False
)
ENTITY_IDS_TEXT = (
    "The YAML entities' IDs, such as sensor.zero_reading. A batch holds 1 "
    f"to {plan.MAX_BATCH} entities."
)
BATCH_TEXT = (
    "The batch code that the plan for the same entities returned. It must be the code "
    "that the newest plan for these entities returned since Home Assistant's last start."
)
RUNNING_TEXT = (
    f"A call waits {WAIT} seconds for the run. When the run takes longer, the call "
    "returns running, and a second call with the same arguments waits for the result."
)
_ERRORS = (engine.Stop, engine.ApiError, mapping.Refusal)
EARLIER_RUN_TEXT = (
    "This result is from a run that ended before this call. A new call starts a new "
    "run."
)


def _refused(error: Exception) -> ToolResult:
    """Return the result of a call that stopped, with the reason."""
    return ToolResult(data={"error": str(error)}, error=True)


def converter_api(hass: HomeAssistant) -> engine.Api:
    """Return the one object through which the engine reaches this Home Assistant.

    It lives as long as Home Assistant runs, because it holds the newest batch code of
    each dry run.
    """
    data: dict[str, Any] = hass.data.setdefault(DOMAIN, {})
    if "converter_api" not in data:
        made: engine.Api = Api(hass)
        data["converter_api"] = made
    api: engine.Api = data["converter_api"]
    return api


async def _wait_for_run(
    hass: HomeAssistant,
    kind: str,
    batch: str,
    arguments: dict[str, Any],
    start: Callable[[], Coroutine[Any, Any, dict[str, Any]]],
) -> ToolResult:
    """Start the run for these arguments, or find it, and wait for its result.

    The run is a task of Home Assistant, so it goes on when this call ends first. Each
    call that waits when the run ends gets its result, and a later call starts a new run.
    The key holds each argument, so a call with other arguments starts its own run. A
    run that ended before the call gives its result one more time, because its caller
    can have stopped waiting, and the result says so (finding D15).
    """
    runs: dict[tuple[str, str, str], asyncio.Task[dict[str, Any]]] = (
        hass.data.setdefault(DOMAIN, {}).setdefault("converter_runs", {})
    )
    key = (kind, batch, json.dumps(arguments, sort_keys=True))
    task = runs.get(key)
    earlier = task is not None and task.done()
    if task is None:
        task = hass.async_create_task(start(), f"{DOMAIN} {kind} {batch}")
        runs[key] = task
    done, _pending = await asyncio.wait({task}, timeout=WAIT)
    if not done:
        running: dict[str, Any] = {
            "running": True,
            "batch": batch,
            "next": f"The run goes on in Home Assistant. It did not end in {WAIT} "
            "seconds. Call this tool again with the same arguments to wait for its "
            "result.",
        }
        return ToolResult(data=running)
    # Two calls can wait on one run, and the first one that wakes removes it.
    runs.pop(key, None)
    try:
        result = task.result()
    except _ERRORS as error:
        if not earlier:
            return _refused(error)
        return ToolResult(
            data={"error": f"{error} {EARLIER_RUN_TEXT}", "earlier_run": True},
            error=True,
        )
    if earlier:
        return ToolResult(
            data={**result, "earlier_run": True, "earlier_run_text": EARLIER_RUN_TEXT}
        )
    return ToolResult(data=result)


def _entity_ids_schema() -> Any:
    return probatio.All([str], probatio.Length(min=1, max=plan.MAX_BATCH))


class PlanConversionTool(CheckedTool):
    """Plan the conversion of YAML entities, and change nothing."""

    name = f"{TOOL_PREFIX}plan_conversion"
    title = "Plan a conversion of YAML entities"
    description = (
        "Plans how YAML entities become UI helpers. A YAML entity is "
        "an entity that a configuration YAML file defines, so the UI cannot "
        "edit it. The tool handles a template entity with no trigger, and a "
        "history_stats, a statistics and a filter sensor. This is the converter's "
        "dry run: it makes no helper and changes no entity. It checks each helper's "
        "form with the YAML definition's values, and it keeps the plan in "
        "a file of its own. It returns a batch code, and for each entity the helpers "
        "to make, or the reason why the converter refuses it. It names each entity "
        "that a helper reads and that has no entity, in sources_without_entity. It "
        "names each automation that the YAML domain's reload or the conversion can "
        "start, with the step at which it fires, in automations_that_can_start. "
        "A YAML option with no "
        "field in the form, such as an icon template, refuses the entity until the "
        "call accepts that loss for it. A template entity with a trigger has no "
        "helper form. To convert one, first make a helper that stores its value and "
        "an automation with its trigger that writes the value there. Then give the "
        "state template that reads the storing helper in state_templates."
    )
    integration = DOMAIN
    annotations = PLANS
    parameters = probatio.Schema(
        {
            probatio.Required(
                "entity_ids", description=ENTITY_IDS_TEXT
            ): _entity_ids_schema(),
            probatio.Optional(
                "accept_losses",
                description=(
                    "The losses that the caller accepts: an object with an entity ID "
                    "as each key and a list of losses as its value. The losses are "
                    "icon template, attributes and picture."
                ),
            ): {str: [str]},
            probatio.Optional(
                "state_templates",
                description=(
                    "For each template entity with a trigger: an object with its "
                    "entity ID as the key and its helper's state template as the "
                    "value, such as {{ is_state('timer.door_hold', 'active') }}. The "
                    "template reads the helper that stores the trigger's value."
                ),
            ): {str: str},
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Make the dry run, and return its summary or the reason for no plan."""
        entity_ids: list[str] = arguments["entity_ids"]
        try:
            document = await engine.dry_run(
                converter_api(hass),
                entity_ids,
                arguments.get("accept_losses"),
                arguments.get("state_templates"),
            )
        except _ERRORS as error:
            return _refused(error)
        data = engine.summary(document)
        data["next"] = (
            f"{SHOW_PLAN_TEXT} This plan changed nothing. Show each row of "
            "automations_that_can_start to the user before the reload, because the "
            "reload and the conversion can start those automations. To make the "
            "helpers, first take each YAML "
            "definition in the batch out of its YAML file and reload its YAML domain. "
            f"Then call {TOOL_PREFIX}convert_entities with the same entity_ids and "
            f"the batch {document['batch']!r}."
        )
        return ToolResult(data=data)


class ProveConversionTool(CheckedTool):
    """Make the helpers of a filter sensor beside its YAML sensor."""

    name = f"{TOOL_PREFIX}prove_conversion"
    title = "Prove the conversion of a filter sensor"
    description = (
        "Makes the helpers of a YAML filter sensor beside that sensor, so that both "
        "run side by side for a comparison. A chain of filters becomes one filter "
        "helper for each filter. The last helper gets the YAML sensor's entity ID "
        "with _proof at its end. The YAML sensor stays as it is. A later "
        "conversion deletes the proof helper and keeps the helpers before it. "
        + RUNNING_TEXT
    )
    integration = DOMAIN
    annotations = ADDS
    parameters = probatio.Schema(
        {
            probatio.Required(
                "entity_ids", description=ENTITY_IDS_TEXT
            ): _entity_ids_schema(),
            probatio.Required("batch", description=BATCH_TEXT): str,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Start the proof or find it, and return its result when it ends in time."""
        entity_ids: list[str] = arguments["entity_ids"]
        batch: str = arguments["batch"]
        api = converter_api(hass)
        return await _wait_for_run(
            hass,
            "proof",
            batch,
            {"entity_ids": entity_ids},
            lambda: engine.proof(api, entity_ids, batch),
        )


class ConvertEntitiesTool(CheckedTool):
    """Make a plan's helpers, with the YAML entities' IDs."""

    name = f"{TOOL_PREFIX}convert_entities"
    title = "Convert YAML entities to helpers"
    description = (
        "Makes a plan's helpers, each with its YAML entity's ID and settings. "
        "Before this call, each YAML definition in the batch must be out "
        "of its YAML file, and its YAML domain reloaded: the tool stops with the "
        "reason when a definition or a state of it is still there. For each entity, "
        "the tool writes a record, makes the helper, gives the helper the old "
        "registry entry with the entity ID and the settings, reloads the helper, and "
        "checks its state. A helper whose form stops leaves the old entity as it "
        "was. The tool stops at the first check that fails, and it undoes "
        "nothing. A second call with the same batch code continues from the records. "
        "The tool never writes a YAML file, never reloads a YAML domain and never "
        "restarts. " + RUNNING_TEXT
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = probatio.Schema(
        {
            probatio.Required(
                "entity_ids", description=ENTITY_IDS_TEXT
            ): _entity_ids_schema(),
            probatio.Required("batch", description=BATCH_TEXT): str,
            probatio.Optional(
                "timeout",
                description=(
                    "How long the tool waits for the first state of each new helper, "
                    f"in seconds, from {MIN_STATE_WAIT} to {MAX_STATE_WAIT}. The "
                    f"default is {DEFAULT_STATE_WAIT}."
                ),
            ): probatio.All(
                int, probatio.Range(min=MIN_STATE_WAIT, max=MAX_STATE_WAIT)
            ),
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Start the conversion or find it, and return its result when it ends in time."""
        entity_ids: list[str] = arguments["entity_ids"]
        batch: str = arguments["batch"]
        timeout: int = arguments.get("timeout", DEFAULT_STATE_WAIT)
        api = converter_api(hass)
        return await _wait_for_run(
            hass,
            "convert",
            batch,
            {"entity_ids": entity_ids, "timeout": timeout},
            lambda: engine.convert(api, entity_ids, batch, timeout),
        )


class ListYamlEntitiesTool(CheckedTool):
    """Return the YAML entities that the converter knows."""

    name = f"{TOOL_PREFIX}list_yaml_entities"
    title = "List the YAML entities"
    description = (
        "Returns each entity that a configuration YAML file defines and that "
        "the converter knows: a template entity, and a history_stats, a statistics "
        "and a filter sensor. The UI cannot edit such an entity. Each row has the "
        "entity ID, the kind, the name, the definition's file and line, and "
        "whether the entity has a trigger. The result also has the number of entities "
        "of each kind. With all_kinds, the result also lists each other definition "
        "that the UI cannot edit, such as an automation or a script in a package, an "
        "MQTT entity, a helper, a customize entry or a platform item such as a TTS "
        "platform, each with its kind, name, file and line, and the count of each "
        "kind. The tool reads the YAML files with their include tags, and it never "
        "opens secrets.yaml. It returns no part of a definition."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            probatio.Optional(
                "all_kinds",
                description=(
                    "True to add each definition in a YAML file that the UI cannot "
                    "edit, of every kind, beside the entities that the converter "
                    "knows. A definition in automations.yaml, scripts.yaml or "
                    "scenes.yaml is the UI's, and does not count. The kinds are "
                    "<domain>/<platform>, template/<domain>, "
                    "template-trigger/<domain>, mqtt/<domain>, automation, script, "
                    "scene, zone, each helper such as input_boolean, and customize."
                ),
            ): bool,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Read the YAML configuration, and return its entities or the reason for none."""
        api = converter_api(hass)
        try:
            found = await api.load_entities()
        except _ERRORS as error:
            return _refused(error)
        rows = plan.listing(found, api.registry_entries())
        counts: dict[str, int] = {}
        for row in rows:
            counts[row["kind"]] = counts.get(row["kind"], 0) + 1
        listed: dict[str, Any] = {
            "entities": rows,
            "counts": dict(sorted(counts.items())),
            "with_a_trigger": sum(1 for row in rows if row["has_trigger"]),
        }
        if arguments.get("all_kinds") is True:
            try:
                definitions = await api.load_definitions()
            except _ERRORS as error:
                return _refused(error)
            kinds: dict[str, int] = {}
            for definition in definitions:
                kinds[definition["kind"]] = kinds.get(definition["kind"], 0) + 1
            listed["definitions"] = definitions
            listed["definition_counts"] = dict(sorted(kinds.items()))
            listed["definition_total"] = len(definitions)
        return ToolResult(data=listed)


def converter_tools() -> list[llm.Tool]:
    """Return one instance for each converter tool."""
    return [
        ListYamlEntitiesTool(),
        PlanConversionTool(),
        ProveConversionTool(),
        ConvertEntitiesTool(),
    ]
