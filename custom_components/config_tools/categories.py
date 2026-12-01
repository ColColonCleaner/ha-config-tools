"""The category of an entity: what a tool reads, and how it sets one.

Home Assistant keeps the categories in its category registry, one set for each scope,
and the registry entry of an entity holds the ID of its category for each scope. The
module category_names holds the scopes and how a name finds a category. A tool sets a
category as the UI does: it makes a category with a new name, and it changes one
scope in the entity's categories.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import datetime
from typing import Any

from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import category_registry as cr, entity_registry as er
from homeassistant.loader import IntegrationNotFound, async_get_integration

from .category_names import HELPERS, NoScope, find_category, scope_of
from .const import DOMAIN
from .definitions import WriteRefused
from .helper_kinds import KINDS
from .items import write_code
from .records import RECORD_FOLDER, record, record_name, remove_record, write_record

# The kind of item in a record file and in its name.
RECORD_KIND = "category"


@dataclass(frozen=True, slots=True)
class CategoryChange:
    """What one call would change for one entity."""

    entity_id: str
    scope: str
    # The entity's category name now and after. None stands for no category.
    now: str | None
    new: str | None
    # The category ID that the entity holds in this scope now, or None.
    now_id: str | None
    # The category's ID after the change. None stands for no category, and for a
    # category that the change makes.
    new_id: str | None
    # True when no category with the new name exists yet.
    makes_category: bool
    # The change code of this change.
    code: str


@dataclass(frozen=True, slots=True)
class CategoryApplied:
    """A change of a category that is made."""

    entity_id: str
    scope: str
    before: str | None
    # The category name that the entity holds after the change, or None.
    after: str | None
    # True when that category is the one that the call asked for.
    as_asked: bool
    made_category: bool
    record_path: str


def _lock(hass: HomeAssistant) -> asyncio.Lock:
    """Return the one lock of this integration for the categories."""
    lock: asyncio.Lock = hass.data.setdefault(DOMAIN, {}).setdefault(
        f"{RECORD_KIND}_lock", asyncio.Lock()
    )
    return lock


def _name(hass: HomeAssistant, scope: str, category_id: str | None) -> str | None:
    """Return the name of a category of a scope, or None for no category."""
    if category_id is None:
        return None
    category = cr.async_get(hass).async_get_category(
        scope=scope, category_id=category_id
    )
    # An entity can hold the ID of a category that is deleted.
    return category.name if category else f"a deleted category ({category_id})"


async def _async_on_helpers_page(hass: HomeAssistant, entry: Any) -> bool:
    """Return True when the UI's helpers page lists the entity.

    The page lists each entity whose domain is a helper domain, such as input_boolean,
    and each entity whose platform is a helper integration, such as template
    (frontend 20261028.5, src/panels/config/helpers/const.ts and
    ha-config-helpers.ts, finding C7).
    """
    if entry.entity_id.partition(".")[0] in KINDS:
        return True
    try:
        integration = await async_get_integration(hass, entry.platform)
    except IntegrationNotFound:
        return False
    return bool(integration.integration_type == "helper")


async def async_plan(
    hass: HomeAssistant, entity_id: str, name: str, given_scope: str | None
) -> CategoryChange:
    """Return what the call would change, and change nothing.

    The empty name takes the entity out of its category.
    """
    entry = er.async_get(hass).async_get(entity_id)
    if entry is None:
        raise WriteRefused(
            f"The entity {entity_id} has no entry in the entity registry, so it "
            "takes no category."
        )
    try:
        scope = scope_of(entity_id, given_scope)
    except NoScope as error:
        raise WriteRefused(str(error)) from error
    if scope == HELPERS and not await _async_on_helpers_page(hass, entry):
        raise WriteRefused(
            f"The UI's helpers page does not list {entity_id}, so a category in the "
            "scope helpers would never show. That page lists the helper domains, such "
            "as input_boolean, and each entity whose platform is a helper "
            "integration, such as template."
        )
    now_id: str | None = entry.categories.get(scope)
    now = _name(hass, scope, now_id)
    wanted = name.strip()
    new: str | None = None
    new_id: str | None = None
    makes_category = False
    if wanted:
        listed = [
            {"category_id": category.category_id, "name": category.name}
            for category in cr.async_get(hass).async_list_categories(scope=scope)
        ]
        found = find_category(listed, wanted)
        makes_category = found is None
        new = wanted if found is None else str(found["name"])
        new_id = None if found is None else str(found["category_id"])
    code = write_code(
        {"entity_id": entity_id, "scope": scope, "now": now_id},
        {"name": new, "id": new_id},
    )
    return CategoryChange(
        entity_id=entity_id,
        scope=scope,
        now=now,
        new=new,
        now_id=now_id,
        new_id=new_id,
        makes_category=makes_category,
        code=code,
    )


async def async_apply(
    hass: HomeAssistant,
    entity_id: str,
    name: str,
    given_scope: str | None,
    code: str,
    *,
    tool: str,
    context: Context | None,
) -> CategoryApplied:
    """Make the change, when the code is the change code of this change."""
    async with _lock(hass):
        change = await async_plan(hass, entity_id, name, given_scope)
        if code != change.code:
            raise WriteRefused(
                "The change code is not the code of this change. Either the entity's "
                "category or the scope's categories changed after the dry "
                "run, or this call names other values than the dry run. Make a new "
                "dry run, and use its change code."
            )
        time = datetime.datetime.now(datetime.UTC)
        before: dict[str, Any] = {"scope": change.scope, "category": change.now}
        after: dict[str, Any] = {"scope": change.scope, "category": change.new}
        content = record(
            time=time,
            tool=tool,
            user_id=context.user_id if context else None,
            kind=RECORD_KIND,
            key=entity_id,
            before=before,
            after=after,
        )
        record_path: str = await hass.async_add_executor_job(
            write_record,
            hass.config.path(*RECORD_FOLDER),
            record_name(time, RECORD_KIND, entity_id),
            content,
        )
        # The record write waits in the executor, and the UI can change the entity
        # meanwhile (finding C1). From this read to the registry update, no step waits.
        registry = er.async_get(hass)
        entry = registry.async_get(entity_id)
        if entry is None or entry.categories.get(change.scope) != change.now_id:
            await hass.async_add_executor_job(remove_record, record_path)
            raise WriteRefused(
                "The entity or its category changed while the tool wrote its record, "
                "so the tool changed nothing. Make a new dry run, and use its change "
                "code."
            )
        new_id = change.new_id
        if change.makes_category and change.new is not None:
            try:
                new_id = (
                    cr.async_get(hass)
                    .async_create(name=change.new, scope=change.scope)
                    .category_id
                )
            except ValueError as error:
                # Core checks the name before it makes the category, so nothing
                # changed, and the record goes.
                await hass.async_add_executor_job(remove_record, record_path)
                raise WriteRefused(
                    f"Home Assistant refused the new category: {error}"
                ) from error
        # The entry holds one category for each scope. Only this scope changes.
        categories = dict(entry.categories)
        if new_id is None:
            categories.pop(change.scope, None)
        else:
            categories[change.scope] = new_id
        registry.async_update_entity(entity_id, categories=categories)
        held = registry.async_get(entity_id)
        after_id: str | None = held.categories.get(change.scope) if held else None
    return CategoryApplied(
        entity_id=entity_id,
        scope=change.scope,
        before=change.now,
        after=_name(hass, change.scope, after_id),
        as_asked=after_id == new_id,
        made_category=change.makes_category,
        record_path=record_path,
    )
