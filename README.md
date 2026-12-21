# ha-config-tools

An integration for Home Assistant that adds tools to the tool set **Home Assistant**. An administrator's AI model uses that tool set to work on the configuration. Home Assistant's integration **Model Context Protocol** serves the same set to an MCP client, such as Claude Code.

Home Assistant brings its own tools in that set. This integration adds only what that set does not hold. It runs no server of its own, and it keeps no access token: Home Assistant does the transport and the login.

## What it adds

| Tool | What it does |
|---|---|
| `config_tools__save_automation` | Saves one automation in the automation editor: a new one, or one that exists, with its whole configuration. Home Assistant validates the configuration, and loads the automation after the save. |
| `config_tools__delete_automation` | Deletes one automation that the automation editor holds, with its entity. |
| `config_tools__save_script`, `config_tools__delete_script` | The same two tools for a script that the script editor holds. A new script needs its object ID, which becomes the part of its entity ID after the dot. |
| `config_tools__save_scene`, `config_tools__delete_scene` | The same two tools for a scene that the scene editor holds. |
| `config_tools__list_dashboards` | Returns each dashboard with its URL path, its title, its mode and its number of views. It only reads. |
| `config_tools__get_dashboard` | Returns an outline of one dashboard, or the part that a path names, as an object and as YAML text, with a change code. It only reads. |
| `config_tools__find_dashboard_parts` | Finds the views, sections, cards and badges across the dashboards that hold given entity IDs, domains, types, keys or text, each with its JSON Pointer. It only reads. |
| `config_tools__save_dashboard` | Changes parts of one dashboard that the UI can edit, such as one card or one view. |
| `config_tools__create_dashboard` | Makes a new dashboard that the UI can edit, with its settings and no configuration. |
| `config_tools__update_dashboard` | Changes the settings of one dashboard that the UI can edit: its title, its icon, and its two choices for the sidebar and for an administrator. |
| `config_tools__delete_dashboard` | Deletes one dashboard that the UI can edit, with its configuration. |
| `config_tools__list_dashboard_resources` | Returns the resources that the dashboards load, such as the module of a custom card. It only reads. |
| `config_tools__list_yaml_entities` | Returns each entity that a YAML file defines and that the converter knows, with its entity ID, its kind, and the file and the line of its definition. With `all_kinds`, it also lists and counts every other definition that the UI cannot edit, such as an MQTT entity or an automation in a package. It only reads. |
| `config_tools__plan_conversion` | Plans how YAML entities become UI helpers. It returns the helpers to make for each entity, or the reason why the converter refuses the entity, and a batch code. It makes no helper. |
| `config_tools__prove_conversion` | Makes the helpers of a YAML filter sensor beside that sensor, so that both run side by side for a comparison. |
| `config_tools__convert_entities` | Makes the helpers of a plan, each with the entity ID and the settings of its YAML entity. |
| `config_tools__delete_config_entry` | Deletes one config entry: a helper, or one setup of an integration, with each entity of it. |
| `config_tools__update_config_entry` | Changes one config entry's title, as the UI's menu item **Rename** does, and its two system options, polling and new entities, as the menu item **System options** does. It changes no device name and no entity name. |
| `config_tools__get_config_entry_data` | Returns config entries' data, options and subentries, each credential masked, with each entry's count of devices. It only reads. |
| `config_tools__set_exposure` | Exposes entities to one assistant, or hides them from it. Its dry run reads the exposure of each entity. |
| `config_tools__set_category` | Sets the category of one automation, script, scene or helper, and makes a category of a new name. |
| `config_tools__list_helpers` | Returns each helper of one kind that has no config entry: a counter, a timer, a schedule, or an input helper, which has six kinds. It only reads. |
| `config_tools__save_helper` | Makes such a helper, or changes one that exists. |
| `config_tools__delete_helper` | Deletes such a helper, with its entity. |
| `config_tools__save_blueprint` | Saves one blueprint file from YAML text: a new one, or a change to one that exists. |
| `config_tools__delete_blueprint` | Deletes one blueprint file that no entity uses. |
| `config_tools__list_devices` | Returns the devices in the device registry that pass filters, such as a connection, a model, an area or a label, also devices with no entity. It only reads. |
| `config_tools__list_users` | Returns the users with their flags, their groups and their person entities, with no credential and no token. It only reads. |
| `config_tools__clear_registry_fields` | Clears named fields of entities or devices, as the UI does when a field is emptied: an area, a name, an icon, a device class, a disabled or hidden state, or the labels. |
| `config_tools__delete_device` | Deletes devices with their entities, as the UI's **Delete** on a device's page does, when the device's integration agrees. |
| `config_tools__find_related` | Returns what core's related search relates to one item, such as each automation, script and scene that names an entity. It marks each named entity that Home Assistant no longer holds as missing, and counts them. It only reads. |
| `config_tools__get_state_history` | Returns the recorder's state changes of entities in a span of time as CSV text, with filters that leave out states and merge runs of one state. It only reads. |
| `config_tools__list_entities` | Returns the entities in the entity registry that pass filters, such as an integration, an area, a device class or a unit, each with its device and its area. On request, it adds the deleted entries that core keeps, and the ID that core would give each entity now. It only reads. |
| `config_tools__get_logbook` | Returns the logbook entries in a span of time as CSV text, each with its cause: a user, an automation or an action. On request, it adds each action call with its data. A value that looks like a secret shows as `***`. It only reads. |
| `config_tools__get_recorder_usage` | Ranks the entities by their state rows and bytes, and the statistics by their rows, short-term rows and bytes, in the recorder's database, largest first, from core's database report on request. In a span of time, it counts each entity's state rows. It only reads. |
| `config_tools__get_delay_report` | Reports how long Home Assistant takes from a trigger until the targets of its actions change, as CSV text from the recorder: one row for each source, automation and target, with the count of runs and the delay's median, 90th percentile and longest in milliseconds, and the slowest single runs. It only reads. |
| `config_tools__find_config_parts` | Finds the triggers, conditions, actions, choose options, script fields, scene entities and blueprint inputs across the automations, scripts, scenes and blueprints that hold given entity IDs, domains, actions, keys or text, each with its JSON Pointer. It only reads. |
| `config_tools__get_trace_steps` | Returns chosen steps from one stored run of an automation or a script, by their paths or by the variables that they changed, with each step that holds an error, in the form of Home Assistant's own tool `trace__get_trace`. It only reads. |
| `config_tools__get_mqtt_debug_info` | Returns what the UI's MQTT device page shows for each named device: each MQTT entity's discovery topic and payload, and the topics that it subscribes and sends to, with the messages that Home Assistant keeps on request. It only reads. |
| `config_tools__read_mqtt_messages` | Subscribes to an MQTT topic filter for at most 30 seconds and returns each message with its topic, payload, QoS and retain flag, so a short read gives the retained messages. It only reads. |
| `config_tools__read_bluetooth_advertisements` | Listens to the Bluetooth advertisements that Home Assistant receives for at most 30 seconds, and returns one row for each device address and scanner, or a count for each scanner, with filters for addresses, scanners, manufacturer data and RSSI. It only reads. |
| `config_tools__app_options` | Reads one app's options, and changes them after the Supervisor validates them, as the app's **Configuration** page does. It also reads and changes the app's settings boot, auto update, watchdog and sidebar panel, as the app's **Info** page does. It can restart the app. |

