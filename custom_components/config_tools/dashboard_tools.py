"""The four tools for the dashboards of the UI.

Two tools read: the list of the dashboards, and one dashboard or a part of it. One tool
changes a dashboard, with operations on its parts. One tool reads the resources that
the dashboards load. The module dashboards holds what the tools do.
"""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.llm import LLMContext, ToolInput, ToolResult

from .const import DOMAIN, TOOL_PREFIX
from .dashboards import (
    DashboardApplied,
    async_apply,
    async_get,
    async_list,
    async_plan,
    async_resources,
    shown,
)
from .definitions import WriteRefused
from .pointers import outline
from .records import RecordError
from .tools import CHANGE_CODE_TEXT, READS, WRITES

DASHBOARD_TEXT = (
    "The URL path of the dashboard, as the tool that lists the dashboards returns it. "
    "The default dashboard has the name lovelace."
)
PATH_TEXT = (
    "A JSON Pointer (RFC 6901) to one part of the configuration, such as /views/0 for "
    "the first view or /views/2/sections/0/cards/1 for one card. The empty text names "
    "the whole configuration. With no path, the tool returns an outline."
)
OPERATIONS_TEXT = (
    "The changes, in the form of a JSON Patch (RFC 6902): a list of objects, each with "
    "op, path, and value for an add and for a replace. The op is add, remove or "
    "replace, and the path is a JSON Pointer. An add with a list index puts the value "
    "before that element, and the index - puts it after the last one. An add with a "
    "key sets that key. The operations apply in their order."
)


def _refused(error: Exception) -> ToolResult:
    """Return the result of a call that changed nothing, with the reason."""
    return ToolResult(data={"error": str(error)}, error=True)


def _parts(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return each operation with its part now and after, as a caller reads them."""
    return [
        {
            "op": part["op"],
            "path": part["path"],
            "now": shown(part["now"]),
            "new": shown(part["new"]),
        }
        for part in parts
    ]


def _done(applied: DashboardApplied) -> ToolResult:
    """Return the result of a change that is made: what Home Assistant holds now."""
    data: dict[str, Any] = {
        "done": True,
        "dashboard": applied.name,
        "as_asked": applied.as_asked,
        "operations": _parts(applied.parts),
        "generated": applied.after is None,
        "record": applied.record_path,
    }
    if applied.after is not None:
        data.update(outline(applied.after))
    return ToolResult(data=data)


class ListDashboardsTool(llm.Tool):
    """Return each dashboard of the UI."""

    name = f"{TOOL_PREFIX}list_dashboards"
    title = "List the dashboards"
    description = (
        "Returns each dashboard with its URL path, its title, its mode and its number "
        "of views. A dashboard in the mode storage is one that the UI can edit, and "
        "one in the mode yaml is a YAML file. A dashboard that Home Assistant "
        "generates has no stored configuration, and the result says so."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema({})

    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """Read the dashboards, and return them or the reason for no result."""
        try:
            data: dict[str, Any] = {"dashboards": await async_list(hass)}
        except WriteRefused as error:
            return _refused(error)
        return ToolResult(data=data)


class GetDashboardTool(llm.Tool):
    """Return the outline of one dashboard, or one part of its configuration."""

    name = f"{TOOL_PREFIX}get_dashboard"
    title = "Get a dashboard's configuration"
    description = (
        "Returns one dashboard. With no path, the result is an outline: the keys of "
        "the configuration, and each view with its pointer, its title and its number "
        "of sections, cards and badges. With a path, the result is that part of the "
        "configuration, as an object and as YAML text. Both forms hold a change code "
        "of the whole configuration."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            probatio.Required("dashboard", description=DASHBOARD_TEXT): str,
            probatio.Optional("path", description=PATH_TEXT): str,
        }
    )

    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """Read the dashboard, and return it or the reason for no result."""
        arguments = tool_input.tool_args
        try:
            return ToolResult(
                data=await async_get(
                    hass, arguments["dashboard"], arguments.get("path")
                )
            )
        except WriteRefused as error:
            return _refused(error)


class SaveDashboardTool(llm.Tool):
    """Change parts of one dashboard that the UI can edit."""

    name = f"{TOOL_PREFIX}save_dashboard"
    title = "Change a dashboard"
    description = (
        "Changes parts of one dashboard that the UI can edit, such as one card or one "
        "view. A call with no change code is a dry run: it changes nothing, and "
        "returns each part now and after, as YAML text, and a change code. To make "
        "the change, call again with the same dashboard, the same operations and that "
        "change code. The call is refused when the dashboard changed after the dry "
        "run. A record file keeps the whole configuration from before the change. "
        "Home Assistant does not validate the configuration of a dashboard, so a "
        "wrong card shows its error in the browser. For a dashboard that Home "
        "Assistant generates, one add with the empty path sets the whole "
        "configuration, as the step Take control of the UI does. A remove with the "
        "empty path deletes the stored configuration."
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = probatio.Schema(
        {
            probatio.Required("dashboard", description=DASHBOARD_TEXT): str,
            probatio.Required("operations", description=OPERATIONS_TEXT): [dict],
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )

    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """Plan the change, and make it when the call holds the plan's change code."""
        arguments = tool_input.tool_args
        name: str = arguments["dashboard"]
        operations: list[Any] = arguments["operations"]
        code: str | None = arguments.get("change_code")
        try:
            if code is None:
                change = await async_plan(hass, name, operations)
                planned: dict[str, Any] = {
                    "dry_run": True,
                    "dashboard": change.name,
                    "generated": change.now is None,
                    "operations": _parts(change.parts),
                    "change_code": change.code,
                    "next": "To make this change, call this tool again with the "
                    f"same dashboard, the same operations and change_code "
                    f"{change.code!r}.",
                }
                return ToolResult(data=planned)
            applied = await async_apply(
                hass,
                name,
                operations,
                code,
                tool=self.name,
                context=llm_context.context,
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        return _done(applied)


class ListDashboardResourcesTool(llm.Tool):
    """Return the resources that the dashboards load."""

    name = f"{TOOL_PREFIX}list_dashboard_resources"
    title = "List the dashboard resources"
    description = (
        "Returns the resources that the dashboards load, such as the JavaScript "
        "module of a custom card: each one with its ID, its type and its URL, and the "
        "resource mode. A card of a type that starts with custom: needs its resource."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema({})

    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """Read the resources, and return them or the reason for no result."""
        try:
            return ToolResult(data=await async_resources(hass))
        except WriteRefused as error:
            return _refused(error)


def dashboard_tools() -> list[llm.Tool]:
    """Return one instance of each tool for the dashboards."""
    return [
        ListDashboardsTool(),
        GetDashboardTool(),
        SaveDashboardTool(),
        ListDashboardResourcesTool(),
    ]
