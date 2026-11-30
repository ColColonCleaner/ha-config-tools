# Changelog

## Unreleased

## 0.1.0

The first version: nine tools for the automations, the scripts and the scenes that the editors of the UI hold.

- **The frame of the integration.** One config entry with no option, and the file `llm.py`, from which Home Assistant takes the tools for the tool set **Home Assistant**. The integration offers no tool to another tool set, and no tool while its entry is not loaded.
- **The tool `config_tools__get_automation`.** It takes the entity ID or the ID of one automation that the automation editor holds. It returns the configuration, the same as YAML text, and a change code of that content. It only reads.
- **The tools `config_tools__save_automation` and `config_tools__delete_automation`.** Each one makes a dry run when the call has no change code: it changes nothing, and returns the YAML text now, the new YAML text and a change code. A second call with that code makes the change. The tool refuses the call when the automation changed after the dry run. Home Assistant validates a configuration before a save, and loads the automation after it.
- **The same three tools for a script and for a scene:** `config_tools__get_script`, `config_tools__save_script`, `config_tools__delete_script`, `config_tools__get_scene`, `config_tools__save_scene` and `config_tools__delete_scene`. A new script needs its object ID. After a save, Home Assistant loads the scripts or the scenes again, as it does after a save in the editor of the UI.
- **A record file for each change,** in `config_tools/records` of the configuration folder, with the item's configuration before and after. The tool writes it before the change.
- **The repository's validation,** with one command: the unit tests against stand-ins, ruff, two type checks of mypy, hassfest in a container, and the integration tests.
- **The release of a version by its tag:** the workflow `Release` and `scripts/release_notes.py`, which checks the tag against the manifest and the changelog, and makes the release on GitHub with the changelog entry as its notes.
- **Integration tests on a test instance of Home Assistant.** The validation puts the build of the working tree on the test instance, and the tests call each tool over MCP, as an MCP client does.
