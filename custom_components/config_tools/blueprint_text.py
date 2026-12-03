"""The tag check of a blueprint's YAML text, with no import from Home Assistant.

Home Assistant's YAML loader runs some tags while it parses a text: !include reads a
file, the four tags !include_dir_* read a folder, !env_var reads an environment
variable, and !secret reads secrets.yaml (annotatedyaml 1.0.2, src/annotatedyaml/
loader.py lines 242 to 360). A blueprint holds no such tag, and only the tag !input,
which marks a blueprint's input (components/blueprint/models.py lines 85 to 93 of
2026.12.0b3). So a tool refuses a text with another tag before Home Assistant's loader
parses it.

PyYAML's compose builds the text's nodes with their tags, and it constructs no value,
so the check runs no tag.
"""

from __future__ import annotations

from typing import Any

import yaml

# The one tag that a blueprint holds.
INPUT_TAG = "!input"
# The YAML standard's tags, which a parse resolves for each value with no tag of its
# own, such as a text or a number.
STANDARD = "tag:yaml.org,2002:"
# A standard tag in this name space makes an object of Python. Home Assistant's safe
# loader refuses it, and so does this check.
PYTHON = f"{STANDARD}python/"


class TextRefused(Exception):
    """A blueprint text that the tools do not parse. The message is for the caller."""


def _tag_refused(tag: str) -> bool:
    if tag == INPUT_TAG:
        return False
    return not tag.startswith(STANDARD) or tag.startswith(PYTHON)


def check_tags(text: str) -> None:
    """Refuse a text that does not parse, or that holds a tag other than !input.

    Each node is checked one time, also a node that an alias names again.
    """
    try:
        root: Any = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError as error:
        raise TextRefused(
            f"The blueprint text does not parse as YAML: {error}"
        ) from error
    waiting: list[Any] = [] if root is None else [root]
    seen: set[int] = set()
    while waiting:
        node = waiting.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        tag = str(node.tag)
        if _tag_refused(tag):
            raise TextRefused(
                f"The blueprint text holds the YAML tag {tag}, at line "
                f"{node.start_mark.line + 1}. A blueprint takes no tag other than "
                f"{INPUT_TAG}, and Home Assistant's loader runs such a tag while it "
                "parses, so the tool refuses the text."
            )
        if isinstance(node, yaml.MappingNode):
            for key, value in node.value:
                waiting.extend((key, value))
        elif isinstance(node, yaml.SequenceNode):
            waiting.extend(node.value)
