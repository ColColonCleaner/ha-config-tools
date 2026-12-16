"""Two tools that read what the MQTT integration holds and receives.

One tool sends core's command mqtt/device/debug_info, which the UI's MQTT device page
uses, for each named device (components/mqtt/__init__.py and debug_info.py of 2026.12.2).
The other sends core's command mqtt/subscribe for a time, and returns each message that
arrives (components/mqtt/__init__.py). Each payload passes core's log mask and the
mask of masks.py, because a payload can hold a key or a code.
"""

from __future__ import annotations

from collections.abc import Callable
import csv
import datetime
import io
import json
from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, llm
from homeassistant.helpers.llm import LLMContext, ToolResult

from .commands import async_send, async_subscription
from .const import DOMAIN, TOOL_PREFIX
from .core_internals import core_log_mask, internal_refusal
from .definitions import WriteRefused
from .masks import masked
from .tools import READS, CheckedTool

ENTITY_LIMIT = 100
MESSAGE_LIMIT = 100
SECONDS = 5
# The longest subscription, in seconds. With core's result before it, a call stays below
# the 60 seconds that Home Assistant gives one MCP request.
MAX_SECONDS = 30
PAYLOAD_CHARS = 2000
# What follows a payload that the tool cut.
CUT = "[cut]"
MESSAGE_COLUMNS = ("time", "topic", "qos", "retain", "payload")
NO_MQTT = (
    "Home Assistant holds no loaded MQTT entry, so no broker connection exists. Core "
    "registers the MQTT commands also for an entry that is disabled or failed."
)
DEBUG_TEXTS = {
    "device_ids": (
        "The devices' IDs, from 1 to 20, such as config_tools__list_devices gives."
    ),
    "include_messages": (
        "True to add the last messages that core keeps for each topic: at most 10 for "
        "each topic, with their payloads after the mask."
    ),
    "limit": (
        f"The most entities to return, from 1 to 500. The default is {ENTITY_LIMIT}."
    ),
}
MESSAGE_TEXTS = {
    "topic": (
        "The topic filter, as MQTT takes it, with + for one level and # for each level "
        "below, such as example/+/status or example/#."
    ),
    "seconds": (
        f"How long the subscription runs, from 1 to {MAX_SECONDS} seconds. The default "
        f"is {SECONDS}. A retained message arrives at once."
    ),
    "qos": "The subscription's QoS, 0, 1 or 2. The default is core's, 0.",
    "retained_only": "True to keep only the messages with the retain flag.",
    "limit": (
        f"The most messages to keep, from 1 to 1000. The default is {MESSAGE_LIMIT}. "
        "The subscription ends when it has this number."
    ),
    "payload_chars": (
        f"The most characters in each payload, from 1 to 100000. The default is "
        f"{PAYLOAD_CHARS}. A longer payload ends with {CUT}."
    ),
}


def _refused(text: str) -> ToolResult:
    return ToolResult(data={"error": text}, error=True)


def _user_id(llm_context: LLMContext) -> str | None:
    context = llm_context.context
    return context.user_id if context else None


def _mqtt_loaded(hass: HomeAssistant) -> bool:
    """Return whether the MQTT integration runs with a loaded entry.

    Core registers both commands at the integration's setup, also with no loaded entry,
    and then refuses a subscription (components/mqtt/__init__.py and client.py).
    """
    return "mqtt" in hass.config.components and bool(
        hass.config_entries.async_loaded_entries("mqtt")
    )


def payload_text(payload: Any, mask: Callable[[str], str]) -> str:
    """Return a payload as text after both masks.

    A JSON payload whose key names a credential gets that value masked, and the text is
    then the masked JSON. Each payload then passes core's log mask.
    """
    text = payload if isinstance(payload, str) else json.dumps(payload)
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    if isinstance(parsed, (dict, list)):
        hidden = masked(parsed)
        if hidden != parsed:
            text = json.dumps(hidden, ensure_ascii=False)
    return mask(text)


