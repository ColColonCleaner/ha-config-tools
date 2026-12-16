"""The mask of credential values in data that a tool returns, with no import from Home
Assistant.

A value is a credential by the name of its key, such as password or api_key, and the
tool shows it as MASK. Each other text passes a text mask, such as core's log mask,
which hides a value inside a text, such as a bearer token. A change that takes data
back gives each masked value its value now, where the place of that value is clear.
"""

from __future__ import annotations

from collections.abc import Callable
import re
from typing import Any

MASK = "***"
# The key names whose value is a credential. Core's log mask matches token, password,
# passwd, secret and api key (components/system_log/llm.py of 2026.12.2). This list adds
# the names that an app's options or an MQTT discovery payload use for a credential, and
# code, the key in which the actions of alarm_control_panel and lock take a code
# (ATTR_CODE in homeassistant/const.py).
SECRET_KEY = re.compile(
    r"token|passw(?:or)?d|passphrase|secret|api[_-]?key|private|credential"
    r"|(?:^|[_-])(?:key|pin|psk|code)$",
    re.IGNORECASE,
)
# A value that names an entry of secrets.yaml holds no secret itself.
SECRET_REFERENCE = "!secret "
# The shortest hidden value that `scrub` replaces in a text. A shorter value would
# replace parts of other words.
SCRUB_LENGTH = 4
# The part of a validation message that repeats the refused value, as voluptuous's
# humanize_error writes it.
GOT = re.compile(r"\. Got .*$", re.MULTILINE)

TextMask = Callable[[str], str]


class MaskError(Exception):
    """A change holds a masked value at a place whose value now is not clear."""


def secret_key(key: Any) -> bool:
    """Return whether a key's name says that its value is a credential."""
    return bool(SECRET_KEY.search(str(key)))


def _hides(value: Any) -> bool:
    """Return whether a value under a credential key is hidden: a text or a number."""
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, str):
        return not value.startswith(SECRET_REFERENCE)
    return isinstance(value, (int, float))


def masked(value: Any, text_mask: TextMask | None = None, secret: bool = False) -> Any:
    """Return a masked copy: each credential value becomes MASK.

    A value under a credential key is hidden whole, each text and number inside it. A
    text elsewhere passes `text_mask`.
    """
    if isinstance(value, dict):
        return {
            key: masked(item, text_mask, secret or secret_key(key))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [masked(item, text_mask, secret) for item in value]
    if secret and _hides(value):
        return MASK
    if isinstance(value, str) and text_mask is not None:
        return text_mask(value)
    return value


def hidden_values(value: Any, secret: bool = False) -> set[str]:
    """Return the text of each value that `masked` hides by its key."""
    if isinstance(value, dict):
        found: set[str] = set()
        for key, item in value.items():
            found |= hidden_values(item, secret or secret_key(key))
        return found
    if isinstance(value, list):
        found = set()
        for item in value:
            found |= hidden_values(item, secret)
        return found
    return {str(value)} if secret and _hides(value) else set()


def scrub(text: str, hidden: set[str]) -> str:
    """Return a message with no part that repeats a value, and no hidden value."""
    text = GOT.sub(".", text)
    for value in sorted(hidden, key=len, reverse=True):
        if len(value) >= SCRUB_LENGTH:
            text = text.replace(value, MASK)
    return text


def contains_mask(value: Any) -> bool:
    """Return whether a text in the value holds MASK."""
    if isinstance(value, dict):
        return any(contains_mask(item) for item in value.values())
    if isinstance(value, list):
        return any(contains_mask(item) for item in value)
    return isinstance(value, str) and MASK in value


_ABSENT = object()


def restore(new: Any, now: Any, text_mask: TextMask | None = None) -> Any:
    """Return the new value with each masked value as it is now.

    Each part in the new value that equals its counterpart now, as `masked` shows it,
    takes the counterpart now. A key keeps its place, so a MASK at a key takes that
    key's value now. A list item that holds a MASK takes the one item now whose shown
    form it equals. Each other MASK raises MaskError with its JSON Pointer, such as a
    MASK at a key that holds no credential now, or in a changed list item.
    """
    return _restore(new, now, masked(now, text_mask), "")


def _restore(new: Any, now: Any, shown: Any, path: str) -> Any:
    if now is not _ABSENT and new == shown:
        return now
    if isinstance(new, dict):
        held = now if isinstance(now, dict) else {}
        seen = shown if isinstance(shown, dict) else {}
        return {
            key: _restore(
                item, held.get(key, _ABSENT), seen.get(key, _ABSENT), f"{path}/{key}"
            )
            for key, item in new.items()
        }
    if isinstance(new, list):
        held_items = now if isinstance(now, list) else []
        seen_items = shown if isinstance(shown, list) else []
        result: list[Any] = []
        for index, item in enumerate(new):
            if not contains_mask(item):
                result.append(item)
                continue
            found: list[Any] = []
            for candidate, form in zip(held_items, seen_items, strict=True):
                if form == item and candidate not in found:
                    found.append(candidate)
            if len(found) != 1:
                raise MaskError(
                    f"The item at {path}/{index} holds {MASK}, and it equals "
                    f"{len(found)} items now. Give each masked value in a changed or "
                    "repeated list item in full."
                )
            result.append(found[0])
        return result
    if contains_mask(new):
        raise MaskError(
            f"The value at {path} holds {MASK}, and the value now at that place is not "
            f"masked. Give the value in full, or {MASK} only where the read shows it."
        )
    return new
