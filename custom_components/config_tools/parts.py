"""Find parts of a dashboard configuration by what they hold, with no import from Home Assistant.

A part is a view, a section, a card or a badge. A view is an element in the top list
`views`. At any depth below it, a section is an element of a list `sections`, a badge an
element of a list `badges`, and a card an element of a list `cards` or the value of a key
`card`, as a stack card and a conditional card hold their cards. A part's own content is
the part without the parts inside it. So a stack card does not match for a value that one
of its cards holds, and each match names the part that holds the value itself.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
import json
import re
from typing import Any

from .pointers import pointer_of

KINDS = ("view", "section", "card", "badge")
# The keys whose list elements are parts, with the kind of each element.
_LIST_KINDS = {"sections": "section", "cards": "card", "badges": "badge"}
# The key whose value is one card.
_ONE_CARD = "card"
# An entity ID: the domain, a dot and the object ID.
_ENTITY_ID = re.compile(r"^([a-z0-9_]+)\.[a-z0-9_]+$")


@dataclass(frozen=True, slots=True)
class Part:
    """One part of a configuration, where it sits, and what it is."""

    pointer: str
    kind: str
    value: Any
    view: int
    view_title: str | None


@dataclass(frozen=True, slots=True)
class Filters:
    """What a part must hold to match. Each filter that is set must hold."""

    entities: frozenset[str] = frozenset()
    domains: frozenset[str] = frozenset()
    types: frozenset[str] = frozenset()
    kinds: frozenset[str] = frozenset()
    key: str | None = None
    has_value: bool = False
    value: Any = None
    text: str | None = None


def value_of(text: str) -> Any:
    """Return a value that a caller gave as text: a JSON value, or else the text itself.

    So `true` is a truth value, `5` a number, and `mdi:fan` a text.
    """
    try:
        return json.loads(text)
    except ValueError:
        return text


def _is_part_list(key: Any, item: Any) -> bool:
    return key in _LIST_KINDS and isinstance(item, list)


def _is_one_card(key: Any, item: Any) -> bool:
    return key == _ONE_CARD and isinstance(item, Mapping)


def _walk(
    value: Any, steps: list[str | int], kind: str, view: int, title: str | None
) -> Iterator[Part]:
    yield Part(pointer_of(steps), kind, value, view, title)
    yield from _inside(value, steps, view, title)


def _inside(
    value: Any, steps: list[str | int], view: int, title: str | None
) -> Iterator[Part]:
    """Yield each part inside a value, at any depth."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            if _is_part_list(key, item):
                for index, element in enumerate(item):
                    yield from _walk(
                        element, [*steps, key, index], _LIST_KINDS[key], view, title
                    )
            elif _is_one_card(key, item):
                yield from _walk(item, [*steps, key], "card", view, title)
            else:
                yield from _inside(item, [*steps, str(key)], view, title)
    elif isinstance(value, list):
        for index, element in enumerate(value):
            yield from _inside(element, [*steps, index], view, title)


def parts(config: Any) -> Iterator[Part]:
    """Yield each part of a dashboard configuration, view by view, in document order."""
    views = config.get("views") if isinstance(config, Mapping) else None
    if not isinstance(views, list):
        return
    for index, view in enumerate(views):
        title = view.get("title") if isinstance(view, Mapping) else None
        yield from _walk(
            view,
            ["views", index],
            "view",
            index,
            title if isinstance(title, str) else None,
        )


def own(value: Any) -> Any:
    """Return a part without the parts inside it."""
    if isinstance(value, Mapping):
        return {
            key: own(item)
            for key, item in value.items()
            if not _is_part_list(key, item) and not _is_one_card(key, item)
        }
    if isinstance(value, list):
        return [own(item) for item in value]
    return value


def _leaves(value: Any) -> Iterator[Any]:
    if isinstance(value, Mapping):
        for item in value.values():
            yield from _leaves(item)
    elif isinstance(value, list):
        for item in value:
            yield from _leaves(item)
    else:
        yield value


def _pairs(value: Any) -> Iterator[tuple[Any, Any]]:
    if isinstance(value, Mapping):
        for key, item in value.items():
            yield key, item
            yield from _pairs(item)
    elif isinstance(value, list):
        for item in value:
            yield from _pairs(item)


def part_type(part: Part) -> str | None:
    """Return a part's type, such as `tile` or `custom:example-card`, or None."""
    found = part.value.get("type") if isinstance(part.value, Mapping) else None
    return found if isinstance(found, str) else None


def matches(part: Part, filters: Filters) -> bool:
    """Return whether a part's own content passes each filter that is set."""
    if filters.kinds and part.kind not in filters.kinds:
        return False
    if filters.types and part_type(part) not in filters.types:
        return False
    mine = own(part.value)
    texts = [leaf for leaf in _leaves(mine) if isinstance(leaf, str)]
    if filters.entities and not filters.entities.intersection(texts):
        return False
    if filters.domains and not any(
        (found := _ENTITY_ID.match(text)) and found.group(1) in filters.domains
        for text in texts
    ):
        return False
    if filters.key is not None:
        values = [item for key, item in _pairs(mine) if key == filters.key]
        if not values:
            return False
        if filters.has_value and filters.value not in values:
            return False
    if filters.text is not None:
        dumped = json.dumps(mine, ensure_ascii=False, default=str).casefold()
        if filters.text.casefold() not in dumped:
            return False
    return True


def view_wanted(part: Part, views: Sequence[str]) -> bool:
    """Return whether a part's view is one that the caller named.

    A name is a view's pointer, such as `/views/2`, or its title, with no regard to case.
    No name means each view.
    """
    if not views:
        return True
    pointer = f"/views/{part.view}"
    title = (part.view_title or "").casefold()
    return any(
        name == pointer or (title and name.casefold() == title) for name in views
    )


def find(config: Any, filters: Filters, views: Sequence[str] = ()) -> list[Part]:
    """Return each part of a configuration in the named views that matches the filters."""
    return [
        part
        for part in parts(config)
        if view_wanted(part, views) and matches(part, filters)
    ]
