"""The test client itself, with no test instance (finding D17).

The client carries the test instance's admin token, so its HTTP requests use no proxy,
as its WebSocket connection does. A tool fault that the MCP server turns into text is a
tool reply and no JSON error.
"""

from __future__ import annotations

import os
from typing import Any
import unittest
from unittest import mock
import urllib.request

from client import Instance

TOOL = "config_tools__save_automation"


class ClientTest(unittest.TestCase):
    """Client behavior that needs no instance."""

    def setUp(self) -> None:
        self.instance = Instance("http://127.0.0.1:1", "a-test-value")

    def test_http_requests_use_no_proxy(self) -> None:
        # urlopen reads each proxy variable in the environment, and the request holds
        # the admin token. A default opener is the control.
        def proxies(opener: Any) -> list[Any]:
            return [
                handler.proxies
                for handler in opener.handlers
                if isinstance(handler, urllib.request.ProxyHandler) and handler.proxies
            ]

        with mock.patch.dict(os.environ, {"HTTP_PROXY": "http://proxy.invalid:1"}):
            default = urllib.request.build_opener()
            instance = Instance("http://127.0.0.1:1", "a-test-value")
        self.assertEqual(proxies(default), [{"http": "http://proxy.invalid:1"}])
        self.assertEqual(proxies(instance._opener), [])

    def test_tool_fault_as_text_is_an_error_reply(self) -> None:
        # The MCP server answers a HomeAssistantError from a tool with the text
        # "Error calling tool: ..." (components/mcp_server/server.py).
        reply: dict[str, Any] = {
            "result": {
                "isError": True,
                "content": [{"type": "text", "text": "Error calling tool: no file"}],
            }
        }
        with mock.patch.object(self.instance, "mcp", return_value=reply):
            answer = self.instance.call_tool(TOOL, {})
        self.assertTrue(answer.error)
        self.assertEqual(answer.data, {"error": "Error calling tool: no file"})


if __name__ == "__main__":
    unittest.main()
