"""The category of an entity: what a tool reads, and how it sets one.

Home Assistant keeps the categories in its category registry, one set for each scope,
and the registry entry of an entity holds the ID of its category for each scope. The
module category_names holds the scopes and how a name finds a category. A tool sets a
category as the UI does: it makes a category of a new name, and it changes the one
scope of the entity's categories.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import datetime
from typing import Any

from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import category_registry as cr, entity_registry as er

from .category_names import NoScope, find_category, scope_of
from .const import DOMAIN
from .definitions import WriteRefused
from .items import write_code
from .records import RECORD_FOLDER, record, record_name, write_record

# The kind of item in a record file and in its name.
RECORD_KIND = "category"


@dataclass(frozen=True, slots=True)
class CategoryChange:
    """What one call would change for one entity."""

    entity_id: str
    scope: str
    # The name of the entity's category now and after. None stands for no category.
    now: str | None
    new: str | None
    # The ID of the category after the change. None stands for no category, and for a
    # category that the change makes.
    new_id: str | None
    # True when no category of the new name exists yet.
    makes_category: bool
    # The change code of this change.
    code: str


@dataclass(frozen=True, slots=True)
class CategoryApplied:
    """A change of a category that is made."""

    entity_id: str
    scope: str
    before: str | None
    # The name of the category that the entity holds after the change, or None.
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


def plan(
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
        change = plan(hass, entity_id, name, given_scope)
        if code != change.code:
            raise WriteRefused(
                "The change code is not the code of this change. Either the category "
                "of the entity or the categories of the scope changed after the dry "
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
        new_id = change.new_id
        if change.makes_category and change.new is not None:
            try:
                new_id = (
                    cr.async_get(hass)
                    .async_create(name=change.new, scope=change.scope)
                    .category_id
                )
            except ValueError as error:
                raise WriteRefused(
                    f"Home Assistant refused the new category: {error}"
                ) from error
        registry = er.async_get(hass)
        entry = registry.async_get(entity_id)
        assert entry is not None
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
