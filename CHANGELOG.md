# Changelog

## Unreleased

## 0.5.0 - 2026-12-05

The tool `config_tools__save_dashboard` takes two more JSON Patch operations of RFC 6902, `move` and `copy`. Home Assistant 2026.12.0 is the version that the tests ran against.

- **`move` and `copy`.** Each takes `from`, a JSON Pointer, in place of a value. A `move` removes the part at `from`, then adds it at the path, so the path counts on the configuration after the removal, as RFC 6902 section 4.4 says. A `copy` copies that part to the path. The dry run shows each operation's `from`, and the part that it takes. A `move` into its own part is refused. So a view's cards can go into its sections with no repeat of their configuration, and each card keeps each key exactly.

The 26 tools on the tool set **Home Assistant** are the same as in 0.4.0: `config_tools__convert_entities`, `config_tools__create_dashboard`, `config_tools__delete_automation`, `config_tools__delete_blueprint`, `config_tools__delete_config_entry`, `config_tools__delete_dashboard`, `config_tools__delete_helper`, `config_tools__delete_scene`, `config_tools__delete_script`, `config_tools__get_dashboard`, `config_tools__list_dashboard_resources`, `config_tools__list_dashboards`, `config_tools__list_helpers`, `config_tools__list_yaml_entities`, `config_tools__plan_conversion`, `config_tools__prove_conversion`, `config_tools__save_automation`, `config_tools__save_blueprint`, `config_tools__save_dashboard`, `config_tools__save_helper`, `config_tools__save_scene`, `config_tools__save_script`, `config_tools__set_category`, `config_tools__set_exposure`, `config_tools__update_config_entry` and `config_tools__update_dashboard`.

## 0.4.0 - 2026-12-04

One new tool on the tool set **Home Assistant**, 26 in all. Home Assistant 2026.12.0 is the version that the tests ran against.

- **The tool `config_tools__update_config_entry`.** It changes the title of one config entry, a helper or one setup of an integration, as the UI's menu item **Rename** does. It takes the entry as `config_tools__delete_config_entry` does, by its entry ID or by its short form, and the new title. Its dry run returns the title now, the title after, the entry's domain and a change code, and its record keeps the title from before the change. It refuses a title with no character other than a space, and the title that the entry holds already. The change itself changes no device name, no entity name and no entity ID. An integration that names a device or an entity with the entry's title gives it the new title at the entry's next setup, such as at a restart. After the change, Home Assistant runs the entry's update listeners, and some integrations reload their entry then.

The 26 tools:

- For the UI editors: `config_tools__save_automation`, `config_tools__delete_automation`, `config_tools__save_script`, `config_tools__delete_script`, `config_tools__save_scene` and `config_tools__delete_scene`.
- For the dashboards: `config_tools__list_dashboards`, `config_tools__get_dashboard`, `config_tools__save_dashboard`, `config_tools__list_dashboard_resources`, `config_tools__create_dashboard`, `config_tools__update_dashboard` and `config_tools__delete_dashboard`.
- For the blueprints: `config_tools__save_blueprint` and `config_tools__delete_blueprint`.
- The converter: `config_tools__list_yaml_entities`, `config_tools__plan_conversion`, `config_tools__prove_conversion` and `config_tools__convert_entities`.
- For config entries, exposure and categories: `config_tools__delete_config_entry`, `config_tools__update_config_entry`, `config_tools__set_exposure` and `config_tools__set_category`.
- For the helpers that have no config entry: `config_tools__list_helpers`, `config_tools__save_helper` and `config_tools__delete_helper`.

## 0.3.1 - 2026-12-03

The converter takes Home Assistant 2026.12.0, and the tests ran against that version. Version 0.3.0 took only the beta that came before it, so a proof and a conversion stopped on the release. The Marketplace offers this version to Home Assistant 2026.12.0 and later.

