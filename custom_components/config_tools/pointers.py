"""A path into a JSON document, and three changes of it, with no import from Home Assistant.

The path is a JSON Pointer of RFC 6901: the empty text for the whole document, or one
`/` and one token for each step, such as `/views/2/cards/0`. In a token, `~1` stands for
`/` and `~0` stands for `~`. A token of a list is the index of an element.

A change is one JSON Patch operation, RFC 6902, and its kind is `add`, `remove` or
`replace`. That RFC's kinds `move`, `copy` and `test` are not here. A list's
operations apply in their order, each one to the previous one's result.

None stands for a document that does not exist, which RFC 6902 does not know. A
`remove` on the whole document leaves None, and only an `add` on the whole document
fits None.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import copy
import re
from typing import Any

# The three kinds of operation, and whether a kind needs a value.
OPERATIONS: dict[str, bool] = {"add": True, "remove": False, "replace": True}
# The token that stands for the place after the last element of a list, in an `add`.
AFTER_LAST = "-"
# A token is wrong when a `~` in it is not the start of `~0` or `~1`.
_WRONG_ESCAPE = re.compile(r"~(?![01])")
# The index of a list element: `0`, or digits with no leading zero.
_INDEX = re.compile(r"0|[1-9][0-9]*")


class PointerError(ValueError):
    """A path or an operation does not fit the document, and the message says why."""


def tokens(pointer: str) -> list[str]:
    """Return the tokens of a pointer, each with its two escapes turned back."""
    if pointer == "":
        return []
    if not pointer.startswith("/"):
        raise PointerError(
            f"The path {pointer!r} is no JSON Pointer: it is not empty, and it does "
            "not start with '/'."
        )
    found = pointer[1:].split("/")
    for token in found:
        if _WRONG_ESCAPE.search(token):
            raise PointerError(
                f"The path {pointer!r} holds a '~' that is not the start of '~0' or '~1'."
            )
    return [token.replace("~1", "/").replace("~0", "~") for token in found]


def pointer_of(steps: Sequence[str | int]) -> str:
    """Return the pointer of these steps, with the two escapes in each token."""
    return "".join(
        "/" + str(step).replace("~", "~0").replace("/", "~1") for step in steps
    )


def _index(token: str, length: int, pointer: str, *, for_add: bool) -> int:
    """Return the index that a token names in a list of this length.

    An `add` can also name the place after the last element, by its number or by `-`.
    """
    if for_add and token == AFTER_LAST:
        return length
    if not _INDEX.fullmatch(token):
        raise PointerError(
            f"The path {pointer!r} names the element {token!r} of a list, and an index "
            "is a number with no leading zero."
        )
    index = int(token)
    if index > (length if for_add else length - 1):
        raise PointerError(
            f"The path {pointer!r} names the element {index} of a list that holds "
            f"{length} element(s)."
        )
    return index


def _step(value: Any, token: str, pointer: str) -> Any:
    """Return the member or the element that a token names in a value that exists."""
    if isinstance(value, Mapping):
        if token not in value:
            raise PointerError(
                f"The path {pointer!r} names the key {token!r}, which its object "
                "does not hold."
            )
        return value[token]
    if isinstance(value, list):
        return value[_index(token, len(value), pointer, for_add=False)]
    raise PointerError(
        f"The path {pointer!r} goes through a value that is no object and no list, "
        f"at the step {token!r}."
    )


def resolve(document: Any, pointer: str) -> Any:
    """Return the value that the pointer names in the document."""
    value = document
    for token in tokens(pointer):
        value = _step(value, token, pointer)
    return value


def _parent(document: Any, pointer: str) -> tuple[Any, str]:
    """Return the value that holds the pointer's target, and the last token."""
    steps = tokens(pointer)
    value = document
    for token in steps[:-1]:
        value = _step(value, token, pointer)
    if not isinstance(value, (dict, list)):
        raise PointerError(
            f"The path {pointer!r} names a place in a value that is no object and no list."
        )
    return value, steps[-1]


