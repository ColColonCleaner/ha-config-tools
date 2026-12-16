"""The tool that reads and changes one app's options, and restarts the app.

An app runs under the Supervisor of Home Assistant OS. The tool sends core's command
supervisor/api, which the UI's app pages use, and which only an administrator can send
(components/hassio/websocket_api.py of 2026.12.2). Through it, the tool calls the
Supervisor's endpoints /addons/<app>/info, /addons/<app>/options/validate,
/addons/<app>/options and /addons/<app>/restart, as the developer documents give them
(docs/api/supervisor/endpoints.md) and as supervisor/api/apps.py of Supervisor 2026.11.1
serves them. An app's options can hold a password, so each output masks each credential
value, and the record of a change keeps the options from before.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
import datetime
import json
from pathlib import Path
import re
from typing import Any

import probatio

from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.llm import LLMContext, ToolResult

from .commands import async_change, async_send
from .const import DOMAIN, SHOW_TEXT, TOOL_PREFIX
from .core_internals import core_log_mask, internal_refusal
from .definitions import WriteRefused
from .items import change_code, write_code
from .masks import MaskError, hidden_values, masked, restore, scrub
from .records import RECORD_FOLDER, RecordError, record, record_name, write_record
from .tools import CHANGE_CODE_TEXT, WRITES, CheckedTool

# An app's slug, as the Supervisor's routes take it (RE_SLUG in supervisor/apps/const.py).
SLUG = re.compile(r"^[-_.A-Za-z0-9]+$")
RECORD_KIND = "app_options"
# How long the Supervisor may take for a read, a validation or a save, and for a
# restart, in seconds. Core's command gives the Supervisor's call this time, and the
# tool waits 5 seconds more for core's answer.
SUPERVISOR_TIMEOUT = 10
RESTART_TIMEOUT = 35
STILL_TEXT = "A read with this tool shows the app's options now."
TEXTS = {
    "app": ("The app's slug, as hassio__get_apps gives it, such as a0b1c2d3_example."),
    "options": (
        "The option keys to change, with their new values. Each key that the call does "
        "not give keeps its value now. A value replaces the value now whole, so a list "
        "takes each item. *** where the read shows *** keeps the value now: at a key, "
        "or in a list item that is the same as the read shows it. Each other *** is "
        "refused. Without options, restore_record and restart, the call reads the "
        "options."
    ),
    "restore_record": (
        "The record file of an earlier change by this tool, by its path or its name "
        "in the records folder. The options become the options that the record holds "
        "from before that change, with each credential value."
    ),
    "restart": (
        "True to restart the app after the change, or alone. The dry run shows it. A "
        "restart starts an app that is stopped."
    ),
}


def _refused(text: str) -> ToolResult:
    return ToolResult(data={"error": text}, error=True)


def _user(context: Context | None) -> str | None:
    return context.user_id if context else None


async def _async_supervisor(
    hass: HomeAssistant,
    user_id: str | None,
    endpoint: str,
    method: str,
    data: dict[str, Any] | None = None,
    timeout: int = SUPERVISOR_TIMEOUT,
) -> dict[str, Any]:
    """Send one Supervisor call through core's command, and return its data."""
    message: dict[str, Any] = {
        "type": "supervisor/api",
        "endpoint": endpoint,
        "method": method,
        "timeout": timeout,
    }
    if data is not None:
        message["data"] = data
    result = await async_send(hass, user_id, message, timeout + 5)
    return result if isinstance(result, dict) else {}