The tools for automations, scripts and scenes find only an item that a UI editor holds. An item in another YAML file, such as a package, is not in the editor's file.

Home Assistant's own tools `blueprint__list_blueprints` and `blueprint__get_blueprint` list the blueprints and read one, so this integration has no tool that reads a whole blueprint. `config_tools__find_config_parts` finds parts in them, as it does in the automations, scripts and scenes.

### How a tool finds parts of an item

`config_tools__find_config_parts` searches the items in the UI editors' files and the blueprints, with the rules of `config_tools__find_dashboard_parts`. A part is the item itself, a trigger, a condition, an action, an option in a `choose` action, a script's field, a scene's entity, or a blueprint's input. A part matches on its own content, without the parts inside it, so a `choose` action does not match for the actions in its options. Each match names its item, its JSON Pointer in the item, its part kind and its type, such as `state` for a trigger or `light.turn_on` for an action. The filter `actions` takes an action, such as `hassio.host_reboot`, or a domain, such as `hassio`. A blueprint's `!input` tag reads as the text `!input` and the input's name.

`config_tools__get_trace_steps` calls Home Assistant's own tool `trace__get_trace`, so a trace ID and each step's fields are the same there. It returns only the steps at given paths, such as `action/2` with each step inside it, or only the steps that changed given variables, each with only those variables. The variable filter also keeps each step with an error or a template error, because an error is a usual reason to read a run. A run with a large trigger can exceed 200,000 characters in the whole form.

