# Contributing to ha-config-tools

Issues and pull requests are welcome. Please include your Home Assistant version, the tool's name, and its result.

The [README](README.md) holds what the integration's user needs. This document holds the repository's standards: the validation before a commit, the [terminology](#terminology), and the release steps.

## Validation

Before each commit, run the full validation with one command:

```bash
python scripts/validate.py
```

The script runs the unit tests, the static checks, two type checks, hassfest and the integration tests, and it has no option that skips a check. It exits with 1 when a check fails or cannot run. The comment at the top of [scripts/validate.py](scripts/validate.py) names the seven environment variables that the script reads.

hassfest is the tool that the Home Assistant project uses to validate an integration's manifest, translations and services. The project does not release it as a package. So the script runs, with Docker, the container image that the GitHub action `home-assistant/actions/hassfest` runs, on your machine or on a host that the script reaches with `ssh`. The script names the image by its digest, and the container gets no network and no volume. The script also fails for a hassfest warning, which hassfest itself lets pass.

To make git refuse a commit that fails a check, add a `pre-commit` hook to your clone that runs `python scripts/validate.py --tree-is-the-commit`. With that option, the script first compares the working tree with the staged changes. This check fails when a tracked file holds a change that is not staged, or when a file is untracked. The other checks read the working tree, so they check the commit only when the two are the same.

The Validate workflow also runs the HACS action, with which the HACS project validates a custom repository. That action reads the repository on GitHub, so it cannot run locally.

These commands run the script's checks one at a time from the repository's root, apart from hassfest and the second type check:

```bash
python -m unittest discover -s tests
ruff check .
ruff format --check .
mypy
```

The tests need Python 3.12 or later and the package `PyYAML`. They run against stand-ins, so they need no Home Assistant installation. The static checks and the format check need ruff 0.17.5, and the type checks need mypy 2.4.1. Those are the versions that the Validate workflow installs. `ruff.toml` and `mypy.ini` hold the settings. To format changed code, run `ruff format .`.

The command `mypy` does not read Home Assistant, so its result is the same on every machine. It checks the calls inside the integration, and each name from Home Assistant has the type `Any` there. A second type check reads the types of Home Assistant from the source of its core. It needs a clone of that source at the tag of your Home Assistant version, and it runs no code from that clone:

```bash
git clone --depth 1 --branch 2026.12.2 https://github.com/home-assistant/core ../home-assistant-core
MYPYPATH=../home-assistant-core mypy --config-file mypy-homeassistant.ini
```

On Windows, set `MYPYPATH` with your shell's syntax. The Validate workflow runs both type checks.

## Integration tests

The integration tests are the files in the folder `integration_tests`. They run against a Home Assistant test instance. They speak to it as an MCP client does: one JSON-RPC request in each HTTP POST to `/api/mcp/homeassistant`. A test makes its own items through the UI editors' endpoints and calls a tool. It compares the result with what Home Assistant holds, and deletes its items.

The dashboard tools' tests make and read their dashboard over Home Assistant's WebSocket API, because a dashboard has no other interface. So the integration tests need the package `websockets`, and they run with version 17.4.

**Never use an instance that a home depends on.** The tests make and delete automations, scripts, scenes, dashboards, helpers, blueprints and a YAML package there, and the validation restarts it.

The test instance needs these four things:

- The same Home Assistant version as the instance that runs the integration.
- **Model Context Protocol** turned on under **Settings → System → AI**.
- An administrator, and a long-lived access token of that administrator.
- The converter tests' fixture package, which the next section describes.

### The fixture package

The converter's tests need YAML entities on the test instance, and Home Assistant has no interface that writes a YAML file. So the test instance holds [integration_tests/fixtures/config_tools_test.yaml](integration_tests/fixtures/config_tools_test.yaml) as a package of its configuration. To put it there:

1. Copy the file into the folder `packages` in the test instance's configuration folder, with the name `config_tools_test.yaml`.
2. Make sure that the test instance's `configuration.yaml` loads that folder:

   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```

3. Check the configuration, and restart Home Assistant.

The file's first sensor holds the file's version as its state. The tests compare that state with `FIXTURE_VERSION` in `integration_tests/test_converter.py`, and they fail with that reason for another version. When you change the file, raise both numbers, and put the file on the test instance again.

The tests in `integration_tests/test_converter.py` plan a conversion for each entity in the package, and they make the proof helpers for its filter sensor and delete them. They convert no entity in the package, so the package stays as it is.

### The test of a whole conversion

`integration_tests/test_conversion.py` converts a batch of YAML entities, from the plan to the helpers. It puts [integration_tests/fixtures/config_tools_conversion.yaml](integration_tests/fixtures/config_tools_conversion.yaml) on the test instance as a second package, with the command of `CONFIG_TOOLS_TEST_PACKAGE`, and reloads the YAML domains. After the plan and the proof, it removes that package, reloads again, and converts. Then it compares each helper with its YAML entity: the registry entry's entity ID, name and icon, the state's unit and classes, and the recorded states before and after the conversion under one entity ID. At its end it deletes each helper that it made.

`integration_tests/test_trigger_conversion.py` does the same for a template binary sensor with a trigger and `auto_off`, from the package [integration_tests/fixtures/config_tools_trigger.yaml](integration_tests/fixtures/config_tools_trigger.yaml). It makes a timer with the helper tool and an automation with the automation tool. Then it converts the entity with a state template that reads the timer. It measures the YAML entity's behaviour first, and then the three parts' behaviour. One check is a further trigger while the source is on, which starts the time again. The timer and the automation take the entity's name, so the three parts have one object ID in three domains, and the automation gets a category from the category tool.

The tests reload the YAML domains `template`, `filter`, `history_stats` and `statistics` with their reload actions. Home Assistant has such an action only for an integration that it loaded. The earlier section's fixture package loads all four.

The validation script takes four environment variables for these tests. `CONFIG_TOOLS_TEST_URL` holds the test instance's base URL, and `CONFIG_TOOLS_TEST_TOKEN` holds the token. `CONFIG_TOOLS_TEST_DEPLOY` holds a command that puts a build on the test instance and restarts it. The script gives that command the folder `custom_components` as a tar stream on its standard input. So the tests always run against the working tree's code.

`CONFIG_TOOLS_TEST_PACKAGE` holds a command that changes a YAML package on the test instance, with no restart of Home Assistant. The test of a conversion needs it, because a conversion needs a change of a YAML file between the plan and the conversion. The test adds `<name> <file>` to the command, to put a YAML file as the package `<name>`, or `--remove <name>`, to remove that package. The command must exit with 0 only when the test instance's configuration holds the change and passed Home Assistant's configuration check.

The check fails when one variable has no value. The Validate workflow on GitHub has no test instance, so it does not run this check.

A fifth variable is optional. `CONFIG_TOOLS_TEST_VERSION_CHECK` holds a command that exits with 0 when the test instance runs the Home Assistant version that the tests must prove. The script runs it before the deploy. When it fails, no build goes to the test instance, and no integration test runs.

A sixth variable is optional. The MQTT tests in `integration_tests/test_mqtt_bluetooth_and_apps.py` need a loaded MQTT entry on the test instance, such as one for a broker app on that instance. With no such entry, they skip. With `CONFIG_TOOLS_TEST_REQUIRE_BROKER` set to `1`, they fail instead, so a test instance that lost its broker cannot pass the validation unseen.

To run the tests alone, against a build that is on the test instance:

```bash
python -m unittest discover -s integration_tests
```

## How the code is split

A module that needs no Home Assistant imports nothing from it, such as `items.py`, `pointers.py`, `dashboard_settings.py`, `blueprint_paths.py` and `blueprint_text.py`. Its tests call it directly. A module that calls Home Assistant holds as little logic as possible, such as `definitions.py` and `tools.py`. Its tests run it against the stand-ins of `tests/support.py`.

The package `converter` follows the same split. Its modules `mapping.py`, `loader.py`, `plan.py`, `storage.py` and `engine.py` import nothing from Home Assistant. The engine reaches Home Assistant only through an object in the form `engine.Api`, and `api.py` holds the real one, with one thin method for each call. So the engine's tests run its steps against a stand-in.

The integration calls the functions of Home Assistant core, and it copies no text of core's source.

## A new Home Assistant version

The converter sends the values of a YAML definition to the helper forms of Home Assistant, and `converter/api.py` calls private functions in the entity registry and in the template form. A release of Home Assistant can change each of them. So a proof and a conversion stop on a version other than `TESTED_VERSION` in `converter/mapping.py`.

The helper tools also use a part of Home Assistant that its developer documents do not describe for an integration. `commands.py` sends a WebSocket API command from inside Home Assistant, through the WebSocket API's class `ActiveConnection`. The three tools for a dashboard's settings send the UI's dashboard commands the same way. The blueprint tools read core's blueprint object for a domain from the data that its integration `blueprint` holds, as Home Assistant's own blueprint tools do. The exposure tool reads core's store object for the exposure, and the dashboard resource tool reads the resource collection's store. These tools do not stop on another version. When one of these parts changed, `core_internals.py` turns the fault into the tool's refusal, which names the running version. The integration tests make, change and delete one helper for each kind, nine in all, one dashboard and one blueprint, so they find a change of these parts before a release.

To move the integration to a new version of Home Assistant:

1. Bring the test instance to that version.
2. Set `TESTED_VERSION` to it. Set the same tag in each command that clones the core source: in this document, in `mypy-homeassistant.ini` and in the Validate workflow. Set it as the minimum version `homeassistant` in `hacs.json`, so that the Marketplace offers the release to no older version. Name the version in the README and in the changelog. A unit test compares these places.
3. Clone the core source at that tag for `MYPYPATH`, and run the validation. The second type check finds a changed signature, and the integration tests find a changed form.

## Terminology

This repository uses one approved term for each concept in its documentation and its user-facing strings: the README, this document, the changelog, the config forms, the tool descriptions and the code comments. A second term for the same concept makes a reader ask whether it is a second concept.

| Concept | Approved term | Do not use |
|---|---|---|
| The tools that Home Assistant offers together to an AI model, such as **Home Assistant** and **Assist** | **tool set** | API, toolbox |
| One automation, script or scene, as its file holds it | **item** | entry, definition |
| The file in which a UI editor keeps its items, such as `automations.yaml` | **the UI's file**, or that editor's file | config file |
| The short code of an item's content, which a tool that writes compares before its write | **change code** | hash, token, version |
| An entity that a configuration YAML file defines, so the UI cannot edit it | **YAML entity** | legacy entity, manual entity |
| An entity that the UI makes and edits, under **Helpers** | **helper** | UI entity |
| What the UI's dialog for a dashboard edits: its URL path, title, icon, and its two choices for the sidebar and for an administrator | a dashboard's **settings** | details, properties |
| The text that the UI shows for a config entry, and that its menu item **Rename** changes | a config entry's **title**, as core names it | entry name, name, which can also be a device name or an entity name |
| A call that changes nothing, and that returns what a second call will do, with the code for that call | **dry run** | preview, simulation |
| What the converter's dry run returns for a batch of YAML entities: the helpers to make for each entity, or the reason of a refusal | **plan** | preview |
| The values of one helper's form in a plan | **proposal** | plan |
| The short code of a plan, which a proof and a conversion take | **batch code** | plan ID |
| A program that speaks the Model Context Protocol to Home Assistant, such as Claude Code | **MCP client** | agent, app |
| The integration, as the thing that acts | **this integration**, or `ha-config-tools` | its display name, which stands only where a step names what Home Assistant shows |
| A defect | **fault**, and a change **corrects** it | issue, bug |
| An entry in GitHub's issue list | **issue** | |
| Home Assistant sets the integration up | the integration's **setup** | start |
| The checks before a commit | **validation**, with a **check** as one part of it | |

## Releasing

Each version has a release on GitHub. Its tag is `v` plus the manifest's version, such as `v0.1.0`. Home Assistant shows that tag as the integration's version. For a repository with no release, Home Assistant shows a commit hash.

1. Set `version` in `custom_components/config_tools/manifest.json` to the new version. Give `CHANGELOG.md` an entry for that version, with the release date after the version, such as `## 0.1.0 - 2026-12-01`. Leave its section `Unreleased` empty.
2. Run `python scripts/validate.py`. When each check passes, commit, and push the commit to `main`.
3. Run `python scripts/release_notes.py` with the tag, such as `python scripts/release_notes.py v0.1.0`. It prints the release notes, or it says why the tag is wrong.
4. Make the tag on that commit, and push it:

```bash
git tag v0.1.0
git push origin v0.1.0
```

The workflow `Release` then runs `scripts/release_notes.py` on GitHub and makes the release, with the version's changelog entry as its notes. A tag that the script refuses gets no release.

If a run fails for a cause in the workflow, correct the workflow on `main`. Then start the workflow `Release` by hand in the `Actions` tab, and give it the tag. For a cause in the tagged commit, make a new version. In your own fork of this repository, GitHub runs no workflow until you enable GitHub Actions in the `Actions` tab.

Never move a tag that has a release, because Home Assistant installs by the tag. For a correction, make a new version.
