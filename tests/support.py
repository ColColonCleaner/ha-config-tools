"""The helpers that the tests share.

`load` loads one integration module without a Home Assistant installation.
`install_stand_ins` puts stand-ins for the modules of Home Assistant that the integration
imports, and for its schema library probatio, into `sys.modules`. `Hass` is a stand-in
for the Home Assistant object, with a configuration folder and an entity registry.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
import importlib.util
import json
import logging
from pathlib import Path
import re
import sys
import types
from types import SimpleNamespace
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_NAME = "config_tools"
PACKAGE = ROOT / "custom_components" / PACKAGE_NAME


def load(name: str):
    """Load one integration module, such as "items", with the stand-ins in place.

    A module that another integration module imports loads by the same way,
    because the package stand-in names the integration's folder.
    """
    install_stand_ins()
    package = sys.modules.setdefault(PACKAGE_NAME, types.ModuleType(PACKAGE_NAME))
    package.__path__ = [str(PACKAGE)]
    package.__package__ = PACKAGE_NAME
    module_name = f"{PACKAGE_NAME}.{name}"
    if module_name in sys.modules:
        return sys.modules[module_name]
    if "." in name:
        # A module of a package inside the integration, such as "converter.storage".
        # The package stand-in names the integration's folder, so the import finds it.
        return importlib.import_module(module_name)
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


def _where(path: list[Any]) -> str:
    """Return the path of a value as probatio's `render_path` writes it, after " at "."""
    if not path:
        return ""
    text = ""
    for segment in path:
        text += f"[{segment}]" if isinstance(segment, int) else f".{segment}"
    return f" at '{text.lstrip('.')}'"


def _check(validator: Any, value: Any, path: list[Any]) -> Any:
    """Return the value after one validator from the tools' forms.

    The rules follow the source of probatio 0.13.0, which core pins: a type is a bare
    `isinstance`, so `True` passes as an `int` (`src/probatio/_compile.py` lines 183 to
    205), a list validates each item, and a mapping refuses an extra key and a missing
    required key (`src/probatio/_engine.py`).
    """
    if isinstance(validator, Schema):
        return validator.check(value, path)
    if isinstance(validator, dict):
        return Schema(validator).check(value, path)
    if isinstance(validator, list):
        if not isinstance(value, list):
            raise Invalid(f"expected a list{_where(path)}")
        return [_check(validator[0], item, [*path, i]) for i, item in enumerate(value)]
    if isinstance(validator, type):
        if not isinstance(value, validator):
            raise Invalid(f"expected {validator.__name__}{_where(path)}")
        return value
    return validator.check(value, path)


class Schema:
    """Stand-in for probatio.Schema. It keeps the mapping that it got, and it validates.

    A call validates the data as probatio does for the forms that the tools use, and
    raises `Invalid` with probatio's message for the first fault. The messages are those
    of `_messages.py` of probatio 0.13.0, with the path that `render_path` appends.
    """

    def __init__(self, schema: Any) -> None:
        self.schema = schema

    def __call__(self, data: Any) -> Any:
        return self.check(data, [])

    def check(self, data: Any, path: list[Any]) -> Any:
        if not isinstance(self.schema, dict):
            return _check(self.schema, data, path)
        if not isinstance(data, dict):
            raise Invalid(f"expected a mapping{_where(path)}")
        # A schema key is a marker such as Optional, or a type such as `str`, which
        # takes each data key of that type (`_match_validator` in
        # `src/probatio/_engine.py`).
        markers: dict[Any, tuple[Any, Any]] = {}
        typed: list[tuple[type, Any]] = []
        for marker, value in self.schema.items():
            if isinstance(marker, type):
                typed.append((marker, value))
            else:
                markers[marker.key] = (marker, value)
        errors: list[str] = []
        result: dict[str, Any] = {}
        for key, value in data.items():
            if key in markers:
                validator = markers[key][1]
            else:
                validator = next((v for t, v in typed if isinstance(key, t)), None)
                if validator is None:
                    errors.append(
                        f"expected {typed[0][0].__name__}{_where([*path, key])}"
                        if typed
                        else f"key not allowed{_where([*path, key])}"
                    )
                    continue
            try:
                result[key] = _check(validator, value, [*path, key])
            except Invalid as error:
                errors.append(str(error))
        for key, (marker, _value) in markers.items():
            if key not in data and isinstance(marker, Required):
                errors.append(f"required key not provided{_where([*path, key])}")
        if errors:
            raise Invalid(errors[0], errors)
        return result