### The recorder's usage

`config_tools__get_recorder_usage` needs a `start` or `whole_database: true`. With a `start`, it counts each entity's state rows from that time. With `whole_database`, it reads core's database report through core's command `recorder/database_usage`. On a large database that report can run for minutes, longer than one call waits. The report counts the rows of each entity and each statistic over the whole database, and estimates their bytes. Core keeps its last report for one hour, and `refresh` asks for a new one. `include` picks the entities, the statistics or both, and `order_by` ranks by rows or by bytes.

The recorder makes a statistic from an entity's states with the entity ID as its ID. So the filters for the integration, the unit and the device class read that entity. An external statistic, such as `domain:name`, takes its source as its integration. With a `start`, the tool counts each entity's state rows in that span of time instead, optionally only the rows with given states, such as `unavailable`. A count in a span gives no bytes and no statistics.

### The delay report

`config_tools__get_delay_report` joins, by context ID, each automation run with the action calls that it made and with the state changes of the targets of those calls. The recorder holds the runs as `automation_triggered` events, and each run's context has the trigger's context as its parent.

- **A row** is one source, one automation and one target. The source is the entity whose state change started the run. Where several entities changed under the run's parent context, the entity that the run's trigger description names wins. A run with no such change takes the trigger's description as its source, and a manual action takes its user. A manual action is a call of a user, such as a slider or a button in the UI. The column `automation` of its row reads `manual`.
- **The delay** runs from the trigger's state change to the target's first change. A change that carries the run's context counts first. Without one, the first change of the target's state within `fallback_seconds` after the call counts, 10 seconds by default. A target that does not change counts in the column `unchanged`.
- **The columns** `p50_ms`, `p90_ms` and `longest_ms` are the median, the 90th percentile and the longest delay, by the nearest-rank method: the value at rank `ceil(percent / 100 * n)` of the sorted delays. `ha_p90_ms` is the 90th percentile of Home Assistant's part, from the trigger to the call that names the target. `device_p90_ms` is the 90th percentile of the device's part, from that call to the change. The two do not add up to `p90_ms`.
- **A group and its members, and a switch under a light,** have a row each, because each is a target of a call in the same run.
- **The slowest runs** come in a second CSV text, each with its time in the instance's time zone.
- **What the recorder cannot show:** the time from a person's motion to the device's report, and the panel that a person used.

The default span is 1 day, and the longest span is 7 days.

### The span limits of the recorder reads

A read of the recorder in a span of time takes each row of the span before a tool cuts the rows, and an early end of the call does not stop that read. So each tool that reads a span refuses a longer span than its limit before any read, and the refusal names the limit:

| Tool | Longest span |
|---|---|
| `config_tools__get_state_history` | 7 days |
| `config_tools__get_logbook`, with entity IDs, device IDs or a context ID | 1 day |
| `config_tools__get_logbook`, with none of them | 1 hour |
| `config_tools__get_recorder_usage`, with a `start` | 1 day |
| `config_tools__get_delay_report` | 7 days |

`allow_long_span: true` lifts the limit for one call. Its description tells the model to set it only when the user explicitly allowed that long span.

### Related items

`config_tools__find_related` runs core's related search. That search lists each entity ID that an automation, a script or a scene names, also an entity that Home Assistant no longer holds. Each such item, which neither the entity registry nor the states hold, has `missing: true`, and `missing_entities` counts these entity IDs. So one call finds an automation that names a removed entity.

### How a tool names a part of a dashboard

