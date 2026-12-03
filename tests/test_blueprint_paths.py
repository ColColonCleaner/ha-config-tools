"""The domains and the file paths of blueprints, with no Home Assistant."""

from __future__ import annotations

import unittest

from support import load

paths = load("blueprint_paths")


class DomainTest(unittest.TestCase):
    """The three domains that have blueprints."""

    def test_each_domain_with_blueprints_passes(self) -> None:
        for domain in ("automation", "script", "template"):
            with self.subTest(domain=domain):
                self.assertEqual(paths.check_domain(domain), domain)

    def test_other_domain_is_refused_with_the_three_names(self) -> None:
        with self.assertRaises(paths.PathRefused) as caught:
            paths.check_domain("scene")
        self.assertIn("automation, script, template", str(caught.exception))


class PathTest(unittest.TestCase):
    """A blueprint's path inside its domain's blueprint folder."""

    def test_path_with_the_suffix_stays_as_it_is(self) -> None:
        for path in (
            "motion.yaml",
            "homeassistant/motion_light.yaml",
            "a/b/c-d e.yaml",
        ):
            with self.subTest(path=path):
                self.assertEqual(paths.blueprint_path(path), path)

    def test_path_with_no_suffix_gets_it_as_core_save_gives_it(self) -> None:
        self.assertEqual(paths.blueprint_path("mine/motion"), "mine/motion.yaml")

    def test_path_that_can_leave_the_folder_is_refused(self) -> None:
        # Core's safe path rule refuses "~" and a run of dots, and a path from the
        # root or from a drive names no file in the folder.
        for path in (
            "",
            "/etc/motion.yaml",
            "C:/motion.yaml",
            "../motion.yaml",
            "mine/../../motion.yaml",
            "~/motion.yaml",
            "mine/..yaml",
        ):
            with (
                self.subTest(path=path),
                self.assertRaises(paths.PathRefused) as caught,
            ):
                paths.blueprint_path(path)
            self.assertIn("path", str(caught.exception))

    def test_path_that_core_lists_in_another_form_is_refused(self) -> None:
        # Home Assistant lists a blueprint by its path from the folder, with "/"
        # between folders, so the tool takes only that form.
        for path in ("mine//motion.yaml", "./motion.yaml", "mine/./motion.yaml"):
            with self.subTest(path=path), self.assertRaises(paths.PathRefused):
                paths.blueprint_path(path)
        with self.assertRaises(paths.PathRefused) as caught:
            paths.blueprint_path("mine\\motion.yaml")
        self.assertIn("/", str(caught.exception))

    def test_path_with_a_control_character_is_refused(self) -> None:
        for path in ("mine/a\x00.yaml", "a\nb.yaml", "a\x1f.yaml", "a\x7f.yaml"):
            with (
                self.subTest(path=path),
                self.assertRaises(paths.PathRefused) as caught,
            ):
                paths.blueprint_path(path)
            self.assertIn("control character", str(caught.exception))

    def test_path_of_another_machine_or_drive_is_refused(self) -> None:
        for path in (
            "//server/share/x.yaml",
            "\\\\server\\share\\x.yaml",
            "C:x.yaml",
            "c:/x.yaml",
        ):
            with self.subTest(path=path), self.assertRaises(paths.PathRefused):
                paths.blueprint_path(path)

    def test_path_with_another_suffix_gets_the_suffix_yaml_after_it(self) -> None:
        # Core's save adds .yaml to each path that does not end with it, so x.txt
        # names the file x.txt.yaml.
        self.assertEqual(paths.blueprint_path("x.txt"), "x.txt.yaml")

    def test_record_key_names_the_domain_and_the_path(self) -> None:
        self.assertEqual(
            paths.record_key("automation", "mine/motion.yaml"),
            "automation-mine/motion.yaml",
        )


if __name__ == "__main__":
    unittest.main()