class All:
    """Stand-in for probatio.All: each validator in turn, on the previous one's value."""

    def __init__(self, *validators: Any) -> None:
        self.validators = validators

    def check(self, value: Any, path: list[Any]) -> Any:
        for validator in self.validators:
            value = _check(validator, value, path)
        return value


class Length:
    """Stand-in for probatio.Length, with the messages `length_min` and `length_max`."""

    def __init__(self, min: int | None = None, max: int | None = None) -> None:
        self.min, self.max = min, max

    def check(self, value: Any, path: list[Any]) -> Any:
        if self.min is not None and len(value) < self.min:
            raise Invalid(f"length of value must be at least {self.min}{_where(path)}")
        if self.max is not None and len(value) > self.max:
            raise Invalid(f"length of value must be at most {self.max}{_where(path)}")
        return value


class Range:
    """Stand-in for probatio.Range, with the messages `range_min` and `range_max`."""

    def __init__(self, min: int | None = None, max: int | None = None) -> None:
        self.min, self.max = min, max

    def check(self, value: Any, path: list[Any]) -> Any:
        if self.min is not None and value < self.min:
            raise Invalid(f"value must be at least {self.min}{_where(path)}")
        if self.max is not None and value > self.max:
            raise Invalid(f"value must be at most {self.max}{_where(path)}")
        return value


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
    # Core's default is an empty schema (helpers/llm.py, finding D16).
    parameters: Any = Schema({})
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


class Invalid(Exception):
    """Stand-in for probatio.Invalid. Its text is the first fault, as for MultipleInvalid."""

    def __init__(self, message: str = "", errors: list[str] | None = None) -> None:
        super().__init__(message)
        self.errors = errors or [message]

    def __str__(self) -> str:
        return str(self.args[0]) if self.args else ""


class HomeAssistantError(Exception):
    """Stand-in for homeassistant.exceptions.HomeAssistantError."""


class UnknownEntry(HomeAssistantError):
    """Stand-in for homeassistant.config_entries.UnknownEntry."""


class IntegrationNotFound(Exception):
    """Stand-in for homeassistant.loader.IntegrationNotFound."""


async def _get_integration(hass: Any, domain: str) -> Any:
    """Stand-in for homeassistant.loader.async_get_integration."""
    if domain not in hass.integration_types:
        raise IntegrationNotFound(domain)
    return SimpleNamespace(integration_type=hass.integration_types[domain])


WEBSOCKET_KEY = "websocket_api"


class ActiveConnection:
    """Stand-in for websocket_api.ActiveConnection: it runs one registered command.

    A command is registered in `hass.data` under the WebSocket API's domain, as
    (handler, schema). The answer goes to the function that the connection got: a
    result as JSON bytes, and an error as a dict, as Home Assistant sends them.
    """

    def __init__(
        self,
        logger: Any,
        hass: Any,
        send_message: Any,
        user: Any,
        refresh_token: Any,
        remote: Any,
    ) -> None:
        self.hass, self.user, self._send = hass, user, send_message
        hass.connections.append(self)
        self.closed = False

    def async_handle(self, message: dict[str, Any]) -> None:
        registered = self.hass.data.get(WEBSOCKET_KEY, {}).get(message["type"])
        if registered is None:
            self.send_error(message["id"], "unknown_command", "Unknown command.")
            return
        handler, schema = registered
        try:
            handler(self.hass, self, schema(message))
        except Invalid as error:
            self.send_error(message["id"], "invalid_format", str(error))

    def send_result(self, message_id: int, result: Any = None) -> None:
        answer = {"id": message_id, "type": "result", "success": True, "result": result}
        self._send(json.dumps(answer).encode("utf-8"))

    def send_error(self, message_id: int, code: str, message: str) -> None:
        self._send(
            {
                "id": message_id,
                "type": "result",
                "success": False,
                "error": {"code": code, "message": message},
            }
        )

    def async_handle_close(self) -> None:
        self.closed = True