The 25 tools on the tool set **Home Assistant** are the same as before: `config_tools__convert_entities`, `config_tools__create_dashboard`, `config_tools__delete_automation`, `config_tools__delete_blueprint`, `config_tools__delete_config_entry`, `config_tools__delete_dashboard`, `config_tools__delete_helper`, `config_tools__delete_scene`, `config_tools__delete_script`, `config_tools__get_dashboard`, `config_tools__list_dashboard_resources`, `config_tools__list_dashboards`, `config_tools__list_helpers`, `config_tools__list_yaml_entities`, `config_tools__plan_conversion`, `config_tools__prove_conversion`, `config_tools__save_automation`, `config_tools__save_blueprint`, `config_tools__save_dashboard`, `config_tools__save_helper`, `config_tools__save_scene`, `config_tools__save_script`, `config_tools__set_category`, `config_tools__set_exposure` and `config_tools__update_dashboard`.

## 0.3.0 - 2026-12-03

Five new tools on the tool set **Home Assistant**, 25 in all: three for a dashboard's settings, and two for the blueprint files. Home Assistant 2026.12.0b3 is the version that the tests ran against.

- **The tool `config_tools__create_dashboard`.** It makes a new dashboard that the UI can edit, with the settings that the UI's dialog for a new dashboard takes: the URL path, the title, the icon, whether only an administrator can open the dashboard, and whether the sidebar shows it. It sends the UI's own command. A URL path holds letters, digits, `_` and `-`, with a hyphen between two other characters and no hyphen at either end. The new dashboard holds no configuration, and `config_tools__save_dashboard` then sets it.
- **The tool `config_tools__update_dashboard`.** It changes the settings of a dashboard that the UI can edit: the title, the icon and the two choices. Home Assistant does not change a URL path after the creation, so the tool takes none.
- **The tool `config_tools__delete_dashboard`.** It deletes a dashboard that the UI can edit, with its configuration. Its record keeps the settings and the whole configuration. It refuses a dashboard of a YAML file, the default dashboard, and a dashboard whose configuration does not load. For a URL path with no hyphen, such as `map`, which onboarding makes, its dry run warns that `config_tools__create_dashboard` cannot make the dashboard again.
- **The tool `config_tools__save_blueprint`.** It saves one blueprint file for automations, scripts or template entities, from YAML text: a new one, or a change to one that exists. It refuses each YAML tag other than `!input`, such as `!include`, `!env_var` or `!secret`, before Home Assistant parses the text, because Home Assistant's loader runs such a tag while it parses. Home Assistant validates the text with its blueprint schema and with the schema that the domain loads its blueprints with, and the file gets the YAML that Home Assistant's own save writes. After a change, Home Assistant reloads the blueprint's domain, and the tool waits for the reload, so each entity that uses the blueprint runs the new version. The result is an error when an entity that ran before the save is unavailable after the reload. When the file holds the new text already, the save changes nothing, with no record and no reload.
- **The tool `config_tools__delete_blueprint`.** It deletes one blueprint file. It refuses a blueprint that an entity uses, as Home Assistant does, and names each such entity. Its record keeps the file's text.
- **The two blueprint tools refuse an unsafe path:** a path with a control character, from the root or a drive, with `..` or `~`, a path that is a symbolic link, and a path whose real path leaves the domain's blueprint folder. A path with another suffix gets `.yaml` after it, as Home Assistant's own save does. When a part of Home Assistant that the tools use changed, a tool refuses the call and names the running version, and a removal that did not happen leaves no record.
- **The integration test of a whole conversion takes the test instance's clock.** It reads the instance's history from a start time, and that time now comes from the instance, not from the machine that runs the tests. The test failed when the instance's clock ran 46 seconds behind the test machine's clock.

The 25 tools:

- For the UI editors: `config_tools__save_automation`, `config_tools__delete_automation`, `config_tools__save_script`, `config_tools__delete_script`, `config_tools__save_scene` and `config_tools__delete_scene`.
- For the dashboards: `config_tools__list_dashboards`, `config_tools__get_dashboard`, `config_tools__save_dashboard`, `config_tools__list_dashboard_resources`, `config_tools__create_dashboard`, `config_tools__update_dashboard` and `config_tools__delete_dashboard`.
- For the blueprints: `config_tools__save_blueprint` and `config_tools__delete_blueprint`.
- The converter: `config_tools__list_yaml_entities`, `config_tools__plan_conversion`, `config_tools__prove_conversion` and `config_tools__convert_entities`.
- For config entries, exposure and categories: `config_tools__delete_config_entry`, `config_tools__set_exposure` and `config_tools__set_category`.
- For the helpers that have no config entry: `config_tools__list_helpers`, `config_tools__save_helper` and `config_tools__delete_helper`.

