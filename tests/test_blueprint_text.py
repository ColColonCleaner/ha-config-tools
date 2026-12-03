"""The tag check of a blueprint's text, with no Home Assistant."""

from __future__ import annotations

import unittest

from support import load

text = load("blueprint_text")

BLUEPRINT = """\
blueprint:
  name: Motion light
  domain: automation
  input:
    sensor:
      name: Sensor
base: &base
  mode: single
triggers:
- trigger: state
  entity_id: !input sensor
  to: !!str on
actions: []
other:
  <<: *base
"""


class TagTest(unittest.TestCase):
    """Only the tag !input passes, and the check constructs no value."""

    def test_input_tags_anchors_and_standard_tags_pass(self) -> None:
        self.assertIsNone(text.check_tags(BLUEPRINT))

    def test_each_tag_that_runs_while_core_parses_is_refused_by_its_name(
        self,
    ) -> None:
        for tag, value in (
            ("!include", "secrets.yaml"),
            ("!include_dir_named", "packages"),
            ("!include_dir_merge_named", "packages"),
            ("!include_dir_list", "packages"),
            ("!include_dir_merge_list", "packages"),
            ("!env_var", "SUPERVISOR_TOKEN"),
            ("!secret", "wifi_password"),
            ("!custom", "x"),
        ):
            with self.subTest(tag=tag):
                with self.assertRaises(text.TextRefused) as caught:
                    text.check_tags(f"{BLUEPRINT}extra: {tag} {value}\n")
                self.assertIn(f"tag {tag}", str(caught.exception))

    def test_tag_in_a_key_a_list_or_a_verbatim_form_is_refused(self) -> None:
        for extra, tag in (
            ("? !include a\n: 1\n", "!include"),
            ("extra:\n- !env_var HOME\n", "!env_var"),
            ("extra: !<!include> secrets.yaml\n", "!include"),
            ("extra: !include_dir_named {}\n", "!include_dir_named"),
        ):
            with self.subTest(tag=tag), self.assertRaises(text.TextRefused) as caught:
                text.check_tags(BLUEPRINT + extra)
            self.assertIn(tag, str(caught.exception))

    def test_python_tag_is_refused(self) -> None:
        with self.assertRaises(text.TextRefused) as caught:
            text.check_tags(f"{BLUEPRINT}extra: !!python/name:os.system ''\n")
        self.assertIn("python/name:os.system", str(caught.exception))

    def test_text_that_does_not_parse_is_refused(self) -> None:
        with self.assertRaises(text.TextRefused) as caught:
            text.check_tags("blueprint: [")
        self.assertIn("does not parse as YAML", str(caught.exception))

    def test_alias_that_holds_itself_ends_the_check(self) -> None:
        self.assertIsNone(text.check_tags("a: &a [*a]\n"))


if __name__ == "__main__":
    unittest.main()
