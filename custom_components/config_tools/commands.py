"""One command of the WebSocket API of Home Assistant, sent from inside Home Assistant.

Some functions of the UI have no other interface than a command of the WebSocket API,
such as the helpers of a storage collection. This module gives such a command to Home
Assistant as its WebSocket server gives it the message of a browser: through an object
of ActiveConnection for one user, and its method async_handle. Home Assistant then
validates the command with its own schema, checks the rights of the user, and runs the
code of the UI.

The developer documents of Home Assistant describe the WebSocket API for a client
outside Home Assistant, and no call of it from an integration. So this module follows
two files of core, components/websocket_api/connection.py and http.py, and the
integration tests prove each command that the integration sends on a real instance.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
from typing import Any

from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.http import WebSocketAdapter
from homeassistant.core import HomeAssistant

from .definitions import WriteRefused

_LOGGER = logging.getLogger(__name__)
# How long a call waits for the result of its command, in seconds.
TIMEOUT = 30
# The ID of the one message of a connection.
MESSAGE_ID = 1


class CommandError(Exception):
    """Home Assistant answered a command with an error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def command_schema(hass: HomeAssistant, command_type: str) -> Any | None:
    """Return the schema that Home Assistant validates a command with, or None.

    None stands for a command that no loaded integration registered.
    """
    registered = hass.data.get(websocket_api.DOMAIN, {}).get(command_type)
    return None if registered is None else registered[1]


async def async_command(
    hass: HomeAssistant, user_id: str | None, command: dict[str, Any]
) -> Any:
    """Send one command as the user, and return its result.

    An error answer of Home Assistant raises CommandError.
    """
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

    # A new connection names itself as the current connection of its context. A copy
    # of the context keeps that out of the context of this call.
    context = contextvars.copy_context()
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
    try:
        answer = await asyncio.wait_for(reply, TIMEOUT)
    except TimeoutError as error:
        raise CommandError(
            "timeout", f"Home Assistant gave no result in {TIMEOUT} seconds."
        ) from error
    finally:
        context.run(connection.async_handle_close)
    if not answer.get("success"):
        fault = answer.get("error") or {}
        raise CommandError(str(fault.get("code")), str(fault.get("message")))
    return answer.get("result")
