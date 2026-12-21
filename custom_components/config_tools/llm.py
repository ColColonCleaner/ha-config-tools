"""The tools of this integration for the tool set "Home Assistant".

Home Assistant finds this file by its name, and calls async_get_tools for each request
that builds a tool set. The tools join only the set "Home Assistant", which is for an
administrator and for work on the configuration.
"""

from __future__ import annotations

from homeassistant.components import llm
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.llm import LLM_API_HOME_ASSISTANT, LLMContext

from .app_tools import app_tools
from .blueprint_tools import blueprint_tools
from .bluetooth_tools import bluetooth_tools
from .config_part_tools import config_part_tools
from .const import DOMAIN
from .converter_tools import converter_tools
from .dashboard_tools import dashboard_tools
from .delay_tools import delay_tools
from .entry_tools import entry_tools
from .helper_tools import helper_tools
from .lookup_tools import lookup_tools
from .mqtt_tools import mqtt_tools
from .recorder_tools import recorder_tools
from .registry_change_tools import registry_change_tools
from .registry_tools import registry_tools
from .setting_tools import setting_tools
from .tools import all_tools
from .trace_tools import trace_tools

PROMPT = (
    "The tools whose names start with config_tools__ read and change what the UI "
    "editors hold: the automations, the scripts, the scenes and the dashboards. A "
    "tool that changes something makes a dry run first: a call with no change_code "
    "changes nothing and returns a change code, and a second call with that code "
    "makes the change. Show the user the dry run before the second call. Three "
    "tools make a UI helper from an entity that a YAML file defines: "
    "config_tools__plan_conversion is their dry run, and its batch code is their "
    "change code. config_tools__list_yaml_entities lists each such entity. config_tools__delete_config_entry deletes a helper or the setup of "
    "an integration, with each entity of it. config_tools__update_config_entry "
    "changes a config entry's title and its two system options, and no device name "
    "or entity name. "
    "config_tools__set_exposure exposes "
    "entities to an assistant, or hides them from it. config_tools__set_category "
    "sets the category of an automation, a script, a scene or a helper. "
    "config_tools__list_helpers, config_tools__save_helper and "
    "config_tools__delete_helper are for a counter, a timer, a schedule and the six "
    "input helpers, which have no config entry. config_tools__create_dashboard, "
    "config_tools__update_dashboard and config_tools__delete_dashboard make a "
    "dashboard, change its settings and delete it, and config_tools__save_dashboard "
    "changes its views and cards. config_tools__find_dashboard_parts finds the "
    "views, sections, cards and badges that hold given entities, types, keys or text "
    "across the dashboards. config_tools__save_blueprint and "
    "config_tools__delete_blueprint save and delete a blueprint file, which is YAML "
    "text. config_tools__list_devices lists the devices with filters, also devices "
    "with no entity, config_tools__list_entities lists the entity registry with "
    "filters, also its deleted entries, and config_tools__list_users lists the users "
    "with no credential. config_tools__find_related returns what core's related "
    "search relates to an item, such as each automation that names an entity, and "
    "marks each named entity that Home Assistant no longer holds as missing. "
    "config_tools__get_state_history reads the recorder's state changes as CSV text. "
    "config_tools__get_logbook reads the logbook with each entry's cause, and the "
    "action calls, as CSV text. config_tools__get_recorder_usage ranks the entities "
    "and the statistics by their rows and bytes in the recorder's database. "
    "config_tools__get_delay_report reports the delay from each trigger to the "
    "change of each target, as a percentile for each source, automation and target. "
    "config_tools__find_config_parts "
    "finds the triggers, conditions, actions and other parts that hold given "
    "entities, actions, keys or text across the automations, scripts, scenes and "
    "blueprints. config_tools__get_trace_steps reads chosen steps and variables "
    "from one stored run of an automation or a script. "
    "config_tools__get_mqtt_debug_info reads the discovery data and topics of MQTT "
    "devices, and config_tools__read_mqtt_messages and "
    "config_tools__read_bluetooth_advertisements listen for at most 30 seconds and "
    "return what arrives. config_tools__app_options reads and changes an app's "
    "options, and restarts the app."
)


@callback
def async_get_tools(
    hass: HomeAssistant, llm_context: LLMContext, api_id: str
) -> llm.LLMTools | None:
    """Return the tools for the set "Home Assistant", and None for each other set.

    While the integration has no loaded config entry, it offers no tool.
    """
    if api_id != LLM_API_HOME_ASSISTANT:
        return None
    if not hass.config_entries.async_loaded_entries(DOMAIN):
        return None
    tools = [
        *all_tools(),
        *dashboard_tools(),
        *converter_tools(),
        *entry_tools(),
        *setting_tools(),
        *helper_tools(),
        *blueprint_tools(),
        *registry_tools(),
        *registry_change_tools(),
        *lookup_tools(),
        *recorder_tools(),
        *delay_tools(),
        *config_part_tools(),
        *trace_tools(),
        *mqtt_tools(),
        *bluetooth_tools(),
        *app_tools(),
    ]
    return llm.LLMTools(tools=tools, prompt=PROMPT)
