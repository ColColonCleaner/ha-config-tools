"""The integration tests' client: an administrator on a Home Assistant test instance.

The tests speak to the instance as an MCP client does: one JSON-RPC request in each HTTP POST
to the endpoint for the tool set "Home Assistant". They also use the UI editors' endpoints,
to make their test items and to read what Home Assistant holds.

Two environment variables name the instance, and a third one gives the tests a way to
its YAML files. CONTRIBUTING.md says how to set them.

CONFIG_TOOLS_TEST_URL
    The base URL of a test instance, such as "http://127.0.0.1:8123". The tests make and
    delete items there, so it must not be an instance that a home depends on.
CONFIG_TOOLS_TEST_TOKEN
    A long-lived access token of an administrator of that instance.
CONFIG_TOOLS_TEST_PACKAGE
    A command that changes a YAML package on the test instance, with no restart of Home
    Assistant. The tests add `<name> <file>` to it, to put a YAML file as the package
    `<name>`, or `--remove <name>`, to remove that package.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shlex
import subprocess
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

from websockets.sync.client import connect

URL_VARIABLE = "CONFIG_TOOLS_TEST_URL"
TOKEN_VARIABLE = "CONFIG_TOOLS_TEST_TOKEN"
PACKAGE_VARIABLE = "CONFIG_TOOLS_TEST_PACKAGE"
PACKAGE_TIMEOUT = 600
DOMAIN = "config_tools"
TITLE = "Config Tools"
MCP_ENDPOINT = "/api/mcp/homeassistant"
MCP_ACCEPT = "application/json, text/event-stream"
WEBSOCKET_PATH = "/api/websocket"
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
        # urlopen reads each proxy variable in the environment, and each request holds
        # the admin token, so the opener uses no proxy, as the WebSocket connection
        # does (finding D17).
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(
        self, method: str, path: str, body: Any = None, accept: str = "application/json"
    ) -> tuple[int, Any]:
        """Send one request, and return the status and the answer's JSON.

        An answer with an error status returns its status and the start of its text.
        """
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(self.url + path, data=data, method=method)
        request.add_header("Authorization", "Bearer " + self._token)
        request.add_header("Accept", accept)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with self._opener.open(request, timeout=REQUEST_TIMEOUT) as response:
                text = response.read().decode("utf-8")
                return response.status, (json.loads(text) if text else None)
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode("utf-8", "replace")[:300]

    def temperature_unit(self) -> str:
        """Return the unit in which the instance shows a temperature, °C or °F.

        An instance with US customary units shows each temperature in °F, by the
        `unit_system` that `/api/config` gives (developer documents, api/rest.md).
        """
        status, config = self.request("GET", "/api/config")
        if status != 200:
            raise RuntimeError(f"The config read gave {status}: {config}")
        unit: str = config["unit_system"]["temperature"]
        return unit

    def shown_temperature(self, celsius: float) -> str:
        """Return the state text that the instance shows for a temperature in °C."""
        if self.temperature_unit() == "°C":
            return str(celsius)
        return str(round(celsius * 9 / 5 + 32, 1))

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

    def make_template_sensor(self, name: str, state: str) -> str:
        """Make a template sensor helper, as the UI's helper form does.

        Return the entry ID of its config entry.
        """
        flow_path = "/api/config/config_entries/flow"
        status, menu = self.request("POST", flow_path, {"handler": "template"})
        if status != 200 or menu.get("type") != "menu":
            raise RuntimeError(f"The template flow did not start: {status} {menu}")
        step_path = f"{flow_path}/{menu['flow_id']}"
        status, form = self.request("POST", step_path, {"next_step_id": "sensor"})
        if status != 200 or form.get("type") != "form":
            raise RuntimeError(f"The template flow gave no form: {status} {form}")
        status, made = self.request("POST", step_path, {"name": name, "state": state})
        if status != 200 or made.get("type") != "create_entry":
            raise RuntimeError(f"The template flow made no entry: {status} {made}")
        entry_id: str = made["result"]["entry_id"]
        return entry_id

    def delete_entry(self, entry_id: str) -> None:
        """Delete one config entry, as the UI does for a helper."""
        status, body = self.request(
            "DELETE", f"/api/config/config_entries/entry/{entry_id}"
        )
        if status != 200:
            raise RuntimeError(f"Deleting the entry {entry_id} gave {status}: {body}")

    def state(self, entity_id: str) -> dict[str, Any] | None:
        """Return the state of an entity with its attributes, or None for no state."""
        status, state = self.request("GET", f"/api/states/{entity_id}")
        if status == 404:
            return None
        if status != 200:
            raise RuntimeError(f"The state of {entity_id} gave {status}: {state}")
        found: dict[str, Any] = state
        return found

    def wait_for_state(
        self, entity_id: str, present: bool = True
    ) -> dict[str, Any] | None:
        """Wait until an entity has a state, or none, and return the state.

        The wait ends after 20 s with an error.
        """
        for _attempt in range(40):
            state = self.state(entity_id)
            if (state is not None) == present:
                return state
            time.sleep(0.5)
        raise RuntimeError(
            f"After 20 s, {entity_id} has {'no' if present else 'a'} state, and the "
            f"test waits for {'a' if present else 'no'} state."
        )

    def registry_entities(self) -> list[dict[str, Any]]:
        """Return each entity registry entry, as the UI reads the list."""
        (reply,) = self.websocket({"type": "config/entity_registry/list"})
        if not reply["success"]:
            raise RuntimeError(f"The registry list failed: {reply['error']}")
        entries: list[dict[str, Any]] = reply["result"]
        return entries

    def update_registry(self, entity_id: str, **changes: Any) -> None:
        """Change a registry entry's settings, as the UI's entity dialog does."""
        (reply,) = self.websocket(
            {
                "type": "config/entity_registry/update",
                "entity_id": entity_id,
                **changes,
            }
        )
        if not reply["success"]:
            raise RuntimeError(
                f"The registry update of {entity_id} failed: {reply['error']}"
            )

    def registry_entry(self, entity_id: str) -> dict[str, Any]:
        """Return one entity registry entry with its settings, as the UI reads it."""
        (reply,) = self.websocket(
            {"type": "config/entity_registry/get", "entity_id": entity_id}
        )
        if not reply["success"]:
            raise RuntimeError(
                f"The registry entry of {entity_id} failed: {reply['error']}"
            )
        entry: dict[str, Any] = reply["result"]
        return entry

    def categories(self, scope: str) -> list[dict[str, Any]]:
        """Return one scope's categories, as a UI page reads them."""
        (reply,) = self.websocket(
            {"type": "config/category_registry/list", "scope": scope}
        )
        if not reply["success"]:
            raise RuntimeError(f"The category list failed: {reply['error']}")
        listed: list[dict[str, Any]] = reply["result"]
        return listed

    def make_category(self, scope: str, name: str) -> str:
        """Make a category, as a UI page does, and return its ID."""
        (reply,) = self.websocket(
            {"type": "config/category_registry/create", "scope": scope, "name": name}
        )
        if not reply["success"]:
            raise RuntimeError(f"The category {name} was not made: {reply['error']}")
        category_id: str = reply["result"]["category_id"]
        return category_id

    def delete_category(self, scope: str, category_id: str) -> None:
        """Delete a category, as a UI page does."""
        self.websocket(
            {
                "type": "config/category_registry/delete",
                "scope": scope,
                "category_id": category_id,
            }
        )

    def storage_helpers(self, kind: str) -> list[dict[str, Any]]:
        """Return one kind's storage helpers, as the UI's helpers page does."""
        (reply,) = self.websocket({"type": f"{kind}/list"})
        if not reply["success"]:
            raise RuntimeError(f"The list of {kind} helpers failed: {reply['error']}")
        listed: list[dict[str, Any]] = reply["result"]
        return listed

    def change_storage_helper(
        self, kind: str, action: str, helper_id: str, **fields: Any
    ) -> None:
        """Update or delete one storage helper, as the UI's helpers page does."""
        (reply,) = self.websocket(
            {"type": f"{kind}/{action}", f"{kind}_id": helper_id, **fields}
        )
        if not reply["success"]:
            raise RuntimeError(
                f"The {kind} helper {helper_id}'s {action} failed: {reply['error']}"
            )

    def exposed_entities(self) -> dict[str, dict[str, bool]]:
        """Return each exposed entity with its assistants, as the UI reads the list."""
        (reply,) = self.websocket({"type": "homeassistant/expose_entity/list"})
        if not reply["success"]:
            raise RuntimeError(f"The exposure list failed: {reply['error']}")
        exposed: dict[str, dict[str, bool]] = reply["result"]["exposed_entities"]
        return exposed

    def expose(self, assistant: str, entity_id: str, should_expose: bool) -> None:
        """Set one entity's exposure, as the voice assistants page does."""
        (reply,) = self.websocket(
            {
                "type": "homeassistant/expose_entity",
                "assistants": [assistant],
                "entity_ids": [entity_id],
                "should_expose": should_expose,
            }
        )
        if not reply["success"]:
            raise RuntimeError(f"The exposure of {entity_id} failed: {reply['error']}")

    def remove_registry_entry(self, entity_id: str) -> None:
        """Remove a registry entry, as the UI's entity dialog does."""
        (reply,) = self.websocket(
            {"type": "config/entity_registry/remove", "entity_id": entity_id}
        )
        if not reply["success"]:
            raise RuntimeError(
                f"The registry removal of {entity_id} failed: {reply['error']}"
            )

    def set_state(
        self, entity_id: str, state: str, attributes: dict[str, Any] | None = None
    ) -> None:
        """Write the state of an entity ID that no integration holds."""
        status, body = self.request(
            "POST",
            f"/api/states/{entity_id}",
            {"state": state, "attributes": attributes or {}},
        )
        if status not in (200, 201):
            raise RuntimeError(f"The write of {entity_id} gave {status}: {body}")

    def delete_state(self, entity_id: str) -> None:
        """Remove a state that `set_state` wrote. No state is no fault."""
        status, body = self.request("DELETE", f"/api/states/{entity_id}")
        if status not in (200, 404):
            raise RuntimeError(f"The delete of {entity_id} gave {status}: {body}")

    def reload_yaml(self, *domains: str) -> None:
        """Reload each domain's YAML configuration, as the UI's YAML page does."""
        for domain in domains:
            status, body = self.request("POST", f"/api/services/{domain}/reload", {})
            if status != 200:
                raise RuntimeError(f"The reload of {domain} gave {status}: {body}")

    def history(self, entity_id: str, start: str) -> list[dict[str, Any]]:
        """Return the recorded states of one entity ID from a time on, oldest first.

        `start` is a time in ISO 8601 format with its offset.
        """
        query = urllib.parse.urlencode({"filter_entity_id": entity_id})
        status, body = self.request(
            "GET", f"/api/history/period/{urllib.parse.quote(start)}?{query}"
        )
        if status != 200:
            raise RuntimeError(f"The history of {entity_id} gave {status}: {body}")
        states: list[dict[str, Any]] = body[0] if body else []
        return states

    def now(self) -> str:
        """Return the instance's clock as an ISO 8601 time with its offset.

        A test that reads the instance's history takes its start time from this
        clock, because the test machine's clock can differ from the instance's
        clock. The template endpoint answers with the rendered text (developer
        documents, api/rest.md), and `to_json` makes that text one JSON string.
        """
        status, body = self.request(
            "POST",
            "/api/template",
            {"template": "{{ utcnow().isoformat() | to_json }}"},
        )
        if status != 200 or not isinstance(body, str):
            raise RuntimeError(f"The clock read gave {status}: {body}")
        return body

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
        """Call one tool in the tool set "Home Assistant"."""
        reply = self.mcp("tools/call", {"name": name, "arguments": arguments})
        if "error" in reply:
            return ToolReply(error=True, data=None, protocol_error=reply["error"])
        result = reply["result"]
        texts = [
            part["text"]
            for part in result.get("content", [])
            if part.get("type") == "text"
        ]
        if not texts:
            return ToolReply(error=bool(result.get("isError")), data=None)
        try:
            data = json.loads(texts[0])
        except ValueError:
            # The MCP server gives a HomeAssistantError from a tool as the text
            # "Error calling tool: ..." (components/mcp_server/server.py, finding D17).
            return ToolReply(error=True, data={"error": texts[0]})
        return ToolReply(error=bool(result.get("isError")), data=data)

    def entity_of(self, kind: str, key: str, present: bool = True) -> str | None:
        """Wait until Home Assistant holds an entity for the item, or none.

        Return the item's entity ID, or None when no entity holds it. An automation's
        state and a scene's state name the item's ID in an attribute. A script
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
        """Return the UI editor's endpoint path for one item."""
        return f"/api/config/{kind}/config/{key}"

    def delete_if_present(self, kind: str, key: str) -> None:
        """Delete a test item through the UI editor's endpoint."""
        status, _body = self.request("GET", self.editor(kind, key))
        if status == 200:
            self.request("DELETE", self.editor(kind, key))

    def delete_automation_if_present(self, key: str) -> None:
        """Delete a test automation through the UI editor's endpoint."""
        self.delete_if_present("automation", key)

    def websocket(self, *commands: dict[str, Any]) -> list[dict[str, Any]]:
        """Send commands over the WebSocket API of Home Assistant, as the UI does.

        One connection logs in with the token and sends the commands in their order.
        The result is the reply of each command, with `success`, and with `result` or
        `error`. The dashboards have no other interface than this one. The connection
        uses no proxy, and it has no limit for the size of a reply, because the
        configuration of a dashboard can be large.
        """
        uri = "ws" + self.url.removeprefix("http") + WEBSOCKET_PATH
        replies: list[dict[str, Any]] = []
        with connect(
            uri, proxy=None, max_size=None, open_timeout=REQUEST_TIMEOUT
        ) as socket:
            first = json.loads(socket.recv(REQUEST_TIMEOUT))
            if first.get("type") != "auth_required":
                raise RuntimeError(
                    f"The WebSocket API started with {first.get('type')}"
                )
            socket.send(json.dumps({"type": "auth", "access_token": self._token}))
            answer = json.loads(socket.recv(REQUEST_TIMEOUT))
            if answer.get("type") != "auth_ok":
                raise RuntimeError(f"The WebSocket login gave {answer.get('type')}")
            for number, command in enumerate(commands, start=1):
                socket.send(json.dumps({"id": number, **command}))
                reply = json.loads(socket.recv(REQUEST_TIMEOUT))
                while reply.get("id") != number or reply.get("type") != "result":
                    reply = json.loads(socket.recv(REQUEST_TIMEOUT))
                replies.append(reply)
        return replies

    def dashboard_entries(self) -> list[dict[str, Any]]:
        """Return the entry of each dashboard that the UI can edit."""
        (reply,) = self.websocket({"type": "lovelace/dashboards/list"})
        if not reply["success"]:
            raise RuntimeError(f"The list of dashboards failed: {reply['error']}")
        entries: list[dict[str, Any]] = reply["result"]
        return entries

    def make_dashboard(self, url_path: str, title: str) -> None:
        """Make a dashboard with no stored configuration, outside the sidebar."""
        (reply,) = self.websocket(
            {
                "type": "lovelace/dashboards/create",
                "url_path": url_path,
                "title": title,
                "mode": "storage",
                "show_in_sidebar": False,
                "require_admin": True,
            }
        )
        if not reply["success"]:
            raise RuntimeError(
                f"The dashboard {url_path} was not made: {reply['error']}"
            )

    def dashboard_entry(self, url_path: str) -> dict[str, Any] | None:
        """Return the entry that the UI's dashboard list holds for a URL path, or None."""
        return next(
            (e for e in self.dashboard_entries() if e.get("url_path") == url_path),
            None,
        )

    def update_dashboard_entry(self, url_path: str, **changes: Any) -> None:
        """Change a dashboard's settings, as the UI's dialog for a dashboard does."""
        entry = self.dashboard_entry(url_path)
        if entry is None:
            raise RuntimeError(f"No dashboard has the URL path {url_path}")
        (reply,) = self.websocket(
            {
                "type": "lovelace/dashboards/update",
                "dashboard_id": entry["id"],
                **changes,
            }
        )
        if not reply["success"]:
            raise RuntimeError(f"The dashboard update failed: {reply['error']}")

    def blueprints(self, domain: str) -> dict[str, Any]:
        """Return a domain's blueprints by their paths, as the UI's blueprint page does."""
        (reply,) = self.websocket({"type": "blueprint/list", "domain": domain})
        if not reply["success"]:
            raise RuntimeError(f"The blueprint list failed: {reply['error']}")
        listed: dict[str, Any] = reply["result"]
        return listed

    def delete_blueprint_if_present(self, domain: str, path: str) -> None:
        """Delete a test blueprint, as the UI's blueprint page does."""
        if path in self.blueprints(domain):
            self.websocket({"type": "blueprint/delete", "domain": domain, "path": path})

    def delete_dashboard_if_present(self, url_path: str) -> None:
        """Delete each dashboard entry with this URL path, with its configuration."""
        for entry in self.dashboard_entries():
            if entry.get("url_path") == url_path:
                self.websocket(
                    {"type": "lovelace/dashboards/delete", "dashboard_id": entry["id"]}
                )

    def dashboard_config(self, url_path: str) -> dict[str, Any] | None:
        """Return the stored configuration of a dashboard, as the UI reads it.

        None stands for a dashboard with no stored configuration.
        """
        (reply,) = self.websocket(
            {"type": "lovelace/config", "url_path": url_path, "force": True}
        )
        if reply["success"]:
            config: dict[str, Any] = reply["result"]
            return config
        if reply["error"].get("code") == "config_not_found":
            return None
        raise RuntimeError(f"The dashboard read failed: {reply['error']}")

    def save_dashboard_config(self, url_path: str, config: dict[str, Any]) -> None:
        """Save a dashboard's whole configuration, as the UI editor does."""
        (reply,) = self.websocket(
            {"type": "lovelace/config/save", "url_path": url_path, "config": config}
        )
        if not reply["success"]:
            raise RuntimeError(f"The dashboard save failed: {reply['error']}")

    def dashboard_resources(self) -> list[dict[str, Any]]:
        """Return the dashboards' resources, as the UI reads them."""
        (reply,) = self.websocket({"type": "lovelace/resources"})
        if not reply["success"]:
            raise RuntimeError(f"The list of resources failed: {reply['error']}")
        resources: list[dict[str, Any]] = reply["result"]
        return resources


def package_command(*arguments: str) -> None:
    """Run the command that changes a YAML package on the test instance.

    A missing variable is an error and no skipped test, as for the instance itself.
    """
    command = os.environ.get(PACKAGE_VARIABLE)
    if not command:
        raise RuntimeError(
            "The conversion test needs a way to the test instance's YAML files: "
            f"set {PACKAGE_VARIABLE}."
        )
    done = subprocess.run(
        [*shlex.split(command), *arguments],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=PACKAGE_TIMEOUT,
        check=False,
    )
    if done.returncode != 0:
        raise RuntimeError(
            f"The package command gave {done.returncode}: "
            f"{(done.stdout + done.stderr).strip()[-600:]}"
        )


def put_package(name: str, file: Path) -> None:
    """Put a YAML file on the test instance as the package of this name."""
    package_command(name, str(file))


def remove_package(name: str) -> None:
    """Remove the package of this name from the test instance. No package is no fault."""
    package_command("--remove", name)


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