class HelperCollection:
    """Stand-in for the storage helpers of one kind, with their four commands.

    A helper has a name and the optional fields of `optional`. As in Home Assistant, an
    update takes the whole fields of a helper, and the ID of a new helper comes from
    its name. Each helper has an entity in the entity registry.
    """

    def __init__(self, hass: Any, kind: str, optional: tuple[str, ...]) -> None:
        self.hass, self.kind, self.optional = hass, kind, optional
        self.items: dict[str, dict[str, Any]] = {}
        # The command that gets no answer, for a timeout test. A create, an update or a
        # delete still makes its change, as core's handler goes on after the caller's
        # wait ends (components/websocket_api/decorators.py).
        self.silent: str | None = None
        # The error message that refuses each create. A collection rule that only the
        # create runs gives such a message, such as a date or a time for an
        # input_datetime.
        self.refuse_create: str | None = None
        commands = hass.data.setdefault(WEBSOCKET_KEY, {})
        for action in ("list", "create", "update", "delete"):
            commands[f"{kind}/{action}"] = (
                getattr(self, f"_{action}"),
                lambda message, action=action: self._checked(action, message),
            )

    def _checked(self, action: str, message: dict[str, Any]) -> dict[str, Any]:
        """Validate a command as the schema of Home Assistant does."""
        allowed = {"id", "type"}
        if action in ("update", "delete"):
            allowed.add(f"{self.kind}_id")
        if action in ("create", "update"):
            allowed |= {"name", *self.optional}
            if "name" not in message:
                raise Invalid("required key not provided @ data['name']")
        extra = sorted(set(message) - allowed)
        if extra:
            raise Invalid(f"extra keys not allowed @ data['{extra[0]}']")
        return dict(message)

    def _fields(self, message: dict[str, Any]) -> dict[str, Any]:
        return {
            key: value
            for key, value in message.items()
            if key not in ("id", "type", f"{self.kind}_id")
        }

    def _list(self, hass: Any, connection: Any, message: dict[str, Any]) -> None:
        if self.silent == "list":
            return
        connection.send_result(message["id"], list(self.items.values()))

    def _admin(self, connection: Any, message: dict[str, Any]) -> bool:
        """Send the error of core's require_admin, which guards each change command."""
        if connection.user.is_admin:
            return True
        connection.send_error(message["id"], "unauthorized", "Unauthorized")
        return False

    def _answer(
        self, action: str, connection: Any, message_id: int, result: Any
    ) -> None:
        if self.silent != action:
            connection.send_result(message_id, result)

    def _create(self, hass: Any, connection: Any, message: dict[str, Any]) -> None:
        if not self._admin(connection, message):
            return
        if self.refuse_create is not None:
            connection.send_error(message["id"], "invalid_format", self.refuse_create)
            return
        fields = self._fields(message)
        helper_id = re.sub(r"[^a-z0-9]+", "_", str(fields["name"]).lower()).strip("_")
        item = {"id": helper_id, **fields}
        self.items[helper_id] = item
        hass.entity_registry.entries.append(
            RegistryEntry(f"{self.kind}.{helper_id}", helper_id, self.kind)
        )
        self._answer("create", connection, message["id"], item)

    def _update(self, hass: Any, connection: Any, message: dict[str, Any]) -> None:
        if not self._admin(connection, message):
            return
        helper_id = message[f"{self.kind}_id"]
        if helper_id not in self.items:
            connection.send_error(
                message["id"], "not_found", f"Unable to find {self.kind}_id {helper_id}"
            )
            return
        self.items[helper_id] = {"id": helper_id, **self._fields(message)}
        self._answer("update", connection, message["id"], self.items[helper_id])

    def _delete(self, hass: Any, connection: Any, message: dict[str, Any]) -> None:
        if not self._admin(connection, message):
            return
        helper_id = message[f"{self.kind}_id"]
        if self.items.pop(helper_id, None) is None:
            connection.send_error(
                message["id"], "not_found", f"Unable to find {self.kind}_id {helper_id}"
            )
            return
        hass.entity_registry.async_remove(f"{self.kind}.{helper_id}")
        self._answer("delete", connection, message["id"], None)


