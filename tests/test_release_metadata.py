"""Checks for the release workflow and for the files that a release depends on."""

from __future__ import annotations

from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ValidateWorkflowTest(unittest.TestCase):
    """The Validate workflow on GitHub."""

    def test_validation_workflow_has_no_ignored_checks(self) -> None:
        """Validate runs hassfest and HACS with no ignore list."""
        workflow = (ROOT / ".github" / "workflows" / "validate.yaml").read_text()
        # Each action is named by a commit, which cannot move (L20).
        self.assertRegex(workflow, r"home-assistant/actions/hassfest@[0-9a-f]{40}\n")
        self.assertRegex(workflow, r"hacs/action@[0-9a-f]{40}\n")
        self.assertNotRegex(workflow, r"uses: [^\n]*@(v\d+|main|master)\n")
        self.assertIn("permissions:\n  contents: read", workflow)
        self.assertIn("category: integration", workflow)
        self.assertNotIn("ignore:", workflow)
        self.assertNotIn("ignore ", workflow)

    def test_validation_workflow_runs_the_unit_tests(self) -> None:
        """A push that breaks a unit test fails the workflow."""
        workflow = (ROOT / ".github" / "workflows" / "validate.yaml").read_text()
        self.assertIn("-m unittest discover -s tests", workflow)


class ReleaseWorkflowTest(unittest.TestCase):
    """The commit that a GitHub release points at, and the workflow that makes it."""

    def test_contributing_gives_the_release_steps(self) -> None:
        """A release follows the local validation and the check of its tag."""
        contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        steps = contributing.split("\n## Releasing\n")[1]
        validate = steps.index("python scripts/validate.py")
        check = steps.index("python scripts/release_notes.py")
        push = steps.index("git push origin v")
        self.assertLess(validate, check)
        self.assertLess(check, push)

    def _release_workflow(self) -> str:
        """Return the Release workflow without its comment lines.

        A comment that names a step must not count as that step.
        """
        text = (ROOT / ".github" / "workflows" / "release.yaml").read_text(
            encoding="utf-8"
        )
        return "\n".join(
            line for line in text.splitlines() if not line.lstrip().startswith("#")
        )

    def test_release_workflow_runs_the_script_for_a_pushed_tag(self) -> None:
        """The workflow makes a release only through the script that checks the tag."""
        workflow = self._release_workflow()
        self.assertRegex(workflow, r'push:\s*\n\s*tags:\s*\n\s*- "v\*"')
        self.assertRegex(workflow, r"permissions:\s*\n\s*contents: write\n")
        self.assertIn('python3 scripts/release_notes.py "$TAG" --publish', workflow)
        self.assertEqual(workflow.count("--publish"), 1)

    def test_release_workflow_takes_a_tag_for_a_manual_run(self) -> None:
        """A manual run names its tag, because its own ref is a branch."""
        workflow = self._release_workflow()
        self.assertRegex(
            workflow, r"workflow_dispatch:\s*\n\s*inputs:\s*\n\s*tag:\s*\n"
        )
        self.assertIn("required: true", workflow)
        self.assertIn("TAG: ${{ inputs.tag || github.ref_name }}", workflow)

    def test_release_workflow_stops_for_a_name_with_no_tag(self) -> None:
        """The request would make a tag for such a name, so the job stops before it."""
        workflow = self._release_workflow()
        checkout = workflow.index("ref: refs/tags/${{ env.TAG }}")
        guard = workflow.index(
            'test "$(git rev-parse HEAD)" = '
            '"$(git rev-parse --verify --quiet "refs/tags/$TAG^{commit}")"'
        )
        publish = workflow.index("--publish")
        self.assertLess(checkout, guard)
        self.assertLess(guard, publish)

    def test_release_workflow_limits_the_token(self) -> None:
        """One step reads the token, and no command holds an expression."""
        workflow = self._release_workflow()
        self.assertEqual(workflow.count("secrets."), 1)
        self.assertNotIn("github.token", workflow)
        publish = workflow.index("--publish")
        self.assertGreater(workflow.index("secrets.GITHUB_TOKEN"), publish)
        self.assertIn("persist-credentials: false", workflow)
        # The workflow reads only, and the release job alone gets write access.
        self.assertRegex(workflow, r"(?m)^permissions:\s*\n\s*contents: read\n")
        self.assertRegex(workflow, r"release:\s*\n(.*\n)*?\s*contents: write\n")
        # The action of a job with a write token is named by a commit, never by a tag.
        # The called workflow of this repository comes from the caller's commit.
        actions = [
            line
            for line in workflow.splitlines()
            if "uses:" in line and "uses: ./" not in line
        ]
        self.assertEqual(len(actions), 1)
        self.assertRegex(actions[0], r"uses: actions/checkout@[0-9a-f]{40}$")
        commands = [line for line in workflow.splitlines() if "run:" in line]
        self.assertEqual(len(commands), 3)
        for command in commands:
            self.assertNotIn("${{", command)

    def test_release_waits_for_the_validate_checks_on_the_tag(self) -> None:
        """Finding D2: the release published a tagged commit that nothing validated."""
        workflow = self._release_workflow()
        self.assertRegex(
            workflow,
            r"validate:\s*\n\s*uses: \./\.github/workflows/validate\.yaml\s*\n"
            r"\s*with:\s*\n\s*ref: refs/tags/\$\{\{ inputs\.tag \|\| github\.ref_name \}\}",
        )
        self.assertRegex(workflow, r"release:\s*\n\s*needs: validate\n")

    def test_release_needs_a_tag_on_main(self) -> None:
        """Finding D2: a tag on a commit that is not on main got a release."""
        workflow = self._release_workflow()
        guard = workflow.index('test "$(git rev-parse HEAD)"')
        on_main = workflow.index("git merge-base --is-ancestor HEAD origin/main")
        publish = workflow.index("--publish")
        self.assertLess(guard, on_main)
        self.assertLess(on_main, publish)
        self.assertIn("fetch-depth: 0", workflow)

    def test_validate_workflow_takes_a_ref_when_another_workflow_calls_it(self) -> None:
        """The called workflow checks out the tag, because the caller's ref is a branch
        in a manual run."""
        workflow = (ROOT / ".github" / "workflows" / "validate.yaml").read_text(
            encoding="utf-8"
        )
        self.assertRegex(
            workflow,
            r"workflow_call:\s*\n\s*inputs:\s*\n\s*ref:\s*\n(\s*\w+: .+\n)*?"
            r"\s*type: string\n",
        )
        checkouts = workflow.count("uses: actions/checkout@")
        self.assertEqual(workflow.count("ref: ${{ inputs.ref }}"), checkouts)

    def test_single_integration_package(self) -> None:
        """The Marketplace manages one directory under custom_components."""
        packages = [
            path
            for path in (ROOT / "custom_components").iterdir()
            if path.is_dir() and not path.name.startswith("__")
        ]
        self.assertEqual([path.name for path in packages], ["config_tools"])


if __name__ == "__main__":
    unittest.main()