## 0.2.0 - 2026-12-02

Version 0.2.0 has the same 20 tools on the tool set **Home Assistant** as 0.1.0. Home Assistant 2026.12.0b3 is the version that the tests ran against. Each tool now writes debug records, and three changes are in the converter:

- **Debug records.** With debug logging on for the integration, each tool call writes a record with its arguments and a record with its outcome and its time. An argument that names no item, such as a configuration, shows only its type and size. The converter writes a record for each dry run and for each step of a conversion.

- **The plan names each automation that the reload or the conversion can start.** `config_tools__plan_conversion` returns `automations_that_can_start`: for each automation that is on, the trigger, the entity, the cause and the steps at which it fires. The steps are `away` to `unavailable`, `pending` from `unavailable` to `unknown`, and `back` to the value. The rules follow the triggers in Home Assistant 2026.12.0b3: a State trigger, a numeric_state trigger, a purpose-specific trigger, which starts at no step, and a template or device trigger, which reads `check`.
- **The plan names each source with no entity.** Each entity's row holds `sources_without_entity`: each entity that its helpers read and that shows no state, or only a restored state.
- **A record keeps the registry ID.** The registry entry in each record holds its ID, and the conversion stops when the move changes it.

The 20 tools, as in 0.1.0:

- For the UI editors: `config_tools__save_automation`, `config_tools__delete_automation`, `config_tools__save_script`, `config_tools__delete_script`, `config_tools__save_scene` and `config_tools__delete_scene`.
- For the dashboards: `config_tools__list_dashboards`, `config_tools__get_dashboard`, `config_tools__save_dashboard` and `config_tools__list_dashboard_resources`.
- The converter: `config_tools__list_yaml_entities`, `config_tools__plan_conversion`, `config_tools__prove_conversion` and `config_tools__convert_entities`.
- For config entries, exposure and categories: `config_tools__delete_config_entry`, `config_tools__set_exposure` and `config_tools__set_category`.
- For the helpers that have no config entry: `config_tools__list_helpers`, `config_tools__save_helper` and `config_tools__delete_helper`.

## 0.1.0 - 2026-12-01

The first version has 20 tools on the tool set **Home Assistant**, which Home Assistant's MCP server serves. Six are for the automations, the scripts and the scenes that the UI editors hold. Four are for the dashboards. Four are the converter, which makes a UI helper from a YAML entity. One deletes a config entry. One sets the exposure of entities to an assistant, and one sets the category of an item. Three are for the helpers that have no config entry. Home Assistant 2026.12.0b3 is the version that the tests ran against.

