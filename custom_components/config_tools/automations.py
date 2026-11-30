"""Read the automations that the UI of Home Assistant edits.

The automation editor of the UI keeps its automations in one file, automations.yaml in
the configuration folder, as a list of items with an ID. An automation of another YAML
file, such as a package, is not in that file, and the UI cannot edit it.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Any

from homeassistant.config import AUTOMATION_CONFIG_PATH
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util.yaml import dump, load_yaml

from .items import find_by_id

AUTOMATION_DOMAIN = "automation"
ENTITY_ID_PREFIX = f"{AUTOMATION_DOMAIN}."


@dataclass(frozen=True, slots=True)
class Automation:
    """One automation of the UI's file."""

    # The automation's ID in the file, which is also its unique ID in the entity registry.
    key: str
    # The entity of the automation, or None while Home Assistant holds no entity for it.
    entity_id: str | None
    # The item as the file holds it.
    config: dict[str, Any]
    # The item as YAML text, as the editor of the UI shows it.
    yaml: str


def _read_items(path: str) -> list[Any]:
    """Return the items of the file. A file that does not exist holds no item."""
    if not os.path.isfile(path):
        return []
    content = load_yaml(path)
    return content if isinstance(content, list) else []


def automation_key(hass: HomeAssistant, automation: str) -> str | None:
    """Return the ID of an automation from its entity ID or from its ID.

    An entity ID that the entity registry does not hold as an automation gives None.
    """
    if not automation.startswith(ENTITY_ID_PREFIX):
        return automation
    entry = er.async_get(hass).async_get(automation)
    if entry is None or entry.platform != AUTOMATION_DOMAIN:
        return None
    return str(entry.unique_id)


async def async_get_automation(
    hass: HomeAssistant, automation: str
) -> Automation | None:
    """Return the automation with this entity ID or this ID, or None.

    None means that the UI's file holds no such item.
    """
    key = automation_key(hass, automation)
    if key is None:
        return None
    path = hass.config.path(AUTOMATION_CONFIG_PATH)
    items = await hass.async_add_executor_job(_read_items, path)
    config = find_by_id(items, key)
    if config is None:
        return None
    entity_id = er.async_get(hass).async_get_entity_id(
        AUTOMATION_DOMAIN, AUTOMATION_DOMAIN, key
    )
    return Automation(key=key, entity_id=entity_id, config=config, yaml=dump(config))