def _checked(operation: Any, number: int) -> tuple[str, str, Any]:
    """Return the kind, the path and the value of one operation, or refuse it."""
    if not isinstance(operation, Mapping):
        raise PointerError(f"Operation {number} is no object.")
    kind = operation.get("op")
    # A kind that is no text, such as a list, has no hash (finding C6).
    if not isinstance(kind, str) or kind not in OPERATIONS:
        raise PointerError(
            f"Operation {number} has the kind {kind!r}. The kinds are "
            f"{', '.join(OPERATIONS)}."
        )
    path = operation.get("path")
    if not isinstance(path, str):
        raise PointerError(f"Operation {number} has no path that is a text.")
    if OPERATIONS[kind] and "value" not in operation:
        raise PointerError(f"Operation {number}, a {kind}, has no value.")
    return kind, path, copy.deepcopy(operation.get("value"))


def _apply_one(document: Any, kind: str, path: str, value: Any) -> Any:
    """Return the document after one operation. The document itself can change."""
    if path == "":
        if kind in ("remove", "replace") and document is None:
            raise PointerError(f"A {kind} on the whole document needs a document.")
        if kind == "remove":
            return None
        if value is None:
            raise PointerError(
                "The whole document cannot be null. To delete the stored "
                "configuration, remove the path ''."
            )
        return value
    parent, token = _parent(document, path)
    if isinstance(parent, list):
        index = _index(token, len(parent), path, for_add=kind == "add")
        if kind == "add":
            parent.insert(index, value)
        elif kind == "remove":
            del parent[index]
        else:
            parent[index] = value
        return document
    if kind != "add" and token not in parent:
        raise PointerError(
            f"The path {path!r} names the key {token!r}, which its object does not hold."
        )
    if kind == "remove":
        del parent[token]
    else:
        parent[token] = value
    return document


def _now(document: Any, kind: str, path: str) -> Any:
    """Return what the path holds before an operation, or None for a new place."""
    if kind == "add":
        try:
            parent, token = _parent(document, path) if path else (None, "")
        except PointerError:
            return None
        if isinstance(parent, dict) and token in parent:
            return copy.deepcopy(parent[token])
        return copy.deepcopy(document) if path == "" else None
    return copy.deepcopy(resolve(document, path))


def changes(
    document: Any, operations: Sequence[Any]
) -> tuple[Any, list[dict[str, Any]]]:
    """Return the document after the operations, and what each operation changed.

    The given document stays as it is. Each list entry holds the kind, the path,
    the value at the path before the operation and the value after it. None stands for
    a place that holds nothing. An operation that does not fit refuses the whole list.
    """
    if not operations:
        raise PointerError("The list of operations is empty.")
    result = copy.deepcopy(document)
    done: list[dict[str, Any]] = []
    for number, operation in enumerate(operations, start=1):
        kind, path, value = _checked(operation, number)
        if result is None and path != "":
            raise PointerError(
                f"Operation {number} names the path {path!r}, and no document exists "
                "at that step."
            )
        try:
            before = _now(result, kind, path)
            result = _apply_one(result, kind, path, value)
        except PointerError as error:
            raise PointerError(f"Operation {number}: {error}") from error
        done.append(
            {
                "op": kind,
                "path": path,
                "now": before,
                "new": None if kind == "remove" else copy.deepcopy(value),
            }
        )
    return result, done


def _count(value: Any) -> int:
    return len(value) if isinstance(value, list) else 0


def outline(config: Any) -> dict[str, Any]:
    """Return a short description of a dashboard's configuration.

    It names each top-level key, and each view with its pointer, its title, its
    URL path, its type, and its number of sections, cards and badges.
    """
    if not isinstance(config, Mapping):
        return {"keys": [], "views": []}
    views: list[dict[str, Any]] = []
    listed = config.get("views")
    for index, view in enumerate(listed if isinstance(listed, list) else []):
        entry: dict[str, Any] = {"pointer": pointer_of(["views", index])}
        if isinstance(view, Mapping):
            for key in ("title", "path", "type", "icon", "strategy"):
                if key in view:
                    entry[key] = view[key]
            for key in ("sections", "cards", "badges"):
                entry[key] = _count(view.get(key))
        views.append(entry)
    return {"keys": list(config), "views": views}