def _read_record(folder: str, given: str, slug: str) -> dict[str, Any]:
    """Return the options before an earlier change, from its record. For the executor.

    The record must be a file of this tool for this app, directly in the records folder.
    """
    base = Path(folder).resolve()
    path = Path(given)
    path = (path if path.is_absolute() else base / path).resolve()
    if path.parent != base or f"-{RECORD_KIND}-" not in path.name:
        raise WriteRefused(
            f"{given} names no record of this tool in {base}. A record of an app's "
            f"options has {RECORD_KIND} in its name."
        )
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise WriteRefused(f"The record {path} does not read: {error}") from error
    before = content.get("before") if isinstance(content, dict) else None
    options = before.get("options") if isinstance(before, dict) else None
    if content.get("kind") != RECORD_KIND or not isinstance(options, dict):
        raise WriteRefused(f"The record {path} holds no options of an app.")
    if content.get("id") != slug:
        raise WriteRefused(
            f"The record {path} belongs to the app {content.get('id')}, and this call "
            f"names {slug}."
        )
    return options


@dataclass(slots=True)
class OptionsPlan:
    """What a change of one app would do, and its change code."""

    slug: str
    info: dict[str, Any]
    now: dict[str, Any]
    new: dict[str, Any]
    changed: list[str]
    restart: bool
    code: str
    pwned: Any = None
    warnings: list[str] = field(default_factory=list)


_ABSENT = object()


async def async_plan(
    hass: HomeAssistant,
    user_id: str | None,
    arguments: dict[str, Any],
    mask: Callable[[str], str],
) -> OptionsPlan:
    """Read the app, build the new options, validate them, and change nothing."""
    slug: str = arguments["app"]
    info = await _async_supervisor(hass, user_id, f"/addons/{slug}/info", "get")
    now: dict[str, Any] = dict(info.get("options") or {})
    if "options" in arguments:
        try:
            given = restore(arguments["options"], now, mask)
        except MaskError as error:
            raise WriteRefused(str(error)) from error
        new = {**now, **given}
    elif "restore_record" in arguments:
        new = await hass.async_add_executor_job(
            _read_record,
            hass.config.path(*RECORD_FOLDER),
            arguments["restore_record"],
            slug,
        )
    else:
        new = now
    changed = sorted(
        key for key in {*now, *new} if now.get(key, _ABSENT) != new.get(key, _ABSENT)
    )
    restart = arguments.get("restart") is True
    if not changed and not restart:
        raise WriteRefused(
            "The app's options hold these values already, and the call asks for no "
            "restart, so there is nothing to change."
        )
    pwned: Any = None
    if changed:
        checked = await _async_supervisor(
            hass, user_id, f"/addons/{slug}/options/validate", "post", new
        )
        if checked.get("valid") is not True:
            reason = scrub(
                mask(str(checked.get("message") or "no reason given")),
                hidden_values(now) | hidden_values(new),
            )
            raise WriteRefused(f"The Supervisor refused the new options: {reason}")
        pwned = checked.get("pwned")
    warnings: list[str] = []
    if restart and info.get("state") != "started":
        warnings.append(
            f"The app's state is {info.get('state')}, and a restart starts the app."
        )
    if pwned:
        warnings.append(
            "The Supervisor found a value in these options in a list of leaked "
            "passwords."
        )
    code = write_code(
        {"app": slug, "options": change_code(now)},
        {"options": change_code(new), "restart": restart},
    )
    return OptionsPlan(
        slug=slug,
        info=info,
        now=now,
        new=new,
        changed=changed,
        restart=restart,
        code=code,
        pwned=pwned,
        warnings=warnings,
    )


def _lock(hass: HomeAssistant) -> asyncio.Lock:
    """Return the one lock of this integration for the app options."""
    lock: asyncio.Lock = hass.data.setdefault(DOMAIN, {}).setdefault(
        f"{RECORD_KIND}_lock", asyncio.Lock()
    )
    return lock


@dataclass(slots=True)
class OptionsApplied:
    """A change that is made."""

    plan: OptionsPlan
    after: dict[str, Any]
    record_path: str | None
    restarted: bool = False
    restart_error: str | None = None


