# ha-config-tools

An integration for Home Assistant that adds tools to the tool set **Home Assistant**. An administrator's AI model uses that tool set to work on the configuration. Home Assistant's integration **Model Context Protocol** serves the same set to an MCP client, such as Claude Code.

Home Assistant brings its own tools in that set. This integration adds only what that set does not hold. It runs no server of its own, and it keeps no access token: Home Assistant does the transport and the login.

## What it adds

| Tool | What it does |
|---|---|
| `config_tools__get_automation` | Returns one automation of the automation editor: its ID, its entity ID, its configuration, the same as YAML text, and a change code of that content. It only reads. |

An automation of another YAML file, such as a package, is not in the file of the automation editor, and the tool does not find it.

## What it needs

- Home Assistant 2026.11 or later.
- An administrator. The tool set **Home Assistant** is for administrators only.
- For an MCP client: **Model Context Protocol** turned on under **Settings → System → AI**. The client then uses the URL of the set **Home Assistant** on that card, which ends in `/api/mcp/homeassistant`.

## Install

### Marketplace (recommended)

The Marketplace replaced HACS in Home Assistant 2026.11.

1. Open **Settings → Marketplace**.
2. Select **Add from link** in the upper-right corner.
3. Under **GitHub link**, enter `https://github.com/ColColonCleaner/ha-config-tools`, and select **Add**. If the Marketplace asks you to connect GitHub, do that first.
4. Select **Config Tools** in the Marketplace's list of repositories. Then select **Install**, and **Install** again in the dialog.
5. Restart Home Assistant. A repair under **Settings → System → Repairs** asks for the restart, and you can restart from that repair.

To update later, open the repository in the Marketplace and install the new version, then restart Home Assistant.

### Manual

Download the source code of the newest [release](https://github.com/ColColonCleaner/ha-config-tools/releases), and unpack it. Copy its folder `custom_components/config_tools` into your `config/custom_components/` folder and restart Home Assistant.

## Setup

1. Open **Settings → Devices & services**, and select **Add integration**.
2. Select **Config Tools**, and confirm the one step. It has no option.

The tools are then part of the set **Home Assistant**. To take them out again, delete the integration's entry.

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md) holds the standards of the repository: the validation before a commit, and the words of its texts.

## License

[MIT](LICENSE)