EXPOSED_KEY = "homeassistant.exposed_entities"


class Exposure:
    """Stand-in for the object that holds the exposure of entities to assistants.

    An entity with no stored value gets its default exposure, as core computes one
    from the domain and the device class (exposed_entities.py). `defaults` holds that
    default for each entity, and an entity that it does not name is not exposed.
    `ignores` names the entity IDs whose exposure a write does not change.
    """

    def __init__(self) -> None:
        self.values: dict[tuple[str, str], bool] = {}
        self.defaults: dict[str, bool] = {}
        self.ignores: set[str] = set()

    def async_get_should_expose(self, assistant: str, entity_id: str) -> bool:
        return self.values.get(
            (assistant, entity_id), self.defaults.get(entity_id, False)
        )


def _expose_entity(hass: Any, assistant: str, entity_id: str, expose: bool) -> None:
    """Stand-in for exposed_entities.async_expose_entity."""
    held = hass.data[EXPOSED_KEY]
    if entity_id not in held.ignores:
        held.values[(assistant, entity_id)] = expose


class ConfigNotFound(HomeAssistantError):
    """Stand-in for homeassistant.components.lovelace.const.ConfigNotFound."""


class Dashboard:
    """Stand-in for the object that Home Assistant keeps for one dashboard.

    `stored` is the whole configuration, or None for a dashboard that Home Assistant
    generates. `entry` is what the dashboard's entry holds, or None for the default
    dashboard with no entry. A dashboard in the mode yaml refuses a save and a delete,
    as the base class of Home Assistant does.
    """

    def __init__(
        self,
        stored: dict[str, Any] | None,
        entry: dict[str, Any] | None = None,
        mode: str = "storage",
    ) -> None:
        self.stored = stored
        self.config = entry
        self.mode = mode
        self.calls: list[str] = []

    async def async_load(self, force: bool) -> dict[str, Any]:
        self.calls.append("load")
        if self.stored is None:
            raise ConfigNotFound
        return self.stored

    async def async_save(self, config: dict[str, Any]) -> None:
        self.calls.append("save")
        if self.mode != "storage":
            raise HomeAssistantError("Not supported")
        self.stored = config

    async def async_delete(self) -> None:
        self.calls.append("delete")
        if self.mode != "storage":
            raise HomeAssistantError("Not supported")
        self.stored = None


class Resources:
    """Stand-in for the dashboard resource collection, which loads one time."""

    def __init__(self, items: list[dict[str, Any]]) -> None:
        self.items = items
        self.loaded = False
        self.loads = 0
        # What the store file holds, or None with no file.
        self.stored: dict[str, Any] | None = {"items": items}
        self.store = SimpleNamespace(async_load=self._async_stored)

    async def _async_stored(self) -> dict[str, Any] | None:
        return self.stored

    async def async_load(self) -> None:
        self.loads += 1

    def async_items(self) -> list[dict[str, Any]]:
        return self.items if self.loaded else []


@dataclass(frozen=True, slots=True)
class Context:
    """Stand-in for homeassistant.core.Context."""

    user_id: str | None = None


# The key of a configuration that the stand-in for the validation of Home Assistant
# refuses, with the kind of error as its value: "invalid" or "error".
REFUSED_KEY = "refused_by_the_stand_in"
# Each call of a stand-in for the validation, as (the key, the configuration). The
# validation of a scene gets no key, so its key here is None.
validated: list[tuple[str | None, dict[str, Any]]] = []


class ValidationErrors(HomeAssistantError):
    """Stand-in for helpers.validation_errors.ValidationErrors: all faults of a config.

    Its text is the first fault only, as core's is.
    """

    def __init__(self, errors: list[Exception]) -> None:
        super().__init__(errors)
        self.errors = tuple(errors)

    def __str__(self) -> str:
        return str(self.errors[0])


def _humanize(data: Any, error: Exception) -> str:
    """Stand-in for helpers.validation_errors.humanize_validation_errors.

    Core gives one line for each fault. This stand-in leaves out the value at each path.
    """
    if isinstance(error, ValidationErrors):
        return "\n".join(str(fault) for fault in error.errors)
    return str(error)


