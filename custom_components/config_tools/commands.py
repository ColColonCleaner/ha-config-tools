"""One Home Assistant WebSocket API command, sent from inside Home Assistant.

Some UI functions have no interface other than a WebSocket API command, such as a
storage collection's helpers. This module gives such a command to Home Assistant as its
WebSocket server gives it a browser's message: through an ActiveConnection object for
one user, and its method async_handle. Home Assistant then validates the command with
its own schema, checks the user's rights, and runs the UI's code.

The developer documents of Home Assistant describe the WebSocket API for a client
outside Home Assistant, and no call of it from an integration. So this module follows
two files of core, components/websocket_api/connection.py and http.py, and the
integration tests prove each command that the integration sends on a real instance.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextvars
import json
import logging
from typing import Any

from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.http import WebSocketAdapter
from homeassistant.core import HomeAssistant

from .core_internals import INTERNAL_FAULTS, internal_refusal
from .definitions import WriteRefused
from .records import remove_record

_LOGGER = logging.getLogger(__name__)
# How long a call waits for the result of its command, in seconds.
TIMEOUT = 30
# How long a subscription waits for core's result before its events, in seconds. With
# a subscription of at most 30 seconds, a call stays below the 60 seconds that Home
# Assistant gives one MCP request.
SUBSCRIBE_TIMEOUT = 10
# The ID for a connection's one message.
MESSAGE_ID = 1
# The error codes that Home Assistant sends before a command changes anything: the
# schema check, the rights check of require_admin, an unknown ID and an unknown command
# (helpers/collection.py, components/websocket_api/decorators.py). After another
# error, such as the tool's own timeout, core's handler can still make the change
# (finding C3).
NO_CHANGE_CODES = frozenset(
    {"invalid_format", "unauthorized", "not_found", "unknown_command"}
)


class CommandError(Exception):
    """Home Assistant answered a command with an error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def command_schema(hass: HomeAssistant, command_type: str) -> Any | None:
    """Return the schema that Home Assistant validates a command with, or None.

    None stands for a command that no loaded integration registered. Core keeps each
    command as (handler, schema), and types the schema as a schema or False
    (components/websocket_api/connection.py).
    """
    try:
        registered = hass.data.get(websocket_api.DOMAIN, {}).get(command_type)
        if registered is None:
            return None
        schema = registered[1]
        if not callable(schema):
            raise TypeError(f"the command {command_type} has no schema: {schema!r}")
    except INTERNAL_FAULTS as error:
        raise internal_refusal("The WebSocket API's handler table", error) from error
    return schema


async def async_command(
    hass: HomeAssistant,
    user_id: str | None,
    command: dict[str, Any],
    timeout: float | None = None,
) -> Any:
    """Send one command as the user, and return its result.

    An error answer of Home Assistant raises CommandError, and so does no answer in
    `timeout` seconds, with the code "timeout". With no `timeout`, the call waits
    TIMEOUT seconds.
    """
    wait = TIMEOUT if timeout is None else timeout
    user = await hass.auth.async_get_user(user_id) if user_id else None
    if user is None:
        raise WriteRefused(
            "This call names no user of Home Assistant, and the command needs one."
        )
    reply: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()

    def receive(message: bytes | str | dict[str, Any]) -> None:
        """Take a message that the connection sends, and keep the result message."""
        decoded = message if isinstance(message, dict) else json.loads(message)
        if (
            decoded.get("id") == MESSAGE_ID
            and decoded.get("type") == "result"
            and not reply.done()
        ):
            reply.set_result(decoded)

    # A new connection names itself as its context's current connection. A context copy
    # keeps that out of this call's context.
    context = contextvars.copy_context()
    try:
        connection = context.run(
            websocket_api.ActiveConnection,
            WebSocketAdapter(_LOGGER, {"connid": f"config_tools-{id(reply)}"}),
            hass,
            receive,
            user,
            None,
            None,
        )
        context.run(connection.async_handle, {"id": MESSAGE_ID, **command})
    except INTERNAL_FAULTS as error:
        # The connection catches each fault of a handler itself and answers with it,
        # so a fault here comes from the connection class (finding C2).
        raise internal_refusal("The WebSocket API's connection class", error) from error
    try:
        answer = await asyncio.wait_for(reply, wait)
    except TimeoutError as error:
        raise CommandError(
            "timeout", f"Home Assistant gave no result in {wait:g} seconds."
        ) from error
    finally:
        try:
            context.run(connection.async_handle_close)
        except INTERNAL_FAULTS as error:
            # The answer, or its absence, already decides the result.
            _LOGGER.warning("The command's connection did not close: %r", error)
    if not answer.get("success"):
        fault = answer.get("error") or {}
        raise CommandError(str(fault.get("code")), str(fault.get("message")))
    return answer.get("result")


