"""The eight tools for the UI's dashboards.

Three tools read: the dashboard list, one dashboard or a part of it, and the parts that
hold given entities, types, keys or text across the dashboards. One tool
changes a dashboard's configuration, with operations on its parts. Three tools make a
dashboard, change its settings and delete it. One tool reads the resources that the
dashboards load. The modules dashboards and dashboard_settings hold what the tools do.
"""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.llm import LLMContext, ToolResult

from .const import DOMAIN, SHOW_TEXT, TOOL_PREFIX
from .dashboard_settings import given_settings, remake_warning, settings_of
from .dashboards import (
    DashboardApplied,
    async_apply,
    async_create,
    async_delete,
    async_find_parts,
    async_get,
    async_list,
    async_plan,
    async_plan_create,
    async_plan_delete,
    async_plan_update,
    async_resources,
    async_update,
    shown,
)
from .definitions import WriteRefused
from .items import as_json
from .parts import KINDS, Filters, value_of
from .pointers import outline
from .records import RecordError
from .tools import CHANGE_CODE_TEXT, READS, WRITES, CheckedTool

DASHBOARD_TEXT = (
    "The dashboard's URL path, as the tool that lists the dashboards returns it. "
    "The default dashboard has the name lovelace."
)
PATH_TEXT = (
    "A JSON Pointer (RFC 6901) to one configuration part, such as /views/0 for "
    "the first view or /views/2/sections/0/cards/1 for one card. The empty text names "
    "the whole configuration. With no path, the tool returns an outline."
)
OPERATIONS_TEXT = (
    "The changes, in the form of a JSON Patch (RFC 6902): a list of objects, each with "
    "op, path, and value for an add and for a replace. The op is add, remove, replace, "
    "move or copy, and the path is a JSON Pointer. A move and a copy take from in place "
    "of a value: the JSON Pointer that names the part to take. A move removes that part "
    "and then adds it at the path, so the path counts after the removal. A copy adds a "
    "copy of it at the path. An add with a list index puts the value before that "
    "element, and the index - puts it after the last one. An add with a key sets that "
    "key. The operations apply in their order."
)
NEW_DASHBOARD_TEXT = (
    "The new dashboard's URL path, which ends its address in the browser. It holds "
    "letters, digits, _ and -, with a hyphen between two other characters, such as "
    "house-plan. Home Assistant does not change a URL path after the creation."
)
TITLE_TEXT = "The dashboard's title, which the sidebar shows."
ICON_TEXT = (
    "The dashboard's icon in the sidebar, in the form prefix:name, such as "
    "mdi:floor-plan."
)
ADMIN_TEXT = (
    "True when only an administrator can open the dashboard. A new dashboard gets "
    "false when the call gives no value."
)
SIDEBAR_TEXT = (
    "True when the sidebar shows the dashboard. A new dashboard gets true when the "
    "call gives no value."
)
# What a caller does after the creation, which leaves the configuration empty.
CONTENT_TEXT = (
    "The new dashboard holds no configuration, so Home Assistant generates its view. "
    "To set its configuration, call config_tools__save_dashboard with one add at the "
    "empty path."
)


