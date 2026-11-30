# Contributing to ha-config-tools

Issues and pull requests are welcome. Please include your Home Assistant version, the name of the tool, and its result.

The [README](README.md) holds what a user of the integration needs. This document holds the standards of the repository: the validation before a commit, the words of its texts, and the steps of a release.

## Validation

Before each commit, run the full validation with one command:

```bash
python scripts/validate.py
```

The script runs the unit tests, the static checks, two type checks, hassfest and the integration tests, and it has no option that skips a check. It exits with 1 when a check fails or cannot run. The comment at the top of [scripts/validate.py](scripts/validate.py) names the five environment variables that the script reads.

hassfest is the tool that the Home Assistant project uses to validate an integration's manifest, translations and services. The project does not release it as a package. So the script runs the container image of the GitHub action `home-assistant/actions/hassfest` with Docker, on your machine or on a host that the script reaches with `ssh`. The script names the image by its digest, and the container gets no network and no volume. The script also fails for a hassfest warning, which hassfest itself lets pass.

To make git refuse a commit that fails a check, add a `pre-commit` hook to your clone that runs `python scripts/validate.py --tree-is-the-commit`. With that option, the script first compares the working tree with the staged changes. This check fails when a tracked file holds a change that is not staged, or when a file is untracked. The other checks read the working tree, so they check the commit only when the two are the same.

The Validate workflow also runs the HACS action, with which the HACS project validates a custom repository. That action reads the repository on GitHub, so it cannot run locally.

These commands run the script's checks one at a time from the root of the repository, apart from hassfest and the second type check:

```bash
python -m unittest discover -s tests
ruff check .
ruff format --check .
mypy
```

The tests need Python 3.12 or later and the package `PyYAML`. They run against stand-ins, so they need no Home Assistant installation. The static checks and the format check need ruff 0.17.5, and the type checks need mypy 2.4.1. Those are the versions that the Validate workflow installs. `ruff.toml` and `mypy.ini` hold the settings. To format changed code, run `ruff format .`.

The command `mypy` does not read Home Assistant, so its result is the same on every machine. It checks the calls inside the integration, and each name from Home Assistant has the type `Any` there. A second type check reads the types of Home Assistant from the source of its core. It needs a clone of that source at the tag of your Home Assistant version, and it runs no code from that clone:

```bash
git clone --depth 1 --branch 2026.11.3 https://github.com/home-assistant/core ../home-assistant-core
MYPYPATH=../home-assistant-core mypy --config-file mypy-homeassistant.ini
```

On Windows, set `MYPYPATH` with your shell's syntax. The Validate workflow runs both type checks.

## Integration tests

The integration tests are the files of the folder `integration_tests`. They run against a test instance of Home Assistant, and they speak to it as an MCP client does: one JSON-RPC request in each HTTP POST to `/api/mcp/homeassistant`. A test makes its own items through the endpoints of the UI's editors, calls a tool, compares the result with what Home Assistant holds, and deletes its items.

The tests of the dashboard tools make and read their dashboard over the WebSocket API of Home Assistant, because a dashboard has no other interface. So the integration tests need the package `websockets`, and they run with version 17.4.

**Never use an instance that a home depends on.** The tests make and delete automations, scripts, scenes and a dashboard there, and the validation restarts it.

The test instance needs these three things:

- The same Home Assistant version as the instance that runs the integration.
- **Model Context Protocol** turned on under **Settings → System → AI**.
- An administrator, and a long-lived access token of that administrator.

The validation script takes three environment variables for these tests. `CONFIG_TOOLS_TEST_URL` holds the base URL of the test instance, and `CONFIG_TOOLS_TEST_TOKEN` holds the token. `CONFIG_TOOLS_TEST_DEPLOY` holds a command that puts a build on the test instance and restarts it. The script gives that command the folder `custom_components` as a tar stream on its standard input. So the tests always run against the code of the working tree.

The check fails when one of the three variables has no value. The Validate workflow on GitHub has no test instance, so it does not run this check.

A fourth variable is optional. `CONFIG_TOOLS_TEST_VERSION_CHECK` holds a command that exits with 0 when the test instance runs the Home Assistant version that the tests must prove. The script runs it before the deploy. When it fails, no build goes to the test instance, and no integration test runs.

To run the tests alone, against a build that is on the test instance:

```bash
python -m unittest discover -s integration_tests
```

## How the code is split

A module that needs no Home Assistant imports nothing from it, such as `items.py` and `pointers.py`. Its tests call it directly. A module that calls Home Assistant holds as little logic as possible, such as `automations.py` and `tools.py`. Its tests run it against the stand-ins of `tests/support.py`.

The integration calls the functions of Home Assistant core, and it copies no text of core's source.

## One word for one thing

This repository uses one word for one thing in each of its texts: the README, this document, the changelog, the forms, the tool descriptions and the comments. A second word for the same thing makes a reader ask if it is a second thing.

| The thing | Its word | Not for this thing |
|---|---|---|
| The tools that Home Assistant offers together to an AI model, such as **Home Assistant** and **Assist** | **tool set** | API, toolbox |
| One automation, script or scene, as its file holds it | **item** | entry, definition |
| The file in which an editor of the UI keeps its items, such as `automations.yaml` | **the UI's file**, or the file of that editor | config file |
| The short code of an item's content, which a tool that writes compares before its write | **change code** | hash, token, version |
| A program that speaks the Model Context Protocol to Home Assistant, such as Claude Code | **MCP client** | agent, app |
| The integration, as the thing that acts | **this integration**, or `ha-config-tools` | its display name, which stands only where a step names what Home Assistant shows |
| A defect | **fault**, and a change **corrects** it | issue, bug |
| An entry of the issue list on GitHub | **issue** | |
| Home Assistant sets the integration up | the integration's **setup** | start |
| The checks before a commit | **validation**, with a **check** as one part of it | |

## Releasing

Each version has a release on GitHub. Its tag is `v` plus the manifest's version, such as `v0.1.0`. Home Assistant shows that tag as the integration's version. For a repository with no release, Home Assistant shows a commit hash.

1. Set `version` in `custom_components/config_tools/manifest.json` to the new version. Give `CHANGELOG.md` an entry for that version, with the date of the release after the version, such as `## 0.1.0 - 2026-12-01`. Leave its section `Unreleased` empty.
2. Run `python scripts/validate.py`. When each check passes, commit, and push the commit to `main`.
3. Run `python scripts/release_notes.py` with the tag, such as `python scripts/release_notes.py v0.1.0`. It prints the notes of the release, or it says why the tag is wrong.
4. Make the tag on that commit, and push it:

```bash
git tag v0.1.0
git push origin v0.1.0
```

The workflow `Release` then runs `scripts/release_notes.py` on GitHub and makes the release, with the changelog entry of the version as its notes. A tag that the script refuses gets no release.

If a run fails for a cause in the workflow, correct the workflow on `main`. Then start the workflow `Release` by hand in the `Actions` tab, and give it the tag. For a cause in the tagged commit, make a new version. In your own fork of this repository, GitHub runs no workflow until you enable GitHub Actions in the `Actions` tab.

Never move a tag that has a release, because Home Assistant installs by the tag. For a correction, make a new version.