async def async_apply(
    hass: HomeAssistant,
    arguments: dict[str, Any],
    code: str,
    mask: Callable[[str], str],
    *,
    tool: str,
    context: Context | None,
) -> OptionsApplied:
    """Save the new options and restart the app, when the code fits the plan.

    The record goes to the disk before the save. The save sends the whole options, as
    the UI's app configuration page does, because the Supervisor keeps the options that
    a save gives as the app's options.
    """
    user_id = _user(context)
    async with _lock(hass):
        plan = await async_plan(hass, user_id, arguments, mask)
        if code != plan.code:
            raise WriteRefused(
                "The change code is not the code of this change. Either the app's "
                "options changed after the dry run, or this call gives other values, "
                "another restart or another app than the dry run. Make a new dry run, "
                "and use its change code."
            )
        path: str | None = None
        if plan.changed:
            time = datetime.datetime.now(datetime.UTC)
            content = record(
                time=time,
                tool=tool,
                user_id=user_id,
                kind=RECORD_KIND,
                key=plan.slug,
                before={"options": plan.now},
                after={"options": plan.new},
            )
            path = await hass.async_add_executor_job(
                write_record,
                hass.config.path(*RECORD_FOLDER),
                record_name(time, RECORD_KIND, plan.slug),
                content,
            )
            message = {
                "type": "supervisor/api",
                "endpoint": f"/addons/{plan.slug}/options",
                "method": "post",
                "data": {"options": plan.new},
                "timeout": SUPERVISOR_TIMEOUT,
            }
            await async_change(hass, user_id, message, path, STILL_TEXT)
        info = await _async_supervisor(
            hass, user_id, f"/addons/{plan.slug}/info", "get"
        )
    applied = OptionsApplied(
        plan=plan, after=dict(info.get("options") or {}), record_path=path
    )
    if plan.restart:
        try:
            await _async_supervisor(
                hass,
                user_id,
                f"/addons/{plan.slug}/restart",
                "post",
                timeout=RESTART_TIMEOUT,
            )
            applied.restarted = True
        except WriteRefused as error:
            applied.restart_error = str(error)
    return applied


