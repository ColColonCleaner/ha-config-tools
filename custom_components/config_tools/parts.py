"""Find parts of a configuration by what they hold, with no import from Home Assistant.

A layout says where a configuration holds its parts, by the key that holds them: each
element of a list under such a key, a mapping under such a key, or each value of a
mapping under such a key, which its key names. A part's own content is the part without
the parts inside it. So a part does not match for a value that one of its inner parts
holds, and each match names the part that holds the value itself.

A dashboard's layout: a view is an element in the top list `views`. At any depth below
it, a section is an element of a list `sections`, a badge an element of a list
`badges`, and a card an element of a list `cards` or the value of a key `card`, as a
stack card and a conditional card hold their cards. The module config_parts gives the
layouts for automations, scripts, scenes and blueprints.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
import json
import re
from typing import Any

from .pointers import pointer_of

KINDS = ("view", "section", "card", "badge")
# An entity ID: the domain, a dot and the object ID.
_ENTITY_ID = re.compile(r"^([a-z0-9_]+)\.[a-z0-9_]+$")


@dataclass(frozen=True, slots=True)
class Layout:
    """Where a configuration holds its parts, with the kind of part under each key.

    `lists`: each element of a list under the key is a part. `ones`: a mapping under the
    key is one part. `keyed`: each value of a mapping under the key is a part, and the
    value's key is the part's name. `within`: the layout inside a part of a kind, where
    it is not this layout.
    """

    lists: Mapping[str, str] = field(default_factory=dict)
    ones: Mapping[str, str] = field(default_factory=dict)
    keyed: Mapping[str, str] = field(default_factory=dict)
    within: Mapping[str, Layout] = field(default_factory=dict)

    def inside(self, kind: str) -> Layout:
        """Return the layout that applies inside a part of this kind."""
        return self.within.get(kind, self)


DASHBOARD = Layout(
    lists={"sections": "section", "cards": "card", "badges": "badge"},
    ones={"card": "card"},
)


@dataclass(frozen=True, slots=True)
class Part:
    """One part of a configuration, where it sits, and what it is.

    A dashboard's part knows its view. A part under a `keyed` key has its key as name.
    """

    pointer: str
    kind: str
    value: Any
    view: int | None = None
    view_title: str | None = None
    name: str | None = None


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


def _is_part(key: Any, item: Any, layout: Layout) -> bool:
    """Return whether the value under a key holds parts, by the layout."""
    if key in layout.lists and isinstance(item, list):
        return True
    return (key in layout.ones or key in layout.keyed) and isinstance(item, Mapping)


def walk(
    value: Any,
    layout: Layout,
    kind: str,
    steps: Sequence[str | int] = (),
    *,
    name: str | None = None,
    view: int | None = None,
    view_title: str | None = None,
) -> Iterator[Part]:
    """Yield a part, then each part inside it at any depth, in document order.

    `layout` is the whole configuration's layout. A part's content takes the layout
    that `Layout.inside` gives for the part's kind.
    """
    yield Part(pointer_of(steps), kind, value, view, view_title, name)
    yield from _inside(
        value, list(steps), layout, layout.inside(kind), view, view_title
    )


def _inside(
    value: Any,
    steps: list[str | int],
    root: Layout,
    layout: Layout,
    view: int | None,
    title: str | None,
) -> Iterator[Part]:
    """Yield each part inside a value, at any depth."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            if key in layout.lists and isinstance(item, list):
                for index, element in enumerate(item):
                    yield from walk(
                        element,
                        root,
                        layout.lists[key],
                        [*steps, key, index],
                        view=view,
                        view_title=title,
                    )
            elif key in layout.ones and isinstance(item, Mapping):
                yield from walk(
                    item,
                    root,
                    layout.ones[key],
                    [*steps, key],
                    view=view,
                    view_title=title,
                )
            elif key in layout.keyed and isinstance(item, Mapping):
                for name, element in item.items():
                    yield from walk(
                        element,
                        root,
                        layout.keyed[key],
                        [*steps, key, str(name)],
                        name=str(name),
                        view=view,
                        view_title=title,
                    )
            else:
                yield from _inside(item, [*steps, str(key)], root, layout, view, title)
    elif isinstance(value, list):
        for index, element in enumerate(value):
            yield from _inside(element, [*steps, index], root, layout, view, title)


def parts(config: Any) -> Iterator[Part]:
    """Yield each part of a dashboard configuration, view by view, in document order."""
    views = config.get("views") if isinstance(config, Mapping) else None
    if not isinstance(views, list):
        return
    for index, view in enumerate(views):
        title = view.get("title") if isinstance(view, Mapping) else None
        yield from walk(
            view,
            DASHBOARD,
            "view",
            ["views", index],
            view=index,
            view_title=title if isinstance(title, str) else None,
        )


def own(value: Any, layout: Layout = DASHBOARD) -> Any:
    """Return a value without the parts inside it, by a layout."""
    if isinstance(value, Mapping):
        return {
            key: own(item, layout)
            for key, item in value.items()
            if not _is_part(key, item, layout)
        }
    if isinstance(value, list):
        return [own(item, layout) for item in value]
    return value


def content(part: Part, layout: Layout = DASHBOARD) -> Any:
    """Return a part's own content, by the layout that applies inside its kind."""
    return own(part.value, layout.inside(part.kind))


def _leaves(value: Any) -> Iterator[Any]:
    if isinstance(value, Mapping):
        for item in value.values():
            yield from _leaves(item)
    elif isinstance(value, list):
        for item in value:
            yield from _leaves(item)
    else:
        yield value


def pairs(value: Any) -> Iterator[tuple[Any, Any]]:
    """Yield each key in each mapping of a value, at any depth, with its value."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            yield key, item
            yield from pairs(item)
    elif isinstance(value, list):
        for item in value:
            yield from pairs(item)


def part_type(part: Part) -> str | None:
    """Return a part's type, such as `tile` or `custom:example-card`, or None."""
    found = part.value.get("type") if isinstance(part.value, Mapping) else None
    return found if isinstance(found, str) else None


def matches(part: Part, filters: Filters, layout: Layout = DASHBOARD) -> bool:
    """Return whether a part's own content passes each filter that is set.

    A part's name counts as a text that it holds, such as a scene's entity ID.
    """
    if filters.kinds and part.kind not in filters.kinds:
        return False
    if filters.types and part_type(part) not in filters.types:
        return False
    mine = content(part, layout)
    texts = [leaf for leaf in _leaves(mine) if isinstance(leaf, str)]
    if part.name is not None:
        texts.append(part.name)
    if filters.entities and not filters.entities.intersection(texts):
        return False
    if filters.domains and not any(
        (found := _ENTITY_ID.match(text)) and found.group(1) in filters.domains
        for text in texts
    ):
        return False
    if filters.key is not None:
        values = [item for key, item in pairs(mine) if key == filters.key]
        if not values:
            return False
        if filters.has_value and filters.value not in values:
            return False
    if filters.text is not None:
        dumped = json.dumps(mine, ensure_ascii=False, default=str)
        if part.name is not None:
            dumped = f"{part.name} {dumped}"
        if filters.text.casefold() not in dumped.casefold():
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
    """Return each part of a dashboard in the named views that matches the filters."""
    return [
        part
        for part in parts(config)
        if view_wanted(part, views) and matches(part, filters)
    ]