def _refuse_if_marked(config: dict[str, Any]) -> None:
    if config.get(REFUSED_KEY) == "invalid":
        raise Invalid(f"extra keys not allowed @ data['{REFUSED_KEY}']")
    if config.get(REFUSED_KEY) == "error":
        raise HomeAssistantError("the stand-in refuses this configuration")
    if config.get(REFUSED_KEY) == "errors":
        raise ValidationErrors(
            [
                Invalid("first fault @ data['triggers'][0]"),
                Invalid("second fault @ data['actions'][1]"),
            ]
        )


# The older automation keys and the keys that core's validation renames them to, in
# place (components/automation/config.py, `_backward_compat_schema`).
AUTOMATION_RENAMES = {
    "trigger": "triggers",
    "condition": "conditions",
    "action": "actions",
}


async def _validate_item(hass: Any, key: str, config: dict[str, Any]) -> Any:
    """Stand-in for async_validate_config_item of a script."""
    validated.append((key, config))
    _refuse_if_marked(config)
    return config


async def _validate_automation(hass: Any, key: str, config: dict[str, Any]) -> Any:
    """Stand-in for async_validate_config_item of an automation.

    It renames each older key in the given config, as core's `cv.renamed` does:
    `value[new_key] = value.pop(old_key)`, so the new key goes to the end.
    """
    for old, new in AUTOMATION_RENAMES.items():
        if old in config:
            if new in config:
                raise Invalid(
                    f"Cannot specify both '{old}' and '{new}'. Please use '{new}' only."
                )
            config[new] = config.pop(old)
    return await _validate_item(hass, key, config)


def _validate_scene(config: dict[str, Any]) -> Any:
    """Stand-in for the platform schema of a scene, which is no coroutine."""
    validated.append((None, config))
    _refuse_if_marked(config)
    return config


def _slugify(text: str) -> str:
    """Stand-in for util.slugify on ASCII text, with the separator "_".

    Each run of other characters becomes one "_", with none at either end, and a text
    with no letter or digit becomes "unknown" (util/__init__.py).
    """
    if text == "":
        return ""
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return slug or "unknown"


def _slug(value: Any) -> str:
    """Stand-in for helpers.config_validation.slug: the text must equal its slug."""
    text = str(value)
    slug = _slugify(text)
    if text != slug:
        raise Invalid(f"invalid slug {value} (try {slug})")
    return text


def _load_yaml(path: Any) -> Any:
    """Stand-in for util.yaml.load_yaml, which turns a parse fault into a core error."""
    try:
        return yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise HomeAssistantError(str(error)) from error


def _write_atomic(path: str, text: str) -> None:
    """Stand-in for util.file.write_utf8_file_atomic."""
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        file.write(text)