def _topics(
    topics: list[dict[str, Any]], include: bool, mask: Callable[[str], str]
) -> list[dict[str, Any]]:
    """Return each topic in core's debug info with its message count, and messages."""
    shown: list[dict[str, Any]] = []
    for topic in topics:
        messages = topic.get("messages") or []
        item: dict[str, Any] = {
            "topic": topic.get("topic"),
            "message_count": len(messages),
        }
        if include:
            item["messages"] = [
                {**message, "payload": payload_text(message.get("payload"), mask)}
                for message in messages
            ]
        shown.append(item)
    return shown


def _discovery(data: Any, mask: Callable[[str], str]) -> tuple[Any, Any]:
    """Return the discovery topic and the masked discovery payload in core's data."""
    if not isinstance(data, dict):
        return None, None
    return data.get("topic") or None, masked(data.get("payload") or None, mask)


class GetMqttDebugInfoTool(CheckedTool):
    """Return the MQTT debug info of devices: discovery data and topics."""

    name = f"{TOOL_PREFIX}get_mqtt_debug_info"
    title = "Get MQTT debug info"
    description = (
        "Returns what the UI's MQTT device page shows for each named device, from "
        "core's command mqtt/device/debug_info: each MQTT entity with its discovery "
        "topic, its discovery payload, the topics that it subscribes to and the topics "
        "that it sends to, each with the count of messages that core keeps, and each "
        "MQTT device trigger with its discovery data. With include_messages, each "
        "topic also holds those messages, at most 10, with time, QoS, retain flag and "
        "payload. Values that look like a secret, such as a password or a code, show as "
        "***. The result holds count, the entities before the limit, and limited."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            probatio.Required(
                "device_ids", description=DEBUG_TEXTS["device_ids"]
            ): probatio.All([str], probatio.Length(min=1, max=20)),
            probatio.Optional(
                "include_messages", description=DEBUG_TEXTS["include_messages"]
            ): bool,
            probatio.Optional("limit", description=DEBUG_TEXTS["limit"]): probatio.All(
                int, probatio.Range(min=1, max=500)
            ),
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Send core's command for each device, and return the masked data."""
        if not _mqtt_loaded(hass):
            return _refused(NO_MQTT)
        ids = list(dict.fromkeys(arguments["device_ids"]))
        registry = dr.async_get(hass)
        missing = [item for item in ids if registry.async_get(item) is None]
        if missing:
            return _refused(f"No device has the ID {', '.join(missing)}.")
        try:
            mask = core_log_mask()
        except ImportError as error:
            return _refused(str(internal_refusal("Core's log mask", error)))
        include = arguments.get("include_messages") is True
        devices: list[dict[str, Any]] = []
        entities: list[dict[str, Any]] = []
        triggers: list[dict[str, Any]] = []
        for device_id in ids:
            message = {"type": "mqtt/device/debug_info", "device_id": device_id}
            try:
                info: dict[str, Any] = (
                    await async_send(hass, _user_id(llm_context), message) or {}
                )
            except WriteRefused as error:
                return _refused(str(error))
            device: Any = registry.async_get(device_id)
            found_entities = info.get("entities") or []
            found_triggers = info.get("triggers") or []
            devices.append(
                {
                    "device_id": device_id,
                    "name": device.name_by_user or device.name,
                    "entities": len(found_entities),
                    "triggers": len(found_triggers),
                }
            )
            for entity in found_entities:
                topic, payload = _discovery(entity.get("discovery_data"), mask)
                entities.append(
                    {
                        "device_id": device_id,
                        "entity_id": entity.get("entity_id"),
                        "discovery_topic": topic,
                        "discovery_payload": payload,
                        "subscriptions": _topics(
                            entity.get("subscriptions") or [], include, mask
                        ),
                        "transmitted": _topics(
                            entity.get("transmitted") or [], include, mask
                        ),
                    }
                )
            for trigger in found_triggers:
                topic, payload = _discovery(trigger.get("discovery_data"), mask)
                triggers.append(
                    {
                        "device_id": device_id,
                        "trigger_key": trigger.get("trigger_key"),
                        "discovery_topic": topic,
                        "discovery_payload": payload,
                    }
                )
        limit: int = arguments.get("limit", ENTITY_LIMIT)
        data: dict[str, Any] = {
            "devices": devices,
            "entities": entities[:limit],
            "triggers": triggers,
            "count": len(entities),
            "limited": len(entities) > limit,
        }
        return ToolResult(data=data)


class ReadMqttMessagesTool(CheckedTool):
    """Subscribe to an MQTT topic filter for a time, and return the messages."""

    name = f"{TOOL_PREFIX}read_mqtt_messages"
    title = "Read MQTT messages"
    description = (
        "Subscribes to an MQTT topic filter through core's command mqtt/subscribe, as "
        "the UI's MQTT settings page does to listen to a topic, for at most "
        f"{MAX_SECONDS} seconds, and returns each message that arrives as CSV text with "
        "the columns time, topic, qos, retain and payload. A retained message, which "
        "the broker keeps for a topic, arrives at once with retain True, so a short "
        "read gives each retained message under a filter. The subscription ends at the "
        "time, at the limit, and at each other way that the call ends. Values that look "
        "like a secret show as ***. The result holds count, limited, which is true when "
        "the limit ended the subscription, and cut_payloads."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            probatio.Required("topic", description=MESSAGE_TEXTS["topic"]): str,
            probatio.Optional(
                "seconds", description=MESSAGE_TEXTS["seconds"]
            ): probatio.All(int, probatio.Range(min=1, max=MAX_SECONDS)),
            probatio.Optional("qos", description=MESSAGE_TEXTS["qos"]): probatio.All(
                int, probatio.Range(min=0, max=2)
            ),
            probatio.Optional(
                "retained_only", description=MESSAGE_TEXTS["retained_only"]
            ): bool,
            probatio.Optional(
                "limit", description=MESSAGE_TEXTS["limit"]
            ): probatio.All(int, probatio.Range(min=1, max=1000)),
            probatio.Optional(
                "payload_chars", description=MESSAGE_TEXTS["payload_chars"]
            ): probatio.All(int, probatio.Range(min=1, max=100000)),
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Subscribe for the time, and return the masked messages."""
        if not _mqtt_loaded(hass):
            return _refused(NO_MQTT)
        try:
            mask = core_log_mask()
        except ImportError as error:
            return _refused(str(internal_refusal("Core's log mask", error)))
        limit: int = arguments.get("limit", MESSAGE_LIMIT)
        seconds: int = arguments.get("seconds", SECONDS)
        retained_only = arguments.get("retained_only") is True
        kept: list[tuple[str, dict[str, Any]]] = []

        def take(event: Any) -> bool:
            if isinstance(event, dict) and (event.get("retain") or not retained_only):
                kept.append((datetime.datetime.now(datetime.UTC).isoformat(), event))
            return len(kept) >= limit

        command: dict[str, Any] = {
            "type": "mqtt/subscribe",
            "topic": arguments["topic"],
        }
        if "qos" in arguments:
            command["qos"] = arguments["qos"]
        try:
            stopped = await async_subscription(
                hass, _user_id(llm_context), command, seconds, take
            )
        except WriteRefused as error:
            return _refused(str(error))
        chars: int = arguments.get("payload_chars", PAYLOAD_CHARS)
        cut = 0
        text = io.StringIO()
        writer = csv.writer(text, lineterminator="\n")
        writer.writerow(MESSAGE_COLUMNS)
        for time, event in kept[:limit]:
            payload = payload_text(event.get("payload"), mask)
            if len(payload) > chars:
                payload = payload[:chars] + CUT
                cut += 1
            writer.writerow(
                [
                    time,
                    event.get("topic"),
                    event.get("qos"),
                    event.get("retain"),
                    payload,
                ]
            )
        data: dict[str, Any] = {
            "topic": arguments["topic"],
            "seconds": seconds,
            "count": min(len(kept), limit),
            "limited": stopped,
            "cut_payloads": cut,
            "csv": text.getvalue(),
        }
        return ToolResult(data=data)


def mqtt_tools() -> list[llm.Tool]:
    """Return one instance of each MQTT tool."""
    return [GetMqttDebugInfoTool(), ReadMqttMessagesTool()]
