"""The category of an item: its scope and its name, with no import from Home Assistant.

The UI shows a category on four of its pages, and each page has its own set of
categories, which Home Assistant names a scope: `automation`, `script`, `scene` and
`helpers`. An entity holds at most one category for each scope. A caller names a
category by its name, as the UI shows it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

# The helpers page's scope. A helper's entity has any domain.
HELPERS = "helpers"
# The scopes whose name is the domain of their entities.
DOMAIN_SCOPES: tuple[str, ...] = ("automation", "script", "scene")
SCOPES: tuple[str, ...] = (*DOMAIN_SCOPES, HELPERS)


class NoScope(Exception):
    """The scope is no scope that the UI shows."""


def scope_of(entity_id: str, given: str | None) -> str:
    """Return the scope for an entity: the given one, or the one of its domain.

    An automation, a script and a scene have their domain's scope. Each other
    entity has the helpers scope.
    """
    domain = entity_id.partition(".")[0]
    scope = given or (domain if domain in DOMAIN_SCOPES else HELPERS)
    if scope not in SCOPES:
        raise NoScope(
            f"The UI shows no category scope {scope!r}. The scopes are "
            f"{', '.join(SCOPES)}."
        )
    if scope in DOMAIN_SCOPES and scope != domain:
        raise NoScope(
            f"The scope {scope} is for an entity in the domain {scope}, and "
            f"{entity_id} is none."
        )
    if scope == HELPERS and domain in DOMAIN_SCOPES:
        # The UI's helpers page does not list such an entity, so its category in this
        # scope never shows (finding C7).
        raise NoScope(
            f"{entity_id} takes the scope {domain}. The UI's helpers page does not "
            "list it."
        )
    return scope


def find_category(
    categories: Sequence[Mapping[str, Any]], name: str
) -> Mapping[str, Any] | None:
    """Return the category with this name, or None.

    Each category is a mapping with `name`. Home Assistant takes two names as the same
    one when they differ only in their letter case, so this search does too.
    """
    wanted = name.strip().casefold()
    for category in categories:
        # A name made in the UI can keep spaces at its ends, and core's own check of a
        # new name strips nothing, so the search strips both sides.
        if str(category["name"]).strip().casefold() == wanted:
            return category
    return None
