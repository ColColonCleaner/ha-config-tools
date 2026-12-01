"""The script scripts/validate.py runs each validation check.

It lets no check pass by default.

The script's checks and the Validate workflow's checks must stay the same. hassfest must
run with no network and no volume, from an image that is named by its digest.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
from typing import Any
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location(
        "validate_script", ROOT / "scripts" / "validate.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["validate_script"] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_validate = _load()

_PASS_OUTPUT = (
    "Validating manifest... done in 0.00s\n\nIntegrations: 1\nInvalid integrations: 0\n"
)


def _scratch_environment(**more: str) -> dict[str, str]:
    """Return the environment for git in a scratch repository.

    These tests also run inside a git hook of this repository. git gives a hook variables
    such as GIT_DIR, and with them a git command in another folder acts on this
    repository. So a scratch repository gets none of them.
    """
    return {**_validate.without_git(os.environ), **more}


def _git(folder: Path, *arguments: str, **environment: str) -> str:
    """Run git in a scratch repository, with an identity and with no signature."""
    done = subprocess.run(
        [
            "git",
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *arguments,
        ],
        cwd=folder,
        env=_scratch_environment(**environment),
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout


class OutputTest(unittest.TestCase):
    """A check's text, from its module to the script's output."""

    def test_python_check_reads_each_character_that_its_module_prints(self) -> None:
        # The outer environment must not give the module its encoding.
        environment = {
            name: value
            for name, value in os.environ.items()
            if name.upper() not in ("PYTHONIOENCODING", "PYTHONUTF8")
        }
        passed, output = _validate.python_check(
            ("-c", "print('21.5 \\u00b0C \\u2713')"), environment
        )
        self.assertEqual((passed, output.strip()), (True, "21.5 °C ✓"))

    def test_output_takes_a_character_that_the_encoding_of_its_stream_lacks(
        self,
    ) -> None:
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="cp1252", newline="\n")
        with (
            mock.patch.object(sys, "stdout", stream),
            mock.patch.object(sys, "stderr", stream),
        ):
            _validate.robust_output()
            # The replacement character and a check mark, which cp1252 lacks, and a
            # degree sign, which it holds.
            text = f"{chr(0xFFFD)} {chr(0x2713)} {chr(0xB0)}C"
            code = _validate.run([("a check", lambda: (False, text))])
            stream.flush()
        self.assertEqual(code, 1)
        self.assertIn(b"FAIL  a check", raw.getvalue())
        escaped = "{0}ufffd {0}u2713 ".format(chr(92)).encode("ascii")
        self.assertIn(escaped + bytes([0xB0]) + b"C", raw.getvalue())


class ChecksTest(unittest.TestCase):
    """Which checks the script runs."""

    def test_each_python_check_of_the_workflow_is_a_check_of_the_script(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "validate.yaml").read_text(
            encoding="utf-8"
        )
        # Each step that runs a module, with no step that installs a package.
        steps = re.findall(r"\.venv/bin/python (-m (?!pip |venv ).+)", workflow)
        in_script = {
            " ".join(arguments) for _name, arguments in _validate.PYTHON_CHECKS
        }
        self.assertEqual(set(steps), in_script)
        self.assertEqual(len(steps), len(_validate.PYTHON_CHECKS))

    def test_hassfest_action_and_the_script_image_are_each_pinned(self) -> None:
        # Finding D10: the old name claimed that both run one image. The action runs
        # the untagged image, and the script runs a fixed digest, so the test checks
        # only that each one is pinned.
        workflow = (ROOT / ".github" / "workflows" / "validate.yaml").read_text(
            encoding="utf-8"
        )
        self.assertRegex(workflow, r"home-assistant/actions/hassfest@[0-9a-f]{40}\n")
        self.assertTrue(
            _validate.HASSFEST_IMAGE.startswith("ghcr.io/home-assistant/hassfest@")
        )

    def test_each_place_names_one_tag_of_the_core_source(self) -> None:
        # The workflow, CONTRIBUTING.md and the full type check's settings each give
        # the command that clones Home Assistant core. One tag serves all three.
        tags = []
        for name in (
            ".github/workflows/validate.yaml",
            "CONTRIBUTING.md",
            "mypy-homeassistant.ini",
        ):
            text = (ROOT / name).read_text(encoding="utf-8")
            found = re.findall(
                r"--branch (\S+) https://github\.com/home-assistant/core", text
            )
            self.assertEqual(len(found), 1, name)
            tags.extend(found)
        self.assertEqual(len(set(tags)), 1, tags)
        # A release tag such as 2026.11.3, or a beta tag such as 2026.12.0b3.
        self.assertRegex(tags[0], r"^\d{4}\.\d{1,2}\.\d+(b\d+)?$")
        # The converter stops on another version than the one of its tests, and the
        # type check reads the core source of that same version.
        mapping = (
            ROOT / "custom_components" / "config_tools" / "converter" / "mapping.py"
        )
        text = mapping.read_text(encoding="utf-8")
        tested = re.findall(r'^TESTED_VERSION = "([^"]+)"$', text, re.MULTILINE)
        self.assertEqual(tested, [tags[0]])
        # The README and the changelog tell a user which version the converter takes.
        for name in ("README.md", "CHANGELOG.md"):
            self.assertIn(tags[0], (ROOT / name).read_text(encoding="utf-8"), name)
        # The Marketplace offers a release only to this version or a later one
        # (finding D11).
        listing = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
        self.assertEqual(listing["homeassistant"], tags[0])
        self.assertIn("`hacs.json`", (ROOT / "CONTRIBUTING.md").read_text("utf-8"))

    def test_run_holds_each_check_one_time_with_the_integration_tests_last(
        self,
    ) -> None:
        names = [name for name, _check in _validate.checks({}, False)]
        self.assertEqual(
            names,
            [
                *(name for name, _a in _validate.PYTHON_CHECKS),
                "hassfest",
                "integration tests",
            ],
        )
        with_tree = [name for name, _check in _validate.checks({}, True)]
        self.assertEqual(with_tree, ["the working tree is the commit", *names])

    def test_no_argument_leaves_a_check_out(self) -> None:
        self.assertEqual(_validate.main(["--skip-hassfest"]), 2)

    def test_failed_check_gives_exit_code_1_and_the_later_checks_still_run(
        self,
    ) -> None:
        ran: list[str] = []

        def check(name: str, passed: bool):
            def run() -> tuple[bool, str]:
                ran.append(name)
                return passed, f"output of {name}"

            return name, run

        shown: list[str] = []
        code = _validate.run(
            [check("a", True), check("b", False), check("c", True)], shown.append
        )
        self.assertEqual(code, 1)
        self.assertEqual(ran, ["a", "b", "c"])
        self.assertIn("FAIL  b", shown)
        self.assertIn("      output of b", shown)
        self.assertNotIn("      output of a", shown)
        self.assertEqual(_validate.run([check("a", True)], shown.append), 0)

    def test_full_type_check_fails_with_no_path_of_the_core_source(self) -> None:
        passed, output = _validate.full_type_check({})
        self.assertFalse(passed)
        self.assertIn("MYPYPATH is not set", output)

    def test_full_type_check_fails_for_core_source_of_another_version(self) -> None:
        # Finding D10: a stale clone passed, because the check only tested that the
        # variable had a value.
        with tempfile.TemporaryDirectory() as folder:
            const = Path(folder) / "homeassistant" / "const.py"
            const.parent.mkdir()
            const.write_text(
                "MAJOR_VERSION: Final = 2026\n"
                "MINOR_VERSION: Final = 11\n"
                'PATCH_VERSION: Final = "3"\n',
                encoding="utf-8",
            )
            ran: list[Any] = []
            with mock.patch.object(
                _validate, "python_check", lambda *a: ran.append(a) or (True, "")
            ):
                passed, output = _validate.full_type_check({"MYPYPATH": folder})
        self.assertFalse(passed)
        self.assertIn("2026.11.3", output)
        self.assertIn(_validate.tested_version(), output)
        self.assertEqual(ran, [])

    def test_full_type_check_runs_for_core_source_of_the_tested_version(self) -> None:
        major, minor, patch = _validate.tested_version().split(".")
        with tempfile.TemporaryDirectory() as folder:
            const = Path(folder) / "homeassistant" / "const.py"
            const.parent.mkdir()
            const.write_text(
                f"MAJOR_VERSION: Final = {major}\n"
                f"MINOR_VERSION: Final = {minor}\n"
                f'PATCH_VERSION: Final = "{patch}"\n',
                encoding="utf-8",
            )
            ran: list[Any] = []
            with mock.patch.object(
                _validate, "python_check", lambda *a: ran.append(a) or (True, "")
            ):
                passed, _output = _validate.full_type_check({"MYPYPATH": folder})
        self.assertTrue(passed)
        self.assertEqual(len(ran), 1)


class HassfestTest(unittest.TestCase):
    """How the script runs hassfest, and how it reads the result."""

    def test_image_is_named_by_its_digest(self) -> None:
        self.assertRegex(
            _validate.HASSFEST_IMAGE,
            r"^ghcr\.io/home-assistant/hassfest@sha256:[0-9a-f]{64}$",
        )

    def test_container_gets_no_network_no_volume_and_no_pull(self) -> None:
        command = _validate.hassfest_command(None)
        self.assertEqual(command[:2], ["docker", "run"])
        for option, value in (("--network", "none"), ("--pull", "never")):
            self.assertEqual(command[command.index(option) + 1], value)
        self.assertEqual(command[command.index("--cap-drop") + 1], "ALL")
        self.assertIn("--rm", command)
        for option in ("-v", "--volume", "--mount", "--privileged", "--volumes-from"):
            self.assertNotIn(option, command)

    def test_ssh_arguments_send_the_same_docker_command_to_the_host(self) -> None:
        command = _validate.hassfest_command("-o ConnectTimeout=20 builder@buildhost")
        self.assertEqual(command[:3], ["ssh", "-o", "BatchMode=yes"])
        self.assertEqual(command[3:6], ["-o", "ConnectTimeout=20", "builder@buildhost"])
        # The host's shell gets one string, which splits into the docker command again.
        self.assertEqual(shlex.split(command[6]), _validate.hassfest_command(None))
        self.assertEqual(len(command), 7)

    def test_tar_stream_holds_only_the_files_that_git_tracks(self) -> None:
        # An untracked file, such as an editor's swap file, stays out (L18).
        manifest = "custom_components/config_tools/manifest.json"
        with mock.patch.object(_validate, "tracked_files", return_value=[manifest]):
            stream = _validate.integration_tar()
        with tarfile.open(fileobj=io.BytesIO(stream)) as archive:
            self.assertEqual(archive.getnames(), [manifest])

    def test_tar_stream_holds_the_integration_and_no_cache(self) -> None:
        with tarfile.open(fileobj=io.BytesIO(_validate.integration_tar())) as archive:
            names = archive.getnames()
        self.assertIn("custom_components/config_tools/manifest.json", names)
        self.assertIn("custom_components/config_tools/translations/en.json", names)
        self.assertEqual([name for name in names if "__pycache__" in name], [])
        self.assertTrue(all(name.startswith("custom_components") for name in names))

    def test_pass_needs_the_result_line_and_no_finding(self) -> None:
        verdict = _validate.hassfest_verdict
        self.assertTrue(verdict(0, _PASS_OUTPUT))
        # hassfest exits with 0 for a warning.
        warning = _PASS_OUTPUT + "* [WARNING] [CONFIG_SCHEMA] a text\n"
        self.assertFalse(verdict(0, warning))
        self.assertFalse(
            verdict(1, "Invalid integrations: 1\n* [ERROR] [MANIFEST] x\n")
        )
        # A run with no result line, such as a docker error, is no pass.
        self.assertFalse(verdict(0, ""))
        self.assertFalse(verdict(125, _PASS_OUTPUT))

    def test_build_that_cannot_be_made_names_its_reason(self) -> None:
        # Finding D8: a tracked file that is gone, and a git that fails, were reported
        # as a missing docker, or ended the run with a traceback.
        gone = "custom_components/config_tools/no_such_file.py"
        failed = subprocess.CalledProcessError(
            128, ["git", "ls-files"], stderr=b"fatal: not a git repository"
        )
        for patch, text in (
            ({"return_value": [gone]}, "no_such_file.py"),
            ({"side_effect": failed}, "not a git repository"),
        ):
            with self.subTest(text=text):
                with mock.patch.object(_validate, "tracked_files", **patch):
                    passed, output = _validate.hassfest_check({})
                self.assertFalse(passed)
                self.assertIn(text, output)
                self.assertNotIn("is not on this machine", output)

    def test_missing_program_is_a_failed_check_and_no_crash(self) -> None:
        saved = _validate.HASSFEST_DOCKER
        _validate.HASSFEST_DOCKER = ("no-such-program-of-this-test", "run")
        try:
            passed, output = _validate.hassfest_check({"PATH": ""})
        finally:
            _validate.HASSFEST_DOCKER = saved
        self.assertFalse(passed)
        self.assertIn("is not on this machine", output)


class IntegrationCheckTest(unittest.TestCase):
    """The check that puts the build on a test instance and runs the integration tests.

    No test here reaches an instance. A stand-in for the deploy command records what it
    got, and a stand-in for the test file run records its arguments.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        folder = Path(self._tmp.name)
        self.seen = folder / "members.txt"
        script = folder / "deploy.py"
        script.write_text(
            "import io, sys, tarfile\n"
            "data = sys.stdin.buffer.read()\n"
            "with tarfile.open(fileobj=io.BytesIO(data)) as archive:\n"
            "    names = archive.getnames()\n"
            "open(sys.argv[1], 'w', encoding='utf-8').write('\\n'.join(names))\n"
            "print('the build is in place')\n"
            "sys.exit(int(sys.argv[2]))\n",
            encoding="utf-8",
        )
        self.deploy = (
            f'"{Path(sys.executable).as_posix()}" "{script.as_posix()}" '
            f'"{self.seen.as_posix()}"'
        )
        self.version_seen = folder / "version.txt"
        version_script = folder / "version.py"
        version_script.write_text(
            "import os, sys\n"
            "when = 'after' if os.path.exists(sys.argv[1]) else 'before'\n"
            "open(sys.argv[2], 'w', encoding='utf-8').write(when)\n"
            "print('the version check ran')\n"
            "sys.exit(int(sys.argv[3]))\n",
            encoding="utf-8",
        )
        self.version_check = (
            f'"{Path(sys.executable).as_posix()}" "{version_script.as_posix()}" '
            f'"{self.seen.as_posix()}" "{self.version_seen.as_posix()}"'
        )
        self.ran: list[tuple[str, ...]] = []

        def python_check(arguments, environment):
            self.ran.append(tuple(arguments))
            return True, "the integration tests ran\n"

        patched = mock.patch.object(_validate, "python_check", python_check)
        patched.start()
        self.addCleanup(patched.stop)

    def _environment(self, exit_code: int = 0, **changes: str) -> dict[str, str]:
        environment = {
            **_validate.without_git(os.environ),
            "CONFIG_TOOLS_TEST_URL": "http://127.0.0.1:1",
            "CONFIG_TOOLS_TEST_TOKEN": "a-test-value",
            "CONFIG_TOOLS_TEST_DEPLOY": f"{self.deploy} {exit_code}",
            # The check only needs a value here. The integration tests run the command,
            # and the stand-in of this class replaces them.
            "CONFIG_TOOLS_TEST_PACKAGE": "no-such-program-of-this-test",
        }
        # A pre-commit hook can set the optional variable for the whole validation. A
        # test that inherits it starts the real version check, which reaches a real
        # instance and fails the test when the versions differ. So a test gets the
        # variable only from its own arguments.
        environment.pop(_validate.VERSION_CHECK_VARIABLE, None)
        environment.update(changes)
        return environment

    def test_each_variable_with_no_value_fails_the_check_and_nothing_runs(self) -> None:
        for name in _validate.INTEGRATION_VARIABLES:
            with self.subTest(name=name):
                passed, output = _validate.integration_check(
                    self._environment(**{name: ""})
                )
                self.assertFalse(passed)
                self.assertIn(f"{name} is not set", output)
        self.assertEqual(self.ran, [])
        self.assertFalse(self.seen.exists())

    def test_no_variable_at_all_names_each_one(self) -> None:
        passed, output = _validate.integration_check({})
        self.assertFalse(passed)
        for name in _validate.INTEGRATION_VARIABLES:
            self.assertIn(name, output)
        self.assertIn("are not set", output)

    def test_deploy_command_gets_the_integration_as_a_tar_stream(self) -> None:
        passed, output = _validate.integration_check(self._environment())
        self.assertTrue(passed)
        names = self.seen.read_text(encoding="utf-8").splitlines()
        self.assertIn("custom_components/config_tools/manifest.json", names)
        self.assertEqual([name for name in names if "__pycache__" in name], [])
        self.assertIn("the build is in place", output)

    def test_tests_run_after_the_deploy_from_the_folder_of_the_integration_tests(
        self,
    ) -> None:
        passed, output = _validate.integration_check(self._environment())
        self.assertTrue(passed)
        self.assertEqual(
            self.ran, [("-m", "unittest", "discover", "-s", "integration_tests")]
        )
        self.assertIn("the integration tests ran", output)

    def test_failed_deploy_fails_the_check_and_no_test_runs(self) -> None:
        passed, output = _validate.integration_check(self._environment(exit_code=3))
        self.assertFalse(passed)
        self.assertIn("exit code 3", output)
        self.assertIn("no integration test ran", output)
        self.assertEqual(self.ran, [])

    def test_build_that_cannot_be_made_names_its_reason_and_deploys_nothing(
        self,
    ) -> None:
        # Finding D8: the tar build ran inside the catch for a missing program, so a
        # tracked file that is gone was reported as a missing deploy program.
        gone = "custom_components/config_tools/no_such_file.py"
        with mock.patch.object(_validate, "tracked_files", return_value=[gone]):
            passed, output = _validate.integration_check(self._environment())
        self.assertFalse(passed)
        self.assertIn("no_such_file.py", output)
        self.assertNotIn("is not on this machine", output)
        self.assertFalse(self.seen.exists())
        self.assertEqual(self.ran, [])

    def test_missing_deploy_program_is_a_failed_check_and_no_crash(self) -> None:
        passed, output = _validate.integration_check(
            self._environment(CONFIG_TOOLS_TEST_DEPLOY="no-such-program-of-this-test x")
        )
        self.assertFalse(passed)
        self.assertIn("is not on this machine", output)
        self.assertEqual(self.ran, [])

    def test_run_with_no_version_check_starts_none(self) -> None:
        passed, output = _validate.integration_check(self._environment())
        self.assertTrue(passed)
        self.assertFalse(self.version_seen.exists())
        self.assertNotIn("the version check ran", output)

    def test_version_check_of_the_outer_environment_does_not_reach_a_test(
        self,
    ) -> None:
        outer = {_validate.VERSION_CHECK_VARIABLE: f"{self.version_check} 1"}
        with mock.patch.dict(os.environ, outer):
            passed, _output = _validate.integration_check(self._environment())
        self.assertTrue(passed)
        self.assertFalse(self.version_seen.exists())

    def test_version_check_runs_before_the_deploy(self) -> None:
        passed, output = _validate.integration_check(
            self._environment(CONFIG_TOOLS_TEST_VERSION_CHECK=f"{self.version_check} 0")
        )
        self.assertTrue(passed)
        self.assertEqual(self.version_seen.read_text(encoding="utf-8"), "before")
        self.assertTrue(self.seen.exists())
        self.assertIn("the version check ran", output)
        self.assertIn("the build is in place", output)

    def test_failed_version_check_sends_no_build_and_runs_no_test(self) -> None:
        passed, output = _validate.integration_check(
            self._environment(CONFIG_TOOLS_TEST_VERSION_CHECK=f"{self.version_check} 1")
        )
        self.assertFalse(passed)
        self.assertIn("The version check ended with exit code 1", output)
        self.assertIn("no build went to the test instance", output)
        self.assertIn("the version check ran", output)
        self.assertFalse(self.seen.exists())
        self.assertEqual(self.ran, [])

    def test_missing_version_check_program_is_a_failed_check_and_no_crash(
        self,
    ) -> None:
        passed, output = _validate.integration_check(
            self._environment(
                CONFIG_TOOLS_TEST_VERSION_CHECK="no-such-program-of-this-test x"
            )
        )
        self.assertFalse(passed)
        self.assertIn("is not on this machine", output)
        self.assertFalse(self.seen.exists())
        self.assertEqual(self.ran, [])

    def test_failed_tests_fail_the_check(self) -> None:
        with mock.patch.object(
            _validate,
            "python_check",
            lambda arguments, environment: (False, "1 failed"),
        ):
            passed, output = _validate.integration_check(self._environment())
        self.assertFalse(passed)
        self.assertIn("1 failed", output)

    def test_output_holds_no_value_of_the_token_variable(self) -> None:
        _passed, output = _validate.integration_check(self._environment())
        self.assertNotIn("a-test-value", output)

    def test_folder_of_the_integration_tests_holds_test_files(self) -> None:
        folder = ROOT / "integration_tests"
        self.assertTrue((folder / "client.py").is_file())
        self.assertTrue(list(folder.glob("test_*.py")))


