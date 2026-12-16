"""The refusal for a core object that no longer fits this integration.

Some tools use parts of Home Assistant core that have no public interface: the WebSocket
API's handler table and its ActiveConnection class, the store that holds each
entity's exposure, and the dashboard resource collection. A core release can change
them. Such a change then gives the caller this integration's refusal with the running
core version, where the MCP server would give a protocol error (finding C2).
"""

from __future__ import annotations

from collections.abc import Callable

from homeassistant.const import __version__ as HA_VERSION

from .converter.mapping import TESTED_VERSION
from .definitions import WriteRefused

# What a changed object raises: a missing attribute, key or item, or another signature.
INTERNAL_FAULTS: tuple[type[Exception], ...] = (AttributeError, LookupError, TypeError)


def core_log_mask() -> Callable[[str], str]:
    """Return core's log mask, which core's tool hassio__get_logs uses.

    The mask hides the value after a key that names a secret, such as password, and an
    authorization's credentials (components/system_log/llm.py of 2026.12.2). It is a
    private function of core, so a missing name raises ImportError.
    """
    from homeassistant.components.system_log.llm import _mask_secrets

    mask: Callable[[str], str] = _mask_secrets
    return mask


def internal_refusal(part: str, error: Exception) -> WriteRefused:
    """Return the refusal for a core part that does not fit, with both versions."""
    return WriteRefused(
        f"{part} does not fit Home Assistant {HA_VERSION}: "
        f"{type(error).__name__}: {error}. This integration's tests ran against Home "
        f"Assistant {TESTED_VERSION}."
    )
