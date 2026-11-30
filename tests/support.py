"""The helpers that the tests share.

`load` loads one module of the integration without a Home Assistant installation.
`install_stand_ins` puts stand-ins for the modules of Home Assistant that the integration
imports, and for its schema library probatio, into `sys.modules`. `Hass` is a stand-in
for the Home Assistant object, with a configuration folder and an entity registry.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import importlib.util
from pathlib import Path
import sys
import types
from types import SimpleNamespace
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_NAME = "config_tools"
PACKAGE = ROOT / "custom_components" / PACKAGE_NAME


def load(name: str):
    """Load one module of the integration, such as "items", with the stand-ins in place.

    A module that another module of the integration imports loads by the same way,
    because the package stand-in names the integration's folder.
    """
    install_stand_ins()
    package = sys.modules.setdefault(PACKAGE_NAME, types.ModuleType(PACKAGE_NAME))
    package.__path__ = [str(PACKAGE)]
    package.__package__ = PACKAGE_NAME
    module_name = f"{PACKAGE_NAME}.{name}"
    if module_name in sys.modules:
        return sys.modules[module_name]
    spec = importlib.util.spec_from_file_location(module_name, PACKAGE / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    module.__package__ = PACKAGE_NAME
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _module(name: str) -> types.ModuleType:
    """Return the module with this name from sys.modules, and make an empty one if needed."""
    module = sys.modules.setdefault(name, types.ModuleType(name))
    parent, _, child = name.rpartition(".")
    if parent:
        # `from parent import child` reads the attribute, because a stand-in has no __path__.
        setattr(_module(parent), child, module)
    return module


class Schema:
    """Stand-in for probatio.Schema: it keeps the mapping that it got."""

    def __init__(self, schema: Any) -> None:
        self.schema = schema


class Marker:
    """Stand-in for a key marker of probatio, such as Required."""

    def __init__(self, key: str, description: str | None = None, **_more: Any) -> None:
        self.key = key
        self.description = description

    def __hash__(self) -> int:
        return hash(self.key)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Marker) and other.key == self.key


class Required(Marker):
    """Stand-in for probatio.Required."""


class Optional(Marker):
    """Stand-in for probatio.Optional."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolAnnotations:
    """Stand-in for homeassistant.helpers.llm.ToolAnnotations, with the same defaults."""

    read_only: bool = False
    destructive: bool = True
    idempotent: bool = False
    open_world: bool = True


@dataclass(slots=True)
class ToolInput:
    """Stand-in for homeassistant.helpers.llm.ToolInput."""

    tool_name: str
    tool_args: dict[str, Any]


@dataclass(slots=True)
class ToolResult:
    """Stand-in for homeassistant.helpers.llm.ToolResult."""

    data: dict[str, Any]
    error: bool = False


class Tool:
    """Stand-in for homeassistant.helpers.llm.Tool."""

    name: str
    title: str | None = None
    description: str | None = None
    parameters: Any = None
    annotations: ToolAnnotations = ToolAnnotations()
    integration: str | None = None


@dataclass(slots=True)
class LLMTools:
    """Stand-in for homeassistant.components.llm.LLMTools."""

    tools: list[Any]
    prompt: str | None = None


class ConfigFlow:
    """Stand-in for homeassistant.config_entries.ConfigFlow."""

    def __init_subclass__(cls, domain: str | None = None, **more: Any) -> None:
        super().__init_subclass__(**more)
        cls.domain = domain

    def async_show_form(self, **arguments: Any) -> dict[str, Any]:
        return {"type": "form", **arguments}

    def async_create_entry(self, **arguments: Any) -> dict[str, Any]:
        return {"type": "create_entry", **arguments}


def install_stand_ins() -> None:
    """Put the stand-ins into sys.modules. A second call changes nothing."""
    if "homeassistant" in sys.modules:
        return
    probatio = _module("probatio")
    probatio.Schema, probatio.Required, probatio.Optional = Schema, Required, Optional

    core = _module("homeassistant.core")
    core.HomeAssistant = object
    core.callback = lambda function: function

    _module("homeassistant.config").AUTOMATION_CONFIG_PATH = "automations.yaml"

    config_entries = _module("homeassistant.config_entries")
    config_entries.ConfigEntry = object
    config_entries.ConfigFlow = ConfigFlow
    config_entries.ConfigFlowResult = dict

    registry = _module("homeassistant.helpers.entity_registry")
    registry.async_get = lambda hass: hass.entity_registry

    helpers_llm = _module("homeassistant.helpers.llm")
    helpers_llm.LLM_API_ASSIST = "assist"
    helpers_llm.LLM_API_HOME_ASSISTANT = "homeassistant"
    helpers_llm.LLMContext = object
    helpers_llm.Tool = Tool
    helpers_llm.ToolAnnotations = ToolAnnotations
    helpers_llm.ToolInput = ToolInput
    helpers_llm.ToolResult = ToolResult

    _module("homeassistant.components.llm").LLMTools = LLMTools

    util_yaml = _module("homeassistant.util.yaml")
    util_yaml.load_yaml = lambda path: yaml.safe_load(
        Path(path).read_text(encoding="utf-8")
    )
    util_yaml.dump = lambda value: yaml.safe_dump(
        value, default_flow_style=False, allow_unicode=True, sort_keys=False
    )


@dataclass(frozen=True, slots=True)
class RegistryEntry:
    """Stand-in for an entry of the entity registry."""

    entity_id: str
    unique_id: str
    platform: str


@dataclass
class EntityRegistry:
    """Stand-in for the entity registry, with the two lookups that the integration uses."""

    entries: list[RegistryEntry] = field(default_factory=list)

    def async_get(self, entity_id: str) -> RegistryEntry | None:
        return next((e for e in self.entries if e.entity_id == entity_id), None)

    def async_get_entity_id(
        self, domain: str, platform: str, unique_id: str
    ) -> str | None:
        for entry in self.entries:
            if (
                entry.entity_id.startswith(f"{domain}.")
                and entry.platform == platform
                and entry.unique_id == unique_id
            ):
                return entry.entity_id
        return None


class Hass:
    """Stand-in for the Home Assistant object.

    It has a configuration folder, an entity registry, the config entries that count as
    loaded, and a record of each function that ran through the executor.
    """

    def __init__(self, folder: Path, loaded_entries: int = 1) -> None:
        self.config = SimpleNamespace(path=lambda name: str(folder / name))
        self.entity_registry = EntityRegistry()
        self.ran_in_executor: list[str] = []
        self.config_entries = SimpleNamespace(
            async_loaded_entries=lambda domain: (
                [object()] * loaded_entries if domain == PACKAGE_NAME else []
            )
        )

    async def async_add_executor_job(self, function: Any, *arguments: Any) -> Any:
        self.ran_in_executor.append(function.__name__)
        return function(*arguments)