class AppOptionsTool(CheckedTool):
    """Read or change one app's options, and restart the app."""

    name = f"{TOOL_PREFIX}app_options"
    title = "App options"
    description = (
        "Reads or changes the options of one app, which the Supervisor of Home "
        "Assistant OS runs, as the app's Configuration page in the UI does, and "
        "restarts the app. A call with only the app reads: the app's name, state, "
        "version, options and the Supervisor's option schema. Each value whose key "
        "names a credential, such as password, token or code, shows as ***. A change "
        "gives options, the keys to change, or restore_record, and restart. The "
        "Supervisor validates the new options in the dry run, and the tool refuses "
        "options that it refuses. In a change, *** where the read shows *** keeps the "
        "value now, so a change never needs a credential that the read hid. A call "
        "with no change code is a dry run: it changes nothing, and returns the options "
        "now and after, masked, the changed keys, whether the app restarts, and a "
        "change code. To make the change, call again with the same arguments and that "
        "change code. The call is refused when the options changed after the dry run. "
        "A record file keeps the whole options from before the change, and "
        "restore_record with that file puts them back. " + SHOW_TEXT
    )
    integration = DOMAIN
    annotations = WRITES
    parameters = probatio.Schema(
        {
            probatio.Required("app", description=TEXTS["app"]): str,
            probatio.Optional("options", description=TEXTS["options"]): dict,
            probatio.Optional(
                "restore_record", description=TEXTS["restore_record"]
            ): str,
            probatio.Optional("restart", description=TEXTS["restart"]): bool,
            probatio.Optional("change_code", description=CHANGE_CODE_TEXT): str,
        }
    )

    async def async_run(
        self, hass: HomeAssistant, arguments: dict[str, Any], llm_context: LLMContext
    ) -> ToolResult:
        """Read the options, plan a change, or make it with the plan's change code."""
        slug: str = arguments["app"]
        if not SLUG.match(slug) or slug == "self" or set(slug) == {"."}:
            return _refused(
                f"{slug!r} is no app's slug. A slug holds letters, digits, '-', '_' "
                "and '.', as hassio__get_apps gives it."
            )
        if "options" in arguments and not arguments["options"]:
            return _refused("options holds no key. Give each key to change.")
        if "options" in arguments and "restore_record" in arguments:
            return _refused("Give options or restore_record, not both.")
        changes = {"options", "restore_record", "restart"} & set(arguments)
        code: str | None = arguments.get("change_code")
        if code is not None and not changes:
            return _refused(
                "A change code needs the dry run's options, restore_record or restart."
            )
        if "hassio" not in hass.config.components:
            return _refused(
                "Home Assistant runs no Supervisor, so it holds no app. Apps run on "
                "Home Assistant OS and on a supervised installation."
            )
        try:
            mask = core_log_mask()
        except ImportError as error:
            return _refused(str(internal_refusal("Core's log mask", error)))
        user_id = _user(llm_context.context)
        try:
            if not changes:
                info = await _async_supervisor(
                    hass, user_id, f"/addons/{slug}/info", "get"
                )
                return self._read(info, slug, mask)
            if code is None:
                plan = await async_plan(hass, user_id, arguments, mask)
                return self._dry_run(plan, sorted(changes), mask)
            applied = await async_apply(
                hass, arguments, code, mask, tool=self.name, context=llm_context.context
            )
        except (WriteRefused, RecordError) as error:
            return _refused(str(error))
        return self._done(applied, mask)

    @staticmethod
    def _read(
        info: dict[str, Any], slug: str, mask: Callable[[str], str]
    ) -> ToolResult:
        data: dict[str, Any] = {
            "app": slug,
            "name": info.get("name"),
            "state": info.get("state"),
            "version": info.get("version"),
            "options": masked(info.get("options") or {}, mask),
            "schema": info.get("schema"),
        }
        return ToolResult(data=data)

    @staticmethod
    def _dry_run(
        plan: OptionsPlan, given: list[str], mask: Callable[[str], str]
    ) -> ToolResult:
        data: dict[str, Any] = {
            "dry_run": True,
            "app": plan.slug,
            "name": plan.info.get("name"),
            "state": plan.info.get("state"),
            "now": masked(plan.now, mask),
            "new": masked(plan.new, mask),
            "changed_keys": plan.changed,
            "restart": plan.restart,
            "warnings": plan.warnings,
            "change_code": plan.code,
            "next": f"{SHOW_TEXT} To make this change, call this tool again with the "
            f"app {plan.slug!r}, the same {', '.join(given)} and change_code "
            f"{plan.code!r}.",
        }
        return ToolResult(data=data)

    @staticmethod
    def _done(applied: OptionsApplied, mask: Callable[[str], str]) -> ToolResult:
        plan = applied.plan
        differs = sorted(
            key
            for key in plan.changed
            if applied.after.get(key, _ABSENT) != plan.new.get(key, _ABSENT)
        )
        data: dict[str, Any] = {
            "done": True,
            "app": plan.slug,
            "before": masked(plan.now, mask),
            "after": masked(applied.after, mask),
            "changed_keys": plan.changed,
            "restarted": applied.restarted,
            "record": applied.record_path,
        }
        if differs:
            data["note"] = (
                "The Supervisor holds these keys in another form than the call gave, "
                f"after its own validation: {', '.join(differs)}."
            )
        if applied.restart_error is None:
            return ToolResult(data=data)
        data["error"] = (
            "The Supervisor holds the new options, and the app's restart failed: "
            f"{applied.restart_error} Restart the app in the UI, or call this tool with "
            "restart alone."
        )
        return ToolResult(data=data, error=True)


def app_tools() -> list[llm.Tool]:
    """Return one instance: the tool for an app's options."""
    return [AppOptionsTool()]