def install_stand_ins() -> None:
    """Put the stand-ins into sys.modules. A second call changes nothing."""
    if "homeassistant" in sys.modules:
        return
    probatio = _module("probatio")
    probatio.Schema, probatio.Required, probatio.Optional = Schema, Required, Optional
    probatio.Invalid = Invalid
    probatio.All, probatio.Length, probatio.Range = All, Length, Range

    core = _module("homeassistant.core")
    core.HomeAssistant = object
    core.Context = Context
    core.callback = lambda function: function

    _module("homeassistant.exceptions").HomeAssistantError = HomeAssistantError
    # The names that the module converter.api imports. No unit test calls that module:
    # the converter tools' tests give the engine a stand-in of their own.
    _module("homeassistant.const").__version__ = "0.0.0"
    flow = _module("homeassistant.data_entry_flow")
    flow.FlowResultType = SimpleNamespace(
        FORM="form", MENU="menu", CREATE_ENTRY="create_entry"
    )
    flow.InvalidData = type("InvalidData", (Exception,), {})
    flow.UnknownFlow = type("UnknownFlow", (Exception,), {})
    _module("homeassistant.util").slugify = lambda text: str(text).lower()
    _module(
        "homeassistant.components.automation.config"
    ).async_validate_config_item = _validate_automation
    _module(
        "homeassistant.components.script.config"
    ).async_validate_config_item = _validate_item
    validation_errors = _module("homeassistant.helpers.validation_errors")
    validation_errors.ValidationErrors = ValidationErrors
    validation_errors.humanize_validation_errors = _humanize
    _module("homeassistant.components.scene").PLATFORM_SCHEMA = _validate_scene
    lovelace = _module("homeassistant.components.lovelace.const")
    lovelace.LOVELACE_DATA = "lovelace"
    lovelace.MODE_STORAGE = "storage"
    lovelace.MODE_YAML = "yaml"
    lovelace.ConfigNotFound = ConfigNotFound
    _module("homeassistant.helpers.config_validation").slug = _slug
    _module("homeassistant.util.file").write_utf8_file_atomic = _write_atomic

    config = _module("homeassistant.config")
    config.AUTOMATION_CONFIG_PATH = "automations.yaml"
    config.SCRIPT_CONFIG_PATH = "scripts.yaml"
    config.SCENE_CONFIG_PATH = "scenes.yaml"

    config_entries = _module("homeassistant.config_entries")
    config_entries.SOURCE_USER = "user"
    config_entries.ConfigEntry = object
    config_entries.ConfigFlow = ConfigFlow
    config_entries.ConfigFlowResult = dict
    config_entries.UnknownEntry = UnknownEntry

    registry = _module("homeassistant.helpers.entity_registry")
    registry.async_get = lambda hass: hass.entity_registry
    registry.async_entries_for_config_entry = lambda registry, entry_id: [
        entry for entry in registry.entries if entry.config_entry_id == entry_id
    ]
    _module("homeassistant.helpers.category_registry").async_get = lambda hass: (
        hass.category_registry
    )
    devices = _module("homeassistant.helpers.device_registry")
    devices.async_get = lambda hass: hass.device_registry
    devices.async_entries_for_config_entry = lambda registry, entry_id: [
        device for device in registry.devices if entry_id in device.config_entries
    ]
    websocket = _module("homeassistant.components.websocket_api")
    websocket.DOMAIN = WEBSOCKET_KEY
    websocket.ActiveConnection = ActiveConnection
    _module(
        "homeassistant.components.websocket_api.http"
    ).WebSocketAdapter = logging.LoggerAdapter
    loader = _module("homeassistant.loader")
    loader.IntegrationNotFound = IntegrationNotFound
    loader.async_get_integration = _get_integration
    _module(
        "homeassistant.components.homeassistant.const"
    ).DATA_EXPOSED_ENTITIES = EXPOSED_KEY
    exposed = _module("homeassistant.components.homeassistant.exposed_entities")
    exposed.KNOWN_ASSISTANTS = ("cloud.alexa", "cloud.google_assistant", "conversation")
    exposed.async_expose_entity = _expose_entity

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
    util_yaml.load_yaml = _load_yaml
    util_yaml.dump = lambda value: yaml.safe_dump(
        value, default_flow_style=False, allow_unicode=True, sort_keys=False
    )


@dataclass(frozen=True, slots=True)
class RegistryEntry:
    """Stand-in for an entity registry entry."""

    entity_id: str
    unique_id: str
    platform: str
    config_entry_id: str | None = None
    name: str | None = None
    original_name: str | None = None
    # The entity's category ID, for each scope.
    categories: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Category:
    """Stand-in for a category registry entry."""

    category_id: str
    name: str
    icon: str | None = None


class CategoryRegistry:
    """Stand-in for the category registry: one set of categories for each scope."""

    def __init__(self) -> None:
        self.categories: dict[str, dict[str, Category]] = {}

    def async_list_categories(self, *, scope: str) -> list[Category]:
        return list(self.categories.get(scope, {}).values())

    def async_get_category(self, *, scope: str, category_id: str) -> Category | None:
        return self.categories.get(scope, {}).get(category_id)

    def async_create(
        self, *, name: str, scope: str, icon: str | None = None
    ) -> Category:
        if any(
            held.name.casefold() == name.casefold()
            for held in self.async_list_categories(scope=scope)
        ):
            raise ValueError(f"The name '{name}' is already in use")
        number = sum(len(held) for held in self.categories.values()) + 1
        category = Category(f"category-{number}", name, icon)
        self.categories.setdefault(scope, {})[category.category_id] = category
        return category