A path is a JSON Pointer ([RFC 6901](https://www.rfc-editor.org/rfc/rfc6901.html)), such as `/views/2/cards/0` for the third view's first card. The empty path names the whole configuration. A change is a list of operations in JSON Patch form ([RFC 6902](https://www.rfc-editor.org/rfc/rfc6902.html)), and each operation is an `add`, a `remove`, a `replace`, a `move` or a `copy`:

```json
[
  {"op": "add", "path": "/views/0/cards/-", "value": {"type": "clock"}},
  {"op": "replace", "path": "/views/1/title", "value": "Energy"},
  {"op": "remove", "path": "/views/0/cards/0"},
  {"op": "move", "from": "/views/2/cards/0", "path": "/views/2/sections/0/cards/-"},
  {"op": "copy", "from": "/views/1/badges/0", "path": "/views/0/badges/-"}
]
```

A `move` and a `copy` take the part at the path in `from`, so a card keeps each key exactly, and the call does not repeat its configuration. A `move` removes the part, then adds it at the path, so the path counts on the configuration after the removal, as RFC 6902 section 4.4 says. A `move` into its own part is refused. This makes a masonry view into a sections view: add the sections, move each card into its section, then set the type.

The tool builds the new whole configuration and saves it, because Home Assistant saves a dashboard only whole. Home Assistant does not validate the configuration of a dashboard, so a wrong card shows its error in the browser. The tool does not change a dashboard of a YAML file. For a dashboard that Home Assistant generates, one `add` with the empty path sets the whole configuration, as **Take control** does in the UI.

### A dashboard's settings

A dashboard's settings are the values that the UI's dialog for a dashboard edits: its URL path, its title, its icon, whether only an administrator can open it, and whether the sidebar shows it. They are apart from its configuration, which holds its views and cards. The three tools for the settings send the UI's own commands as the calling user, with that user's rights. They do not change a dashboard of a YAML file.

- `config_tools__create_dashboard` makes a dashboard with its settings and no configuration, so Home Assistant generates its view until `config_tools__save_dashboard` sets the configuration. The tool follows the UI dialog's rules: a URL path holds letters, digits, `_` and `-`, with a hyphen between two other characters, such as `house-plan`, and a title has a character other than a space. The tool also refuses a hyphen at either end of a URL path. A choice that the call does not give takes Home Assistant's default: the sidebar shows the dashboard, and each user can open it.
- `config_tools__update_dashboard` changes the settings that you give, and each other setting stays. An empty icon removes the icon. Home Assistant does not change a URL path after the creation, so the tool takes none.
- `config_tools__delete_dashboard` deletes a dashboard with its configuration, as the UI's menu item **Delete** does. It refuses the default dashboard, which Home Assistant holds itself. Home Assistant makes some dashboards with no hyphen in the URL path itself, such as `map` at onboarding. The creation tool cannot make such a dashboard again, so the delete's dry run warns for it.

### Blueprints

A blueprint is a YAML file for automations, scripts or template entities. Home Assistant keeps each domain's blueprints in the configuration folder, under `blueprints/automation`, `blueprints/script` and `blueprints/template`, and names each blueprint by its path there, such as `homeassistant/motion_light.yaml`.

`config_tools__save_blueprint` takes the whole blueprint as YAML text, because its `!input` tags have no form in JSON. The tool refuses each other YAML tag, such as `!include`, `!include_dir_named`, `!env_var` or `!secret`, before Home Assistant parses the text, because Home Assistant's loader runs such a tag while it parses: it would read a file, a folder or an environment variable. Home Assistant validates the text with its blueprint schema, as its own save does, and with the schema that the domain loads its blueprints with. The file gets the YAML that Home Assistant's own save writes: the same content with no comment. The dry run shows the file's text now and the new text, and each automation, script or template entity that uses the blueprint. When the file holds the new text already, the save changes nothing: it writes no record and reloads nothing.

After a save over a file that exists, Home Assistant reloads the blueprint's domain, as after its own save, so each entity that uses the blueprint runs the new version. The tool waits for that reload. Its result gives each entity that uses the blueprint with its state, or the reload's error. When an entity that ran before the save is unavailable after the reload, such as an automation with no value for a new input, the result is an error that names it. A save of a new file reloads nothing, unless an entity names its path already.

`config_tools__delete_blueprint` refuses a blueprint that an entity uses, as Home Assistant does, and its result names each such entity. Change or delete each one first.

Both tools take a path as Home Assistant lists it. A path with another suffix gets `.yaml` after it, as Home Assistant's own save does, so `x.txt` names the file `x.txt.yaml`. The tools refuse a path with a control character, a path from the root or from a drive, a path with `..` or `~`, a path that is a symbolic link, and a path whose real path leaves the domain's blueprint folder.

### How a tool changes something

A tool that changes something works in two calls, so that you see a change before it happens:

1. **The dry run.** A call with no change code changes nothing. It returns the item's YAML text now, the new YAML text, and a change code.
2. **The change.** A second call with that change code makes the change. The tool refuses the call when the item changed after the dry run, or when the call names another content than the dry run.

Before a change, the tool writes a record file with the item's configuration before and after, in the configuration folder under `config_tools/records`. For a dashboard, the record holds its whole configuration. To put an item back, save the configuration that its record holds.

For a dashboard's settings, the record holds the settings before and after. The record of a dashboard's removal holds its settings and its whole configuration. For a URL path with a hyphen, `config_tools__create_dashboard` and `config_tools__save_dashboard` can make the dashboard again from it. For a blueprint, the record holds the file's text before and after, and a save with the old text puts the file back.

`config_tools__delete_config_entry` works in the same two calls. Its dry run returns the entry with its entities and its devices, and no value of its configuration. Its record keeps the entry's options. For a helper, the options hold all of its settings, so the record lets you make the helper again. The record keeps no setup data of an integration, such as a login. Only a new setup makes such an entry again, and the dry run says so. You name an entry by its entry ID or by its short form, such as `template:X001`. The tool `config__get_config_entries` of Home Assistant returns the short form.

Home Assistant makes some entries itself, with the source `system`, and the UI shows no **Delete** for them. Core makes some of them again at each start, such as the backup entry, so the tool refuses such an entry by default. An integration can also make such an entry only while it holds no entry, such as the Voice support integration when its preview feature turns on. To replace that entry with an entry that you set up yourself, set `system_entry` to `true` in both calls. The dry run then warns that the integration can make the entry again, such as at the next start, unless another entry of that integration exists then.

`config_tools__update_config_entry` also works in two calls. It takes the entry in the same two forms, and one or more new values: the title, `pref_disable_polling` and `pref_disable_new_entities`. The two options are what the UI's menu item **System options** changes: `pref_disable_polling` true stops the entry's polling, and `pref_disable_new_entities` true makes each new entity that the entry adds start disabled. Its dry run returns the given values now and after, the entry's domain, whether the change reloads the entry, and a change code. The change sets the values as Home Assistant's own command does, and its record keeps the values from before the change. The tool refuses a title with no character other than a space, and each value that the entry holds already. When `pref_disable_polling` changes on a loaded entry, Home Assistant's command reloads the entry, and so does the tool. Its result then says whether the reload passed, and whether Home Assistant needs a restart because the entry did not unload.

A title change changes no device name, no entity name and no entity ID. Home Assistant keeps each of them in its registries, apart from the entry. Some integrations name a device or an entity with the entry's title when they set up the entry. Such a device or entity gets the new title at the entry's next setup, such as at a restart. A name that you gave it stays. After the change, Home Assistant runs the entry's update listeners, as after a rename in the UI, and some integrations reload their entry then.

`config_tools__set_exposure` also works in two calls, for 1 to 100 entities and one assistant. The assistant is `conversation` for Assist, or `cloud.alexa` or `cloud.google_assistant` for Home Assistant Cloud. Its record keeps the exposure of each entity from before the change.

`config_tools__set_category` takes the item's entity ID and the category's name. The UI shows a category on four pages, and each page has its own categories: automations, scripts, scenes and helpers. The tool takes the page from the entity's domain, and you can name it as the `scope`. The empty name takes the item out of its category. The tool deletes no category.

`config_tools__app_options` with only the app reads the app's options, and changes nothing. A change gives `options`, the keys to change, and each other key keeps its value. The Supervisor validates the new options in the dry run. Each value whose key names a credential, such as `password`, `token` or `code`, shows as `***` in each result. In a change, `***` where the read shows `***` keeps the value now, so you never type a credential that the read hid. The tool refuses each other `***`, such as one in a list item that you changed. The record keeps the whole options from before the change, and `restore_record` with the record's name puts them back. `restart` restarts the app after the change, or alone.

### Listening to MQTT and Bluetooth

`config_tools__read_mqtt_messages` and `config_tools__read_bluetooth_advertisements` subscribe through the UI's own commands, `mqtt/subscribe` and `bluetooth/subscribe_advertisements`, for at most 30 seconds, below the 60 seconds that Home Assistant gives one MCP request. The subscription ends at its time, at the tool's limit, and at each other way that the call ends, such as an error. A broker sends each retained message at once, so a read of one second gives the retained messages under a topic filter. Home Assistant first replays the last advertisement that it holds for each Bluetooth address, which can be old, and `max_age` leaves such rows out. An MQTT payload and an MQTT discovery payload pass the same mask as the app options, and Home Assistant's log mask.

### The helpers with no config entry

Nine kinds of helper have no config entry, so the tools of Home Assistant for config entries do not make them: `counter`, `input_boolean`, `input_button`, `input_datetime`, `input_number`, `input_select`, `input_text`, `schedule` and `timer`. The three helper tools are for these kinds. A helper of another kind, such as a template helper, is a config entry.

`config_tools__save_helper` takes the fields that the helper's UI form holds, such as `name`, `icon`, and `min` and `max` for an `input_number`. The dry run checks the fields with the schema of Home Assistant's command. Some rules run only in the command, such as a date or a time for an `input_datetime`, and the call then returns the refusal of Home Assistant and changes nothing. With no helper ID, the tool makes a new helper, and Home Assistant makes the ID from the name. For a helper that exists, give only the fields to change. A field with the value `null` goes back to its default, or leaves the helper when it has no default.

Home Assistant has no function that gives these helpers to an integration. The UI makes them with WebSocket API commands, and the tools send the same commands from inside Home Assistant, with the rights that the calling user holds. The developer documents of Home Assistant do not describe this use. So the integration tests make, change and delete one helper for each kind, nine in all, on a real instance.

A UI editor can save the same item at the same moment. The tool reads the file again directly before its write. It cannot take the editor's lock, so one of two saves in the same moment can be lost.

### How the converter makes a helper from a YAML entity

A YAML entity is an entity that a configuration YAML file defines, so the UI cannot edit it. A helper is an entity that the UI makes and edits, under **Settings → Devices & services → Helpers**. The converter makes a helper with the values of a YAML definition, and gives it the YAML entity's ID.

The converter handles these YAML entities:

- A template sensor, binary sensor, lock or cover with no trigger.
- A template entity with a trigger, as three parts, which a later paragraph describes.
- A `history_stats` sensor and a `statistics` sensor.
- A `filter` sensor. A filter helper holds one filter, so a sensor with several filters becomes a chain of filter helpers, one for each filter.

A conversion is these steps:

1. **The plan.** Call `config_tools__plan_conversion` with 1 to 10 entity IDs. This call is the converter's dry run. The tool checks each helper's form with the YAML definition's values. It makes nothing. It returns the helpers to make for each entity, or the reason why the converter refuses the entity, and a batch code. It also returns what the next two steps can start, as the next paragraphs say.
2. **The proof, for a filter sensor.** `config_tools__prove_conversion` makes the plan's helpers beside the YAML sensor. The last helper gets the YAML sensor's entity ID with `_proof` at its end, so you can compare the two.
3. **The YAML.** Take each YAML definition in the batch out of its YAML file, and reload its YAML domain under **Settings → Tools → YAML**. The converter never writes a YAML file, never reloads a YAML domain and never restarts.
4. **The conversion.** Call `config_tools__convert_entities` with the same entity IDs and the batch code. For each entity, the tool writes a record and makes the helper. It then gives the helper the old registry entry, with the entity ID and the settings, reloads the helper, and checks its state. The entity keeps its history, because its entity ID does not change. A helper whose form stops leaves the old entity as it was.

The reload and the conversion each take an entity to `unavailable` and back. The reload does this to each YAML entity that has the batch's kind, and a helper that reads such an entity can follow it. An automation can start at such a change. The plan lists each one in `automations_that_can_start`, with the entity, the cause and the steps at which it fires. `away` is the change to `unavailable`. `pending` is the change from `unavailable` to `unknown`, which an entity with no value yet shows, such as a filter helper before its source changes. `back` is the return to the value. A row with `check` names a trigger that the rules cannot judge, such as a template trigger. The rules follow the triggers in Home Assistant's source. A purpose-specific trigger, such as `lock.locked`, ignores `unavailable` and `unknown`, and a State trigger with `not_from` and `not_to` for both states starts at no step. Change such an automation before the reload, or accept the run.

The plan also lists, for each entity, the entities that its helpers read and that have no entity, in `sources_without_entity`. Such a source shows no state, or only a state that Home Assistant restored at a start with no integration behind it. The helper then shows a wrong value, as the YAML entity did.

The converter refuses an entity when its helper form cannot hold the YAML definition, and the plan gives the reason. A YAML option with no field in the form refuses the entity, such as an icon template, attributes or a picture. To convert the entity without that option, name the loss for its entity ID in the plan's `accept_losses`.

A template entity with a trigger has no helper form, so it becomes three parts. First make a helper that stores its value, with `config_tools__save_helper`, and an automation with its trigger that writes the value there, with `config_tools__save_automation`. Then give the plan the state template that reads the storing helper, in `state_templates` for the entity ID. The converter makes the template helper with that state, and the plan names the trigger as lost. For a binary sensor with `auto_off`, a timer is the storing helper: the automation starts it when the source turns on and cancels it at each other change, and the state template is `{{ is_state('timer.<its ID>', 'active') }}`. The storing helper and the automation can take the entity's name. Each one then has the entity's object ID in its own domain, so a search for that object ID shows the three parts.

A conversion stops at the first check that fails, and it undoes nothing. Its error names the entity and the step. A second call with the same batch code continues from the records. Each plan has its own batch code, and a new plan for the same entities makes the earlier plan's code invalid. The converter keeps its files in the configuration folder under `config_tools/converter`: each batch's plan, and under `records` one record for each entity, with its YAML definition, its registry entry with the registry ID, and its state before the conversion. The move keeps the registry entry, so a reference by its registry ID, such as a device trigger, keeps working. A move that changes the registry ID stops the conversion.

The last step of a conversion compares the helper's state with the state that the YAML entity had at the plan: the unit, the state class and the device class. A difference stops the conversion of that entity. Home Assistant shows a sensor in a unit that the instance's unit system holds, such as `L/min` for `gal/min`. When the helper shows another unit than the YAML entity showed, the converter sets the helper's display unit to the YAML entity's unit. The conversion's result then holds a warning. The recorder keeps the YAML entity's states and the helper's states under one entity ID, so the entity's history continues.

A proof or a conversion can take longer than the 60 seconds that Home Assistant gives one MCP request. So each one runs inside Home Assistant, and a call waits 45 seconds for it. A call that the run outlives returns `running`, and a second call with the same arguments waits for the result.

## Debug logging

Turn on debug logging for the integration under **Settings → Devices & services → Config Tools**. Each tool call then writes a record with the tool's name and its arguments, and a record with its outcome and the time that it took. An argument that names an item shows its value, such as an entity ID. Another argument, such as a configuration, shows only its type and its size, because it can hold a secret. The converter writes a record at the end of each dry run, and at the start, the end or the stop of each step in a conversion.

## What it needs

- Home Assistant 2026.12.2, the version that the tests ran against. Its own tools `automation__get_config`, `script__get_config` and `scene__get_config` read an automation, a script and a scene, so this integration has no tool that reads them.
- On a later version, most tools work through public interfaces. The helper tools, the three tools for a dashboard's settings, the blueprint tools, the exposure tool and the dashboard resource tool also use parts of core that have no public interface. When such a part changed, the tool refuses the call and names the running version.
- For the converter: Home Assistant 2026.12.2. A proof and a conversion stop on another version, because the converter uses the helper forms and private functions of Home Assistant, and its tests ran against that version.
- An administrator. The tool set **Home Assistant** is for administrators only.
- For an MCP client: **Model Context Protocol** turned on under **Settings → System → AI**. The client then uses the URL that this card shows for the set **Home Assistant**, which ends in `/api/mcp/homeassistant`.

## Install

### Marketplace (recommended)

The Marketplace replaced HACS in Home Assistant 2026.11.

1. Open **Settings → Marketplace**.
2. Select **Add from link** in the upper-right corner.
3. Under **GitHub link**, enter `https://github.com/ColColonCleaner/ha-config-tools`, and select **Add**. If the Marketplace asks you to connect GitHub, do that first.
4. Select **Config Tools** in the Marketplace's list of repositories. Then select **Install**, and **Install** again in the dialog.

A first install needs no restart: Home Assistant loads the integration at once, and you can go on with [Setup](#setup).

A new version shows under **Settings → Updates**. After an update, restart Home Assistant. A repair under **Settings → System → Repairs** asks for the restart, and you can restart from that repair.

### Manual

Download the newest release's source code from the [releases page](https://github.com/ColColonCleaner/ha-config-tools/releases), and unpack it. Copy its folder `custom_components/config_tools` into your `config/custom_components/` folder and restart Home Assistant.

## Setup

1. Open **Settings → Devices & services**, and select **Add integration**.
2. Select **Config Tools**, and confirm the one step. It has no option.

The set **Home Assistant** then holds the tools. To take them out again, delete the integration's entry.

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md) holds the repository's standards: the validation before a commit, the [terminology](CONTRIBUTING.md#terminology), and the release steps.

## License

[MIT](LICENSE)
