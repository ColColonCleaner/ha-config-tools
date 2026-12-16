"""A subscription command, sent from inside Home Assistant, against the stand-in.

The stand-in's handlers act as core's subscription commands do: the handler keeps its end
function in the connection's subscriptions, sends a result, and then sends events
(components/mqtt/__init__.py and components/bluetooth/websocket_api.py of 2026.12.2).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
from typing import Any
import unittest

from support import WEBSOCKET_KEY, Hass, Invalid, load

commands = load("commands")
definitions = load("definitions")

COMMAND = "example/subscribe"


class SubscriptionTest(unittest.TestCase):
    """Each way that a subscription ends also ends the subscription in core."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.hass = Hass(Path(temporary.name))
        self.ended: list[int] = []
        self.events: list[Any] = [{"n": 1}, {"n": 2}, {"n": 3}]
        self.refuse: tuple[str, str] | None = None
        self.answer = True
        self.hass.data.setdefault(WEBSOCKET_KEY, {})[COMMAND] = (
            self._handler,
            self._schema,
        )

    def _schema(self, message: dict[str, Any]) -> dict[str, Any]:
        if "bad" in message:
            raise Invalid("extra keys not allowed @ data['bad']")
        return message

    def _handler(self, hass: Any, connection: Any, message: dict[str, Any]) -> None:
        if self.refuse is not None:
            connection.send_error(message["id"], *self.refuse)
            return
        if not self.answer:
            return
        connection.subscriptions[message["id"]] = lambda: self.ended.append(
            message["id"]
        )
        connection.send_result(message["id"])
        loop = asyncio.get_running_loop()
        for index, event in enumerate(self.events):
            loop.call_later(
                0.01 * (index + 1),
                connection.send_message,
                {"id": message["id"], "type": "event", "event": event},
            )

    def subscribe(self, seconds: float, take: Any, **command: Any) -> Any:
        return asyncio.run(
            commands.async_subscription(
                self.hass, "user-1", {"type": COMMAND, **command}, seconds, take
            )
        )

    def test_time_ends_the_subscription(self) -> None:
        got: list[Any] = []
        stopped = self.subscribe(0.2, lambda event: got.append(event) or False)
        self.assertFalse(stopped)
        self.assertEqual(got, self.events)
        self.assertEqual(self.ended, [1])
        self.assertTrue(self.hass.connections[0].closed)

    def test_take_ends_the_subscription_early(self) -> None:
        got: list[Any] = []

        def take(event: Any) -> bool:
            got.append(event)
            return len(got) >= 2

        stopped = self.subscribe(5, take)
        self.assertTrue(stopped)
        self.assertEqual(got, self.events[:2])
        self.assertEqual(self.ended, [1])

    def test_error_answer_refuses_and_closes(self) -> None:
        self.refuse = ("unauthorized", "Unauthorized")
        with self.assertRaises(definitions.WriteRefused) as caught:
            self.subscribe(0.2, lambda event: False)
        self.assertIn(COMMAND, str(caught.exception))
        self.assertIn("Unauthorized", str(caught.exception))
        self.assertTrue(self.hass.connections[0].closed)

    def test_schema_fault_refuses(self) -> None:
        with self.assertRaises(definitions.WriteRefused):
            self.subscribe(0.2, lambda event: False, bad=1)

    def test_no_answer_refuses_and_closes(self) -> None:
        self.answer = False
        commands.SUBSCRIBE_TIMEOUT = 0.05
        self.addCleanup(setattr, commands, "SUBSCRIBE_TIMEOUT", 10)
        with self.assertRaises(definitions.WriteRefused) as caught:
            self.subscribe(0.2, lambda event: False)
        self.assertIn("0.05 seconds", str(caught.exception))
        self.assertTrue(self.hass.connections[0].closed)

    def test_a_cancel_ends_the_subscription(self) -> None:
        async def cancelled() -> None:
            task = asyncio.ensure_future(
                commands.async_subscription(
                    self.hass, "user-1", {"type": COMMAND}, 5, lambda event: False
                )
            )
            await asyncio.sleep(0.05)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        asyncio.run(cancelled())
        self.assertEqual(self.ended, [1])
        self.assertTrue(self.hass.connections[0].closed)

    def test_a_fault_in_take_ends_the_subscription_and_raises(self) -> None:
        def take(event: Any) -> bool:
            raise ValueError("example fault")

        with self.assertRaises(ValueError):
            self.subscribe(5, take)
        self.assertEqual(self.ended, [1])

    def test_no_user_refuses(self) -> None:
        with self.assertRaises(definitions.WriteRefused):
            asyncio.run(
                commands.async_subscription(
                    self.hass, None, {"type": COMMAND}, 0.1, lambda event: False
                )
            )


if __name__ == "__main__":
    unittest.main()