- **The integration's frame.** One config entry with no option, and the file `llm.py`, from which Home Assistant takes the tools for the tool set **Home Assistant**. The integration offers no tool to another tool set, and no tool while its entry is not loaded. The entry's setup imports the tools, so a Home Assistant release that breaks an import fails the entry where the UI shows it.
- **Each tool that writes works in two calls.** A call with no change code is a dry run: it changes nothing, and returns what the change would do and a change code. A second call with that code makes the change. The tool refuses the call when the item changed after the dry run, also when the UI changes it while the tool writes its record. Each write tool asks the model to show the dry run to the user before the second call.
- **The tools `config_tools__save_automation` and `config_tools__delete_automation`, and the same two tools for a script and for a scene:** `config_tools__save_script`, `config_tools__delete_script`, `config_tools__save_scene` and `config_tools__delete_scene`. Home Assistant validates a configuration before a save, and the refusal names each fault. Home Assistant loads the item after a save, as it does after a save in the UI editor. A new script needs its object ID. A save refuses an `id` in the config that names another item, so a configuration from `automation__get_config` makes no second automation. Home Assistant's own tools `automation__get_config`, `script__get_config` and `scene__get_config` read the items.
- **The tools `config_tools__list_dashboards` and `config_tools__get_dashboard`.** The first returns each dashboard with its URL path, its title, its mode and its number of views. The second returns an outline of one dashboard, or the part that a JSON Pointer names, such as `/views/2/cards/0`. Both only read.
- **The tool `config_tools__save_dashboard`.** It changes parts of a dashboard that the UI can edit, with a list of operations in the form of a JSON Patch: `add`, `remove` and `replace`. It saves the new whole configuration. It refuses a dashboard of a YAML file. Home Assistant does not validate the configuration of a dashboard.
- **The tool `config_tools__list_dashboard_resources`.** It returns the resources that the dashboards load, such as the module of a custom card. It only reads.
- **The tool `config_tools__list_yaml_entities`.** It returns each entity that a configuration YAML file defines and that the converter knows, with its entity ID, its kind, the file and the line of its definition, and whether it has a trigger. It only reads, and it returns no part of a definition.
- **The tool `config_tools__plan_conversion`.** It plans how 1 to 10 YAML entities become UI helpers. It takes a template sensor, binary sensor, lock or cover with no trigger, and a `history_stats`, a `statistics` and a `filter` sensor. It checks each helper's form with the YAML definition's values, and makes nothing. For each entity, it returns the helpers to make, or the reason for a refusal, and a batch code. For a template entity with a trigger, it takes the helper's state template in `state_templates`, after a storing helper and an automation exist for the trigger.
- **The tool `config_tools__prove_conversion`.** It makes the helpers of a YAML filter sensor beside that sensor, one filter helper for each filter. Both then run side by side for a comparison.
- **The tool `config_tools__convert_entities`.** It makes a plan's helpers, after each YAML definition in the batch is out of its YAML file. Each helper gets the entity ID, the registry entry and the settings of its YAML entity. The tool writes a record of each entity before its first change. It stops at the first check that fails, and a second call continues from the records. The converter never writes a YAML file.
- **A proof and a conversion run inside Home Assistant.** A call waits 45 seconds for the run. A second call with the same arguments waits for the result of a longer run. Both stop on a Home Assistant version other than 2026.12.0b3, because the converter uses the helper forms and private functions of Home Assistant.
- **The tool `config_tools__delete_config_entry`.** It deletes one config entry: a helper, or one setup of an integration, with each entity of it. The record keeps the entry's options, and no setup data of an integration. The tool takes the entry ID, or its short form, such as `template:X001`. It refuses its own entry, the entry of `mcp_server`, and an entry that Home Assistant makes itself at each start.
- **The tool `config_tools__set_exposure`.** It exposes 1 to 100 entities to one assistant, or hides them from it: Assist, or an assistant of Home Assistant Cloud.
- **The tool `config_tools__set_category`.** It sets the category for one automation, script, scene or helper, by the category's name. It makes a category with a new name, and the empty name takes the item out of its category. The scope helpers takes only an entity that the UI's helpers page lists.
- **The tools `config_tools__list_helpers`, `config_tools__save_helper` and `config_tools__delete_helper`.** They are for the nine kinds of helper that have no config entry: a counter, a timer, a schedule and the six input helpers. The save tool makes a helper or changes some fields of one, and Home Assistant validates the fields. The tools send the UI's commands from inside Home Assistant.
- **A record file for each change,** in the configuration folder under `config_tools/records`, with the item's configuration before and after. The tool writes it before the change. A helper's record also keeps its entity ID.
- **Parts of Home Assistant with no public interface.** The helper tools, the exposure tool and the dashboard resource tool also use such parts. When a later Home Assistant version changed one, the tool refuses the call and names the running version.
- **The repository's validation,** with one command: the unit tests against stand-ins, ruff, two type checks of mypy, hassfest in a container, and the integration tests.
- **The release of a version by its tag:** the workflow `Release` and `scripts/release_notes.py`, which checks the tag against the manifest and the changelog, and makes the release on GitHub with the changelog entry as its notes. The workflow first runs the Validate checks on the tag's commit, and it checks that the commit is on `main`.
- **Integration tests on a test instance of Home Assistant.** The validation puts the working tree's build on the test instance, and the tests call each tool over MCP, as an MCP client does. One test converts a batch of YAML entities there, from the plan to the helpers, and compares each helper with its YAML entity.