class TreeTest(unittest.TestCase):
    """The check that the working tree holds no more than the commit.

    Each test runs with the variables that git gives a hook, which name a decoy
    repository here. In a real hook they name this repository, and a scratch repository
    that took them changed the clone's settings.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.decoy = Path(self._tmp.name) / "decoy.git"
        self.decoy.mkdir()
        hook_variables = mock.patch.dict(
            os.environ,
            {"GIT_DIR": str(self.decoy), "GIT_INDEX_FILE": str(self.decoy / "index")},
        )
        hook_variables.start()
        self.addCleanup(hook_variables.stop)
        self.repo = Path(self._tmp.name) / "repo"
        self.repo.mkdir()
        _git(self.repo, "init", "-q")
        _git(self.repo, "config", "core.hooksPath", ".git/hooks")
        for name in ("a.txt", "b.txt"):
            (self.repo / name).write_text("one\n", encoding="utf-8")
        _git(self.repo, "add", "a.txt", "b.txt")
        _git(self.repo, "commit", "-q", "-m", "first")
        self._root = _validate.ROOT
        _validate.ROOT = self.repo

    def tearDown(self) -> None:
        _validate.ROOT = self._root
        self._tmp.cleanup()

    def _tree_check(self) -> tuple[bool, str]:
        return _validate.tree_check(_scratch_environment())

    def test_scratch_repository_takes_no_variable_of_a_hook(self) -> None:
        # The scratch repository has its own folder, and the decoy got no file.
        self.assertTrue((self.repo / ".git" / "HEAD").is_file())
        self.assertEqual(list(self.decoy.iterdir()), [])
        self.assertEqual(_git(self.repo, "log", "--format=%s").split(), ["first"])

    def test_checks_that_are_python_modules_get_no_variable_of_git(self) -> None:
        program = "import os, sys; sys.exit(any(n.upper().startswith('GIT_') for n in os.environ))"
        passed, _output = _validate.python_check(("-c", program), os.environ)
        self.assertTrue(passed)

    def test_clean_tree_passes(self) -> None:
        self.assertEqual(self._tree_check(), (True, ""))

    def test_untracked_file_fails(self) -> None:
        (self.repo / "new.txt").write_text("x\n", encoding="utf-8")
        passed, output = self._tree_check()
        self.assertFalse(passed)
        self.assertIn("?? new.txt", output)

    def test_untracked_file_fails_when_git_hides_untracked_files(self) -> None:
        # Finding D9: with status.showUntrackedFiles=no, git status gives no "??" line.
        _git(self.repo, "config", "status.showUntrackedFiles", "no")
        (self.repo / "new.txt").write_text("x\n", encoding="utf-8")
        passed, output = self._tree_check()
        self.assertFalse(passed)
        self.assertIn("?? new.txt", output)

    def test_change_that_git_status_does_not_show_fails(self) -> None:
        # git status shows no path with skip-worktree or assume-unchanged (L18).
        for flag in ("--skip-worktree", "--assume-unchanged"):
            with self.subTest(flag=flag):
                _git(self.repo, "update-index", flag, "a.txt")
                (self.repo / "a.txt").write_text("hidden\n", encoding="utf-8")
                passed, output = self._tree_check()
                self.assertFalse(passed)
                self.assertIn("a.txt", output)
                _git(self.repo, "update-index", f"--no-{flag[2:]}", "a.txt")
                (self.repo / "a.txt").write_text("one\n", encoding="utf-8")

    def test_staged_change_passes_and_a_change_left_out_fails(self) -> None:
        (self.repo / "a.txt").write_text("two\n", encoding="utf-8")
        _git(self.repo, "add", "a.txt")
        self.assertEqual(self._tree_check(), (True, ""))
        (self.repo / "b.txt").write_text("two\n", encoding="utf-8")
        passed, output = self._tree_check()
        self.assertFalse(passed)
        self.assertIn(" M b.txt", output)
        self.assertNotIn("a.txt", output)

    def test_hook_of_a_commit_that_names_its_paths_sees_the_index_of_that_commit(
        self,
    ) -> None:
        # The githooks documentation does not state this, and the check rests on it.
        seen = self.repo / "seen-by-the-hook.txt"
        hook = self.repo / ".git" / "hooks" / "pre-commit"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text(
            '#!/bin/sh\ngit status --porcelain > "$HOOK_OUT"\n',
            encoding="utf-8",
            newline="\n",
        )
        hook.chmod(0o755)
        for name in ("a.txt", "b.txt"):
            (self.repo / name).write_text("two\n", encoding="utf-8")
        # Nothing is staged. The commit names one changed file, and a second one stays.
        _git(
            self.repo,
            "commit",
            "-q",
            "-m",
            "second",
            "--",
            "a.txt",
            HOOK_OUT=seen.as_posix(),
        )
        lines = seen.read_text(encoding="utf-8").splitlines()
        self.assertIn("M  a.txt", lines)
        self.assertIn(" M b.txt", lines)


if __name__ == "__main__":
    unittest.main()