def _settings_schema(dashboard_text: str, title: Any) -> Any:
    """Return the schema of a tool that gives a dashboard's settings."""
    return probatio.Schema(
        {
            probatio.Required("dashboard", description=dashboard_text): str,
            title("title", description=TITLE_TEXT): str,
            probatio.Optional("icon", description=ICON_TEXT): str,
            probatio.Optional("require_admin", description=ADMIN_TEXT): bool,
            probatio.Optional("show_in_sidebar", description=SIDEBAR_TEXT): bool,
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )


def _refused(error: Exception) -> ToolResult:
    """Return the result of a call that changed nothing, with the reason."""
    return ToolResult(data={"error": str(error)}, error=True)


def _parts(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return each operation with its part now and after, as a caller reads them."""
    return [
        {
            "op": part["op"],
            **({"from": part["from"]} if "from" in part else {}),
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
        "operations": _parts(applied.parts),
        "generated": applied.after is None,
        "record": applied.record_path,
    }
    if applied.after is not None:
        data.update(outline(applied.after))
    return ToolResult(data=data)


class ListDashboardsTool(CheckedTool):
    """Return each UI dashboard."""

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

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Read the dashboards, and return them or the reason for no result."""
        try:
            data: dict[str, Any] = {"dashboards": await async_list(hass)}
        except WriteRefused as error:
            return _refused(error)
        return ToolResult(data=data)


class GetDashboardTool(CheckedTool):
    """Return the outline of one dashboard, or one part of its configuration."""

    name = f"{TOOL_PREFIX}get_dashboard"
    title = "Get a dashboard's configuration"
    description = (
        "Returns one dashboard. With no path, the result is an outline: the "
        "configuration's keys, and each view with its pointer, its title and its "
        "number of sections, cards and badges. With a path, the result is that "
        "configuration part, as an object and as YAML text. Both forms hold a change "
        "code for the whole configuration."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            probatio.Required("dashboard", description=DASHBOARD_TEXT): str,
            probatio.Optional("path", description=PATH_TEXT): str,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Read the dashboard, and return it or the reason for no result."""
        try:
            return ToolResult(
                data=await async_get(
                    hass, arguments["dashboard"], arguments.get("path")
                )
            )
        except WriteRefused as error:
            return _refused(error)


FIND_LIMIT = 200
FIND_TEXTS = {
    "dashboards": (
        "The dashboards to search, each by its URL path, as the tool that lists the "
        "dashboards returns it. With none, the tool searches each dashboard."
    ),
    "views": (
        "The views to search, each by its pointer, such as /views/2, or by its title, "
        "with no regard to case. With none, the tool searches each view."
    ),
    "entities": (
        "Entity IDs. A part matches when it holds one of them as a whole value, at any "
        "key and any depth, such as entity: light.porch or an entry of a list "
        "entities. An entity ID inside a template matches only the filter text."
    ),
    "domains": (
        "Entity domains, such as light. A part matches when it holds an entity ID of "
        "one of these domains as a whole value."
    ),
    "types": (
        "Card or badge types, such as tile or custom:example-card. A part "
        "matches when its key type holds one of them."
    ),
    "kinds": "The kinds of part to return: view, section, card and badge.",
    "key": (
        "A key, such as icon_animation. A part matches when it holds this key at any "
        "depth."
    ),
    "value": (
        "With key: the key's value. JSON text, such as true or 5, is that JSON value, "
        "and other text, such as mdi:fan, is that text."
    ),
    "text": (
        "Text that a part holds anywhere, keys and templates included, with no regard "
        "to case."
    ),
    "include_config": "True to return each matching part as YAML text.",
    "limit": f"The most matches to return, from 1 to 500. The default is {FIND_LIMIT}.",
}


class FindDashboardPartsTool(CheckedTool):
    """Return each dashboard part that holds what the filters name."""

    name = f"{TOOL_PREFIX}find_dashboard_parts"
    title = "Find dashboard parts"
    description = (
        "Searches the stored dashboards for views, sections, cards and badges, by what "
        "each part holds. Each filter that the call sets must hold, and a filter with a "
        "list matches any of its values. A part matches on its own content, without "
        "the parts inside it, so a stack card does not match for its cards. Each match "
        "has its dashboard, its JSON Pointer for get_dashboard and save_dashboard, its "
        "kind, its type and its view's title. The result also holds the count of all "
        "matches, and each dashboard that Home Assistant generates or cannot load."
    )
    integration = DOMAIN
    annotations = READS
    parameters = probatio.Schema(
        {
            probatio.Optional("dashboards", description=FIND_TEXTS["dashboards"]): [
                str
            ],
            probatio.Optional("views", description=FIND_TEXTS["views"]): [str],
            probatio.Optional("entities", description=FIND_TEXTS["entities"]): [str],
            probatio.Optional("domains", description=FIND_TEXTS["domains"]): [str],
            probatio.Optional("types", description=FIND_TEXTS["types"]): [str],
            probatio.Optional("kinds", description=FIND_TEXTS["kinds"]): [str],
            probatio.Optional("key", description=FIND_TEXTS["key"]): str,
            probatio.Optional("value", description=FIND_TEXTS["value"]): str,
            probatio.Optional("text", description=FIND_TEXTS["text"]): str,
            probatio.Optional(
                "include_config", description=FIND_TEXTS["include_config"]
            ): bool,
            probatio.Optional("limit", description=FIND_TEXTS["limit"]): probatio.All(
                int, probatio.Range(min=1, max=500)
            ),
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Search the dashboards, and return the matches or the reason for none."""
        kinds = frozenset(arguments.get("kinds", []))
        if not kinds <= set(KINDS):
            return _refused(WriteRefused(f"A kind is one of {', '.join(KINDS)}."))
        if "value" in arguments and "key" not in arguments:
            return _refused(WriteRefused("A value needs the key that holds it."))
        filters = Filters(
            entities=frozenset(arguments.get("entities", [])),
            domains=frozenset(arguments.get("domains", [])),
            types=frozenset(arguments.get("types", [])),
            kinds=kinds,
            key=arguments.get("key"),
            has_value="value" in arguments,
            value=value_of(arguments["value"]) if "value" in arguments else None,
            text=arguments.get("text"),
        )
        try:
            data = await async_find_parts(
                hass,
                arguments.get("dashboards"),
                arguments.get("views", []),
                filters,
                arguments.get("include_config") is True,
                arguments.get("limit", FIND_LIMIT),
            )
        except WriteRefused as error:
            return _refused(error)
        return ToolResult(data=data)


class SaveDashboardTool(CheckedTool):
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
        "configuration, as the UI's step Take control does. A remove with the "
        "empty path deletes the stored configuration. " + SHOW_TEXT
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

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Plan the change, and make it when the call holds the plan's change code."""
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
                    "next": f"{SHOW_TEXT} To make this change, call this tool again "
                    "with the same dashboard, the same operations and change_code "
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


class ListDashboardResourcesTool(CheckedTool):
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

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Read the resources, and return them or the reason for no result."""
        try:
            return ToolResult(data=await async_resources(hass))
        except WriteRefused as error:
            return _refused(error)


class CreateDashboardTool(CheckedTool):
    """Make a new dashboard that the UI can edit."""

    name = f"{TOOL_PREFIX}create_dashboard"
    title = "Create a dashboard"
    description = (
        "Makes a new dashboard that the UI can edit, with the settings that the UI's "
        "dialog for a new dashboard takes: its URL path, its title, its icon, whether "
        "only an administrator can open it, and whether the sidebar shows it. "
        + CONTENT_TEXT
        + " A call with no change code is a dry run: it changes nothing, and returns "
        "the settings that the dashboard gets, with Home Assistant's defaults, and a "
        "change code. To make the dashboard, call again with the same arguments and "
        "that change code. A record file keeps the new settings. " + SHOW_TEXT
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = _settings_schema(NEW_DASHBOARD_TEXT, probatio.Required)

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Plan the creation, and make it when the call holds the plan's change code."""
        name: str = arguments["dashboard"]
        given = given_settings(arguments)
        code: str | None = arguments.get("change_code")
        context = llm_context.context
        try:
            if code is None:
                change = await async_plan_create(hass, context, name, given)
                planned: dict[str, Any] = {
                    "dry_run": True,
                    "dashboard": name,
                    "now": None,
                    "new": settings_of(change.new),
                    "change_code": change.code,
                    "next": f"{SHOW_TEXT} To make this dashboard, call this tool "
                    f"again with the same arguments and change_code {change.code!r}.",
                }
                return ToolResult(data=planned)
            applied = await async_create(
                hass, context, name, given, code, tool=self.name
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        done: dict[str, Any] = {
            "done": applied.after is not None,
            "dashboard": name,
            "settings": settings_of(applied.after),
            "generated": True,
            "record": applied.record_path,
            "next": CONTENT_TEXT,
        }
        if applied.after is None:
            done["error"] = (
                "Home Assistant holds no dashboard with this URL path after the "
                "creation. The record holds the settings that this call sent."
            )
        return ToolResult(data=done, error=applied.after is None)


class UpdateDashboardTool(CheckedTool):
    """Change the settings of one dashboard that the UI can edit."""

    name = f"{TOOL_PREFIX}update_dashboard"
    title = "Change a dashboard's settings"
    description = (
        "Changes the settings of one dashboard that the UI can edit: its title, its "
        "icon, whether only an administrator can open it, and whether the sidebar "
        "shows it, as the UI's dialog for a dashboard does. Give only the settings to "
        "change, and each other setting stays. An empty icon removes the icon. Home "
        "Assistant does not change a dashboard's URL path. For the views and cards, "
        "use config_tools__save_dashboard. A call with no change code is a dry run: "
        "it changes nothing, and returns the settings now and after, and a change "
        "code. To make the change, call again with the same arguments and that "
        "change code. The call is refused when the settings changed after the dry "
        "run. A record file keeps the settings from before the change. " + SHOW_TEXT
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = _settings_schema(DASHBOARD_TEXT, probatio.Optional)

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Plan the change, and make it when the call holds the plan's change code."""
        name: str = arguments["dashboard"]
        given = given_settings(arguments)
        code: str | None = arguments.get("change_code")
        context = llm_context.context
        try:
            if code is None:
                change = await async_plan_update(hass, context, name, given)
                planned: dict[str, Any] = {
                    "dry_run": True,
                    "dashboard": name,
                    "now": settings_of(change.now),
                    "new": settings_of(change.new),
                    "change_code": change.code,
                    "next": f"{SHOW_TEXT} To make this change, call this tool again "
                    f"with the same arguments and change_code {change.code!r}.",
                }
                return ToolResult(data=planned)
            applied = await async_update(
                hass, context, name, given, code, tool=self.name
            )
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        return ToolResult(
            data={
                "done": True,
                "dashboard": name,
                "settings": settings_of(applied.after),
                "record": applied.record_path,
            }
        )


class DeleteDashboardTool(CheckedTool):
    """Delete one dashboard that the UI can edit, with its configuration."""

    name = f"{TOOL_PREFIX}delete_dashboard"
    title = "Delete a dashboard"
    description = (
        "Deletes one dashboard that the UI can edit, with its configuration, as the "
        "UI's menu item Delete does. The tool refuses a dashboard of a YAML file and "
        "the default dashboard, which Home Assistant holds itself. A call with no "
        "change code is a dry run: it changes nothing, and returns the dashboard's "
        "settings, an outline of its configuration and a change code. To delete the "
        "dashboard, call again with the same dashboard and that change code. The call "
        "is refused when the dashboard changed after the dry run. A record file keeps "
        "the settings and the whole configuration. For a URL path with a hyphen, "
        "config_tools__create_dashboard and config_tools__save_dashboard can make the "
        "dashboard again from the record. Home Assistant itself makes some "
        "dashboards with no hyphen in the URL path, such as map, and the creation "
        "tool cannot make such a dashboard again: the dry run warns for it. "
        + SHOW_TEXT
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = probatio.Schema(
        {
            probatio.Required("dashboard", description=DASHBOARD_TEXT): str,
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Plan the removal, and make it when the call holds the plan's change code."""
        name: str = arguments["dashboard"]
        code: str | None = arguments.get("change_code")
        context = llm_context.context
        try:
            if code is None:
                change = await async_plan_delete(hass, context, name)
                planned: dict[str, Any] = {
                    "dry_run": True,
                    "dashboard": name,
                    "settings": settings_of(change.now),
                    "generated": change.config is None,
                    "warnings": [
                        warning
                        for warning in (remake_warning(name),)
                        if warning is not None
                    ],
                    "change_code": change.code,
                    "next": f"{SHOW_TEXT} To delete this dashboard, call this tool "
                    f"again with the same dashboard and change_code {change.code!r}.",
                }
                if change.config is not None:
                    planned.update(as_json(outline(change.config)))
                return ToolResult(data=planned)
            applied = await async_delete(hass, context, name, code, tool=self.name)
        except (WriteRefused, RecordError) as error:
            return _refused(error)
        gone = applied.after is None
        done: dict[str, Any] = {
            "done": gone,
            "dashboard": name,
            "record": applied.record_path,
        }
        if not gone:
            done["error"] = (
                "Home Assistant still holds the dashboard after the removal. The "
                "record holds its settings and its configuration."
            )
        return ToolResult(data=done, error=not gone)


def dashboard_tools() -> list[llm.Tool]:
    """Return one instance of each tool for the dashboards."""
    return [
        ListDashboardsTool(),
        GetDashboardTool(),
        FindDashboardPartsTool(),
        CreateDashboardTool(),
        UpdateDashboardTool(),
        SaveDashboardTool(),
        DeleteDashboardTool(),
        ListDashboardResourcesTool(),
    ]
