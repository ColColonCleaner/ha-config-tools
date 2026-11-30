"""The client of the integration tests: an administrator of a test instance of Home Assistant.

The tests speak to the instance as an MCP client does: one JSON-RPC request in each HTTP POST
to the endpoint of the tool set "Home Assistant". They also use the endpoints of the UI's
editors, to make their test items and to read what Home Assistant holds.

Two environment variables name the instance. CONTRIBUTING.md says how to set them.

CONFIG_TOOLS_TEST_URL
    The base URL of a test instance, such as "http://127.0.0.1:8123". The tests make and
    delete items there, so it must not be an instance that a home depends on.
CONFIG_TOOLS_TEST_TOKEN
    A long-lived access token of an administrator of that instance.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
import time
from typing import Any
import urllib.error
import urllib.request

URL_VARIABLE = "CONFIG_TOOLS_TEST_URL"
TOKEN_VARIABLE = "CONFIG_TOOLS_TEST_TOKEN"
DOMAIN = "config_tools"
TITLE = "Config Tools"
MCP_ENDPOINT = "/api/mcp/homeassistant"
MCP_ACCEPT = "application/json, text/event-stream"
REQUEST_TIMEOUT = 60


@dataclass(frozen=True, slots=True)
class ToolReply:
    """What a tool call returned.

    `error` is the tool's own verdict. `protocol_error` is set when the MCP server
    refused the call before the tool ran, such as for a missing argument.
    """

    error: bool
    data: Any
    protocol_error: Any = None


class Instance:
    """One test instance, with the token of an administrator."""

    def __init__(self, url: str, token: str) -> None:
        self.url = url.rstrip("/")
        self._token = token
        self._request_id = 0

    def request(
        self, method: str, path: str, body: Any = None, accept: str = "application/json"
    ) -> tuple[int, Any]:
        """Send one request, and return the status and the JSON of the answer.

        An answer with an error status returns its status and the start of its text.
        """
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(self.url + path, data=data, method=method)
        request.add_header("Authorization", "Bearer " + self._token)
        request.add_header("Accept", accept)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                text = response.read().decode("utf-8")
                return response.status, (json.loads(text) if text else None)
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode("utf-8", "replace")[:300]

    def wait_until_running(self, timeout: float = 240) -> str:
        """Wait until Home Assistant runs, and return its version.

        After a restart, the instance refuses a connection for some seconds, and then
        answers with another state until each integration is set up.
        """
        end = time.monotonic() + timeout
        last: Any = None
        while time.monotonic() < end:
            try:
                status, config = self.request("GET", "/api/config")
                if status == 200 and config.get("state") == "RUNNING":
                    return str(config["version"])
                last = (status, config.get("state") if status == 200 else config)
            except OSError as error:
                last = type(error).__name__
            time.sleep(2)
        raise RuntimeError(f"Home Assistant did not run after {timeout} s: {last}")

    def entries(self, domain: str) -> list[dict[str, Any]]:
        """Return the config entries of one integration."""
        status, entries = self.request("GET", "/api/config/config_entries/entry")
        if status != 200:
            raise RuntimeError(f"The list of config entries gave {status}: {entries}")
        return [entry for entry in entries if entry.get("domain") == domain]

    def set_up_integration(self) -> dict[str, Any]:
        """Return the config entry of this integration, and make it when none exists."""
        found = self.entries(DOMAIN)
        if not found:
            status, flow = self.request(
                "POST", "/api/config/config_entries/flow", {"handler": DOMAIN}
            )
            if status != 200 or flow.get("type") != "form":
                raise RuntimeError(f"The config flow did not start: {status} {flow}")
            status, made = self.request(
                "POST", f"/api/config/config_entries/flow/{flow['flow_id']}", {}
            )
            if status != 200 or made.get("type") != "create_entry":
                raise RuntimeError(f"The config flow made no entry: {status} {made}")
            found = self.entries(DOMAIN)
        if len(found) != 1:
            raise RuntimeError(f"The instance holds {len(found)} entries of {DOMAIN}")
        return found[0]

    def mcp(
        self, method: str, params: dict[str, Any], endpoint: str = MCP_ENDPOINT
    ) -> Any:
        """Send one JSON-RPC request to an MCP endpoint, and return the whole reply."""
        self._request_id += 1
        message = {
            "jsonrpc": "2.0",
            "id": self._request_id,
            "method": method,
            "params": params,
        }
        status, reply = self.request("POST", endpoint, message, MCP_ACCEPT)
        if status != 200 or not isinstance(reply, dict):
            raise RuntimeError(f"{method} on {endpoint} gave {status}: {reply}")
        return reply

    def tools(self, endpoint: str = MCP_ENDPOINT) -> dict[str, dict[str, Any]]:
        """Return the tools of an MCP endpoint, by their names."""
        listed = self.mcp("tools/list", {}, endpoint)["result"]["tools"]
        return {tool["name"]: tool for tool in listed}

    def call_tool(self, name: str, arguments: dict[str, Any]) -> ToolReply:
        """Call one tool of the tool set "Home Assistant"."""
        reply = self.mcp("tools/call", {"name": name, "arguments": arguments})
        if "error" in reply:
            return ToolReply(error=True, data=None, protocol_error=reply["error"])
        result = reply["result"]
        texts = [
            part["text"]
            for part in result.get("content", [])
            if part.get("type") == "text"
        ]
        data = json.loads(texts[0]) if texts else None
        return ToolReply(error=bool(result.get("isError")), data=data)

    def entity_of(self, kind: str, key: str, present: bool = True) -> str | None:
        """Wait until Home Assistant holds an entity for the item, or none.

        Return the entity ID of the item, or None when no entity holds it. The state
        of an automation and of a scene names the item's ID in an attribute. A script
        has no such attribute, and its entity is `script.` and its object ID. The wait
        ends after 20 s with an error.
        """
        found: str | None = None
        for _attempt in range(40):
            status, states = self.request("GET", "/api/states")
            if status != 200:
                raise RuntimeError(f"The list of states gave {status}: {states}")
            found = next(
                (
                    state["entity_id"]
                    for state in states
                    if state["entity_id"].startswith(f"{kind}.")
                    and (
                        state["entity_id"] == f"script.{key}"
                        if kind == "script"
                        else state["attributes"].get("id") == key
                    )
                ),
                None,
            )
            if (found is not None) == present:
                return found
            time.sleep(0.5)
        raise RuntimeError(
            f"After 20 s, the {kind} {key!r} has the entity {found!r}, and the "
            f"test waits for {'an' if present else 'no'} entity."
        )

    def automation_entity(self, key: str, present: bool = True) -> str | None:
        """Wait until Home Assistant holds an entity for the automation, or none."""
        return self.entity_of("automation", key, present)

    def editor(self, kind: str, key: str) -> str:
        """Return the path of the endpoint of the UI's editor for one item."""
        return f"/api/config/{kind}/config/{key}"

    def delete_if_present(self, kind: str, key: str) -> None:
        """Delete a test item through the endpoint of the UI's editor."""
        status, _body = self.request("GET", self.editor(kind, key))
        if status == 200:
            self.request("DELETE", self.editor(kind, key))

    def delete_automation_if_present(self, key: str) -> None:
        """Delete a test automation through the endpoint of the UI's editor."""
        self.delete_if_present("automation", key)


def from_environment() -> Instance:
    """Return the test instance that the environment names.

    A missing variable is an error and no skipped test: a run with no test instance
    must not look like a run that passed.
    """
    missing = [
        name for name in (URL_VARIABLE, TOKEN_VARIABLE) if not os.environ.get(name)
    ]
    if missing:
        raise RuntimeError(
            f"The integration tests need a test instance: set {' and '.join(missing)}."
        )
    return Instance(os.environ[URL_VARIABLE], os.environ[TOKEN_VARIABLE])
