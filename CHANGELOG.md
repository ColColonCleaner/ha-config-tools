# Changelog

## Unreleased

## 0.1.0

The first version has thirteen tools. Nine are for the automations, the scripts and the scenes that the editors of the UI hold. Four are for the dashboards.

- **The frame of the integration.** One config entry with no option, and the file `llm.py`, from which Home Assistant takes the tools for the tool set **Home Assistant**. The integration offers no tool to another tool set, and no tool while its entry is not loaded.
- **The tool `config_tools__get_automation`.** It takes the entity ID or the ID of one automation that the automation editor holds. It returns the configuration, the same as YAML text, and a change code of that content. It only reads.
- **The tools `config_tools__save_automation` and `config_tools__delete_automation`.** Each one makes a dry run when the call has no change code: it changes nothing, and returns the YAML text now, the new YAML text and a change code. A second call with that code makes the change. The tool refuses the call when the automation changed after the dry run. Home Assistant validates a configuration before a save, and loads the automation after it.
- **The same three tools for a script and for a scene:** `config_tools__get_script`, `config_tools__save_script`, `config_tools__delete_script`, `config_tools__get_scene`, `config_tools__save_scene` and `config_tools__delete_scene`. A new script needs its object ID. After a save, Home Assistant loads the scripts or the scenes again, as it does after a save in the editor of the UI.
- **The tools `config_tools__list_dashboards` and `config_tools__get_dashboard`.** The first returns each dashboard with its URL path, its title, its mode and its number of views. The second returns an outline of one dashboard, or the part that a JSON Pointer names, such as `/views/2/cards/0`. Both only read.
- **The tool `config_tools__save_dashboard`.** It changes parts of a dashboard that the UI can edit, with a list of operations in the form of a JSON Patch: `add`, `remove` and `replace`. It makes a dry run when the call has no change code, and it saves the new whole configuration with the code. It refuses a dashboard of a YAML file. Home Assistant does not validate the configuration of a dashboard.
- **The tool `config_tools__list_dashboard_resources`.** It returns the resources that the dashboards load, such as the module of a custom card. It only reads.
- **A record file for each change,** in `config_tools/records` of the configuration folder, with the item's configuration before and after. The tool writes it before the change.
- **The repository's validation,** with one command: the unit tests against stand-ins, ruff, two type checks of mypy, hassfest in a container, and the integration tests.
- **The release of a version by its tag:** the workflow `Release` and `scripts/release_notes.py`, which checks the tag against the manifest and the changelog, and makes the release on GitHub with the changelog entry as its notes.
- **Integration tests on a test instance of Home Assistant.** The validation puts the build of the working tree on the test instance, and the tests call each tool over MCP, as an MCP client does.
