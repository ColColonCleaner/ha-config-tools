"""The Home Assistant calls that the converter's engine needs.

This module is the only converter part that reaches Home Assistant, and it stays
thin: each method makes one call and decides nothing. The class `engine.Api` lists the
methods.

The helper forms are the integrations' config flows, started through the flow
manager as the frontend starts them. `er._serialize_aliases` and
`er._deserialize_aliases` are private functions in the entity registry. They give the
aliases' stored form. The template sensor form checks its unit and its state class
with two private functions in its config flow, after its schema. The engine stops on a
version other than the tested one, because a release can change a private function.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import json
from pathlib import Path
from typing import Any
import uuid

import probatio

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData, UnknownFlow
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import slugify

from . import engine, loader

OPEN = (FlowResultType.FORM, FlowResultType.MENU)
# How often and how long `flow_create` asks for the entity of a new config entry.
ENTITY_TRIES = 50
ENTITY_WAIT = 0.1


def _entry(entry: er.RegistryEntry) -> dict[str, Any]:
    """Return a registry entry in the form that the plan and the record take."""
    return {
        "id": entry.id,
        "entity_id": entry.entity_id,
        "platform": entry.platform,
        "unique_id": entry.unique_id,
        "name": entry.name,
        "original_name": entry.original_name,
        "config_entry_id": entry.config_entry_id,
        "icon": entry.icon,
        "area_id": entry.area_id,
        "labels": sorted(entry.labels),
        "aliases": er._serialize_aliases(entry.aliases),
        "device_class": entry.device_class,
        "hidden_by": entry.hidden_by.value if entry.hidden_by else None,
        "disabled_by": entry.disabled_by.value if entry.disabled_by else None,
        "categories": dict(entry.categories),
        "options": {domain: dict(options) for domain, options in entry.options.items()},
    }


class Api:
    """Home Assistant, as the engine sees it."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.version: str = HA_VERSION
        # A new text at each start of Home Assistant.
        self.boot = uuid.uuid4().hex
        self.config_dir = Path(hass.config.config_dir)
        self.memory: dict[Any, Any] = {}

    @property
    def _registry(self) -> er.EntityRegistry:
        return er.async_get(self.hass)

    async def load_entities(self) -> list[dict[str, Any]]:
        def read() -> list[dict[str, Any]]:
            return loader.entities(loader.load_config(self.config_dir))

        try:
            return await self.hass.async_add_executor_job(read)
        except loader.LoadError as error:
            raise engine.ApiError(
                f"the YAML configuration does not load: {error}"
            ) from error

    async def load_definitions(self) -> list[dict[str, Any]]:
        def read() -> list[dict[str, Any]]:
            return loader.definitions(loader.load_config(self.config_dir))

        try:
            return await self.hass.async_add_executor_job(read)
        except loader.LoadError as error:
            raise engine.ApiError(
                f"the YAML configuration does not load: {error}"
            ) from error

    def registry_entries(self) -> list[dict[str, Any]]:
        return [_entry(entry) for entry in self._registry.entities.values()]

    def registry_entry(self, entity_id: str) -> dict[str, Any] | None:
        entry = self._registry.async_get(entity_id)
        return _entry(entry) if entry is not None else None

    def state(self, entity_id: str) -> dict[str, Any] | None:
        state = self.hass.states.get(entity_id)
        if state is None:
            return None
        return {"state": state.state, "attributes": dict(state.attributes)}

    def automations(self) -> list[dict[str, Any]]:
        # Core's own command `automation/config` reads `raw_config` from the
        # component's entity (components/automation/__init__.py, lines 219 to 233).
        from homeassistant.components.automation.const import DATA_COMPONENT

        component = self.hass.data.get(DATA_COMPONENT)
        if component is None:
            return []
        return [
            {
                "entity_id": entity.entity_id,
                "alias": entity.name,
                "on": entity.is_on,
                "config": dict(entity.raw_config or {}),
            }
            for entity in component.entities
        ]

    def entry_texts(self) -> list[dict[str, Any]]:
        return [
            {
                "title": entry.title,
                "text": json.dumps(
                    {"data": dict(entry.data), "options": dict(entry.options)},
                    default=str,
                ),
                "entities": [
                    registered.entity_id
                    for registered in er.async_entries_for_config_entry(
                        self._registry, entry.entry_id
                    )
                ],
            }
            for entry in self.hass.config_entries.async_entries()
        ]

    async def statistics_meta(self, entity_id: str) -> dict[str, Any] | None:
        if "recorder" not in self.hass.config.components:
            return None
        # The recorder is optional, so its modules load only where it runs.
        from homeassistant.components.recorder.statistics import (
            get_metadata,
        )
        from homeassistant.helpers.recorder import get_instance

        def read() -> dict[str, Any]:
            return dict(get_metadata(self.hass, statistic_ids={entity_id}))

        found = await get_instance(self.hass).async_add_executor_job(read)
        return dict(found[entity_id][1]) if entity_id in found else None

    def slug_id(self, domain: str, name: str) -> str:
        return f"{domain}.{slugify(name)}"

    async def _walk(
        self, handler: str, steps: list[dict[str, Any]], *, create: bool
    ) -> Any:
        """Send the steps of a flow, and return the last result.

        With `create` false, the last step is only checked against the schema of its
        form, and the flow ends with no entry.
        """
        manager = self.hass.config_entries.flow
        result: Any = await manager.async_init(handler, context={"source": SOURCE_USER})
        try:
            for index, step in enumerate(steps):
                if result["type"] not in OPEN:
                    raise engine.ApiError(
                        f"the flow ended at step {index + 1} with {result['type']}: "
                        f"{result.get('reason')}"
                    )
                if not create and index == len(steps) - 1:
                    schema = result.get("data_schema")
                    if schema is not None:
                        schema(step)
                    return result
                result = await manager.async_configure(result["flow_id"], step)
                if result["type"] is FlowResultType.FORM and result.get("errors"):
                    raise engine.ApiError(
                        f"the form {result.get('step_id')} gives {result['errors']}"
                    )
            return result
        finally:
            try:
                manager.async_abort(result["flow_id"])
            except UnknownFlow:
                # The flow ended, so nothing is in progress.
                pass

    async def flow_check(self, handler: str, steps: list[dict[str, Any]]) -> list[str]:
        try:
            await self._walk(handler, steps, create=False)
            if handler == "template" and steps[0].get("next_step_id") == "sensor":
                # The sensor form checks the unit and the state class after its schema.
                from homeassistant.components.template import (
                    config_flow as template_flow,
                )

                template_flow._validate_unit(steps[1])
                template_flow._validate_state_class(steps[1])
        except InvalidData as error:
            return [str(error.schema_errors)]
        except probatio.Invalid as error:
            return [str(error)]
        except (engine.ApiError, HomeAssistantError) as error:
            return [str(error)]
        return []

    async def flow_create(
        self, handler: str, steps: list[dict[str, Any]]
    ) -> dict[str, Any]:
        try:
            result = await self._walk(handler, steps, create=True)
        except InvalidData as error:
            raise engine.ApiError(
                f"the form refuses the values: {error.schema_errors}"
            ) from error
        except (probatio.Invalid, HomeAssistantError) as error:
            raise engine.ApiError(str(error)) from error
        if result["type"] is not FlowResultType.CREATE_ENTRY:
            raise engine.ApiError(
                f"the flow ended with {result['type']}: "
                f"{result.get('reason') or result.get('errors')}"
            )
        entry_id: str = result["result"].entry_id
        # The entity of a new entry can come a moment later.
        for _ in range(ENTITY_TRIES):
            entity_id = self.entry_entity(entry_id)
            if entity_id is not None:
                return {"entry_id": entry_id, "entity_id": entity_id}
            await asyncio.sleep(ENTITY_WAIT)
        raise engine.EntryWithoutEntity(entry_id)

    def entry_entity(self, entry_id: str) -> str | None:
        if self.hass.config_entries.async_get_entry(entry_id) is None:
            return None
        entries = er.async_entries_for_config_entry(self._registry, entry_id)
        return entries[0].entity_id if len(entries) == 1 else None

    def has_entry(self, entry_id: str) -> bool:
        return self.hass.config_entries.async_get_entry(entry_id) is not None

    async def remove_entry(self, entry_id: str) -> None:
        try:
            await self.hass.config_entries.async_remove(entry_id)
        except HomeAssistantError as error:
            raise engine.ApiError(str(error)) from error

    def remove_entity(self, entity_id: str) -> None:
        self._registry.async_remove(entity_id)

    def rename_entity(self, entity_id: str, new_id: str) -> None:
        try:
            self._registry.async_update_entity(entity_id, new_entity_id=new_id)
        except (ValueError, KeyError, HomeAssistantError) as error:
            raise engine.ApiError(
                f"{entity_id} cannot take the ID {new_id}: {error}"
            ) from error

    def move_entity(
        self, entity_id: str, platform: str, entry_id: str, unique_id: str
    ) -> None:
        # Core looks for an equal unique ID only in the entry's old platform
        # (helpers/entity_registry.py lines 2163 to 2171 in 2026.12.0b3), so the new
        # platform is checked here.
        domain = entity_id.split(".", 1)[0]
        holder = self._registry.async_get_entity_id(domain, platform, unique_id)
        if holder is not None and holder != entity_id:
            raise engine.ApiError(f"{holder} holds the unique ID {unique_id} already")
        try:
            self._registry.async_update_entity_platform(
                entity_id,
                platform,
                new_config_entry_id=entry_id,
                new_unique_id=unique_id,
            )
        except (ValueError, KeyError, HomeAssistantError) as error:
            raise engine.ApiError(
                f"{entity_id} cannot move to the entry {entry_id}: {error}"
            ) from error

    async def reload_entry(self, entry_id: str) -> None:
        try:
            loaded = await self.hass.config_entries.async_reload(entry_id)
        except HomeAssistantError as error:
            raise engine.ApiError(str(error)) from error
        if not loaded:
            raise engine.ApiError(f"the entry {entry_id} does not load after a reload")

    def apply_settings(self, entity_id: str, settings: dict[str, Any]) -> None:
        changes: dict[str, Any] = {
            key: settings[key]
            for key in ("name", "icon", "area_id", "device_class", "categories")
            if key in settings
        }
        if "labels" in settings:
            changes["labels"] = set(settings["labels"])
        if "aliases" in settings:
            changes["aliases"] = er._deserialize_aliases(settings["aliases"])
        if "hidden_by" in settings:
            changes["hidden_by"] = (
                er.RegistryEntryHider(settings["hidden_by"])
                if settings["hidden_by"]
                else None
            )
        try:
            if changes:
                self._registry.async_update_entity(entity_id, **changes)
            for domain, options in (settings.get("options") or {}).items():
                self._registry.async_update_entity_options(entity_id, domain, options)
        except (ValueError, KeyError, HomeAssistantError) as error:
            raise engine.ApiError(
                f"the settings of {entity_id} do not apply: {error}"
            ) from error

    def read_settings(self, entity_id: str) -> dict[str, Any]:
        entry = self.registry_entry(entity_id) or {}
        return {key: entry.get(key) for key in engine.SETTINGS}

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)

    async def io(self, function: Callable[..., Any], *arguments: Any) -> Any:
        return await self.hass.async_add_executor_job(function, *arguments)