@dataclass(slots=True)
class ConfigEntry:
    """Stand-in for a config entry: a helper, or one setup of an integration."""

    entry_id: str
    domain: str
    title: str
    source: str = "user"
    disabled_by: Any = None
    data: dict[str, Any] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)
    # Stand-in for ConfigEntryState: an object with `value`, or None.
    state: Any = None


@dataclass(slots=True)
class Device:
    """Stand-in for a device registry entry."""

    name: str | None
    config_entries: set[str]
    name_by_user: str | None = None


@dataclass
class EntityRegistry:
    """Stand-in for the entity registry, with the two lookups that the integration uses."""

    entries: list[RegistryEntry] = field(default_factory=list)
    keeps: set[str] = field(default_factory=set)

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

    def async_remove(self, entity_id: str) -> None:
        self.entries = [e for e in self.entries if e.entity_id != entity_id]

    def async_update_entity(self, entity_id: str, **changes: Any) -> None:
        """Change values of one entry. An entity ID in `keeps` takes no change."""
        if entity_id in self.keeps:
            return
        self.entries = [
            replace(e, **changes) if e.entity_id == entity_id else e
            for e in self.entries
        ]


class Hass:
    """Stand-in for the Home Assistant object.

    It has a configuration folder, an entity registry, the config entries that count as
    loaded, the states of entities, and a record of each function that ran through the
    executor and of each action call.

    An action call of `automation.reload` does what Home Assistant does for an
    automation in the UI's file: the automation gets an entity `automation.<its ID>`
    with the state "on", when the entity registry holds none for it. An action call of
    `script.reload` or `scene.reload` gives an entity to each item in the file that has
    none: `script.<its object ID>` with the state "off", or `scene.<its ID>` with the
    state "unknown".
    """

    def __init__(self, folder: Path, loaded_entries: int = 1) -> None:
        self.folder = folder
        self.config = SimpleNamespace(
            path=lambda *parts: str(folder.joinpath(*parts)), config_dir=str(folder)
        )
        self.entity_registry = EntityRegistry()
        self.ran_in_executor: list[str] = []
        # A function to run after the executor function with this name, such as a change
        # by the UI while a tool writes its record. The stand-in's executor runs inline,
        # so only this hook puts a change between two steps of a tool (finding C10).
        self.after_executor: dict[str, Any] = {}
        self.task_names: list[str | None] = []
        self.tasks: list[asyncio.Future[Any]] = []
        # While it is not set, each reload waits for it, so a test can cancel a call
        # during the reload (finding B7).
        self.reload_gate: asyncio.Event | None = None
        # Home Assistant's users by their IDs, and each connection that a call made
        # through the WebSocket API stand-in.
        self.users: dict[str, Any] = {
            "user-1": SimpleNamespace(id="user-1", is_admin=True),
            "user-2": SimpleNamespace(id="user-2", is_admin=False),
        }
        self.auth = SimpleNamespace(async_get_user=self._user)
        self.connections: list[ActiveConnection] = []
        self.exposure = Exposure()
        self.data: dict[str, Any] = {EXPOSED_KEY: self.exposure}
        self.action_calls: list[tuple[str, str, dict[str, Any], bool, Any]] = []
        self.state_values: dict[str, str] = {}
        # The entity IDs whose state Home Assistant restored at its start, as core marks
        # them with the attribute `restored` (helpers/entity_registry.py).
        self.restored: set[str] = set()
        self.loads_ui_files = True
        self.states = SimpleNamespace(get=self._state)
        self.services = SimpleNamespace(async_call=self._async_call)
        # The config entries, the devices, and the type of each integration that
        # Home Assistant knows. A removal takes an entry with its entities and with
        # each device that no other entry holds.
        self.entries: list[ConfigEntry] = []
        self.category_registry = CategoryRegistry()
        self.device_registry = SimpleNamespace(devices=[])
        self.integration_types: dict[str, str] = {}
        # What a removal raises, and whether it leaves the entry in place.
        self.remove_fault: Exception | None = None
        self.remove_leaves_the_entry = False
        self.config_entries = SimpleNamespace(
            async_loaded_entries=lambda domain: (
                [object()] * loaded_entries if domain == PACKAGE_NAME else []
            ),
            async_entries=lambda: list(self.entries),
            async_get_entry=self._entry,
            async_remove=self._async_remove,
        )

    async def _user(self, user_id: str) -> Any:
        return self.users.get(user_id)

    def _entry(self, entry_id: str) -> ConfigEntry | None:
        return next((e for e in self.entries if e.entry_id == entry_id), None)

    async def _async_remove(self, entry_id: str) -> dict[str, Any]:
        """Stand-in for the removal of a config entry."""
        if self.remove_fault is not None:
            raise self.remove_fault
        if self._entry(entry_id) is None:
            raise UnknownEntry(entry_id)
        if self.remove_leaves_the_entry:
            return {"require_restart": True}
        self.entries = [e for e in self.entries if e.entry_id != entry_id]
        registry = self.entity_registry
        registry.entries = [
            e for e in registry.entries if e.config_entry_id != entry_id
        ]
        for device in self.device_registry.devices:
            device.config_entries.discard(entry_id)
        self.device_registry.devices = [
            device for device in self.device_registry.devices if device.config_entries
        ]
        return {"require_restart": False}

    def _state(self, entity_id: str) -> Any:
        value = self.state_values.get(entity_id)
        if value is None:
            return None
        attributes = {"restored": True} if entity_id in self.restored else {}
        return SimpleNamespace(state=value, attributes=attributes)

    async def _async_call(
        self,
        domain: str,
        action: str,
        data: dict[str, Any],
        blocking: bool = False,
        context: Any = None,
    ) -> None:
        self.action_calls.append((domain, action, data, blocking, context))
        if action != "reload":
            return
        if self.reload_gate is not None:
            await self.reload_gate.wait()
        if domain == "automation" and "id" in data:
            self._give_entity("automation", "automation", data["id"], "on")
        elif domain == "script":
            content = self._file_content("scripts.yaml") or {}
            for key in content:
                self._give_entity("script", "script", key, "off")
        elif domain == "scene":
            for item in self._file_content("scenes.yaml") or []:
                self._give_entity("scene", "homeassistant", str(item["id"]), "unknown")

    def _file_content(self, name: str) -> Any:
        path = self.folder / name
        return (
            yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else None
        )

    def _give_entity(self, domain: str, platform: str, key: str, state: str) -> None:
        # With loads_ui_files false, the reload gives no entity, as core does when
        # configuration.yaml does not include the UI's file.
        if not self.loads_ui_files:
            return
        registry = self.entity_registry
        if registry.async_get_entity_id(domain, platform, key) is None:
            entity_id = f"{domain}.{key}"
            registry.entries.append(RegistryEntry(entity_id, key, platform))
            self.state_values[entity_id] = state

    def async_create_task(self, coroutine: Any, name: str | None = None) -> Any:
        """Start a coroutine as a task on the running loop, as Home Assistant does."""
        self.task_names.append(name)
        task = asyncio.ensure_future(coroutine)
        self.tasks.append(task)
        return task

    async def async_add_executor_job(self, function: Any, *arguments: Any) -> Any:
        name = getattr(function, "__name__", repr(function))
        self.ran_in_executor.append(name)
        result = function(*arguments)
        after = self.after_executor.pop(name, None)
        if after is not None:
            after()
        return result


def for_kind(definitions: Any, kind: Any) -> SimpleNamespace:
    """Return the definitions module's functions with the kind already given.

    A test for one kind then calls `async_save(hass, name, ...)`, and the kind is the
    real call's second argument.
    """

    def bound(function: Any) -> Any:
        return lambda hass, *arguments, **named: function(
            hass, kind, *arguments, **named
        )

    return SimpleNamespace(
        WriteRefused=definitions.WriteRefused,
        item_key=bound(definitions.item_key),
        async_plan_save=bound(definitions.async_plan_save),
        async_plan_delete=bound(definitions.async_plan_delete),
        async_save=bound(definitions.async_save),
        async_delete=bound(definitions.async_delete),
    )