async def async_subscription(
    hass: HomeAssistant,
    user_id: str | None,
    command: dict[str, Any],
    seconds: float,
    take: Callable[[Any], bool],
) -> bool:
    """Send one subscription command as the user, and give each event to `take`.

    The subscription runs until `seconds` pass after core's result, or until `take`
    returns True for an event. The return value says whether `take` ended it. Each way
    out of this call closes the connection, also an error, a fault of `take` and a
    cancel. Core's close ends each subscription that the connection holds
    (`async_handle_close` in components/websocket_api/connection.py). An error answer,
    or no result in SUBSCRIBE_TIMEOUT seconds, raises WriteRefused with the command's
    type.
    """
    user = await hass.auth.async_get_user(user_id) if user_id else None
    if user is None:
        raise WriteRefused(
            "This call names no user of Home Assistant, and the command needs one."
        )
    loop = asyncio.get_running_loop()
    reply: asyncio.Future[dict[str, Any]] = loop.create_future()
    ended: asyncio.Future[bool] = loop.create_future()

    def receive(message: bytes | str | dict[str, Any]) -> None:
        """Keep the result message, and give each event message to `take`."""
        decoded = message if isinstance(message, dict) else json.loads(message)
        if decoded.get("id") != MESSAGE_ID:
            return
        if decoded.get("type") == "result":
            if not reply.done():
                reply.set_result(decoded)
            return
        if decoded.get("type") != "event" or ended.done():
            return
        try:
            if take(decoded.get("event")):
                ended.set_result(True)
        except Exception as error:  # noqa: BLE001
            # The fault reaches the caller through the wait below, and not core's
            # callback that sent the event.
            ended.set_exception(error)

    context = contextvars.copy_context()
    try:
        connection = context.run(
            websocket_api.ActiveConnection,
            WebSocketAdapter(_LOGGER, {"connid": f"config_tools-{id(reply)}"}),
            hass,
            receive,
            user,
            None,
            None,
        )
        context.run(connection.async_handle, {"id": MESSAGE_ID, **command})
    except INTERNAL_FAULTS as error:
        raise internal_refusal("The WebSocket API's connection class", error) from error
    try:
        try:
            answer = await asyncio.wait_for(reply, SUBSCRIBE_TIMEOUT)
        except TimeoutError as error:
            raise WriteRefused(
                f"Home Assistant gave no result for the command {command['type']} in "
                f"{SUBSCRIBE_TIMEOUT:g} seconds."
            ) from error
        if not answer.get("success"):
            fault = answer.get("error") or {}
            raise WriteRefused(
                f"Home Assistant refused the command {command['type']}: "
                f"{fault.get('message')}"
            ) from CommandError(str(fault.get("code")), str(fault.get("message")))
        try:
            return await asyncio.wait_for(asyncio.shield(ended), seconds)
        except TimeoutError:
            return False
    finally:
        try:
            context.run(connection.async_handle_close)
        except INTERNAL_FAULTS as error:
            _LOGGER.warning("The subscription's connection did not close: %r", error)
        if not ended.done():
            ended.cancel()


async def async_send(
    hass: HomeAssistant,
    user_id: str | None,
    message: dict[str, Any],
    timeout: float | None = None,
) -> Any:
    """Send one command, and turn an error answer into a refusal with its text."""
    try:
        return await async_command(hass, user_id, message, timeout)
    except CommandError as error:
        raise WriteRefused(
            f"Home Assistant refused the command {message['type']}: {error}"
        ) from error


async def async_change(
    hass: HomeAssistant,
    user_id: str | None,
    message: dict[str, Any],
    record_path: str,
    still: str,
) -> Any:
    """Send a command that changes something, after its record.

    An error that proves no change removes the record. After another error the change
    can still happen, so the record stays, and the refusal says so with `still`: the
    sentence that tells the caller how to see the item's state.
    """
    try:
        return await async_send(hass, user_id, message)
    except WriteRefused as error:
        cause = error.__cause__
        if isinstance(cause, CommandError) and cause.code in NO_CHANGE_CODES:
            await hass.async_add_executor_job(remove_record, record_path)
            raise
        raise WriteRefused(
            f"The command {message['type']} ended with no clear result: {error} "
            f"{still} The record stays at {record_path}."
        ) from error
