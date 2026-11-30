# Changelog

## Unreleased

- **The frame of the integration.** One config entry with no option, and the file `llm.py`, from which Home Assistant takes the tools for the tool set **Home Assistant**. The integration offers no tool to another tool set, and no tool while its entry is not loaded.
- **The tool `config_tools__get_automation`.** It takes the entity ID or the ID of one automation that the automation editor holds. It returns the configuration, the same as YAML text, and a change code of that content. It only reads.
- **The repository's validation,** with one command: the unit tests against stand-ins, ruff, two type checks of mypy, hassfest in a container, and the integration tests.
- **Integration tests on a test instance of Home Assistant.** The validation puts the build of the working tree on the test instance, and the tests call each tool over MCP, as an MCP client does.
