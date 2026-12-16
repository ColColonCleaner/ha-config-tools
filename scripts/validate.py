"""Run the full validation of this repository with one command.

    python scripts/validate.py

Run it from any folder, before each commit, with a Python that holds the checks'
packages. CONTRIBUTING.md names them with their versions. The script runs the unit tests, the
static checks and the format check of ruff, both type checks of mypy, hassfest, and the
integration tests on a test instance of Home Assistant. It prints the result of each
check. It exits with 1 when a check fails or cannot run, and no option leaves a check out.

Three checks read values from the environment, in eight variables:

MYPYPATH
    The path to a Home Assistant core clone, at the tag for the Home Assistant version
    that runs the integration. mypy-homeassistant.ini says how to make the clone.
CONFIG_TOOLS_HASSFEST_SSH
    Optional. The arguments of ssh for a host that runs Docker: its options, then the
    destination, such as "-o ConnectTimeout=20 builder@buildhost". hassfest then runs in
    a container on that host. With no value, the script calls docker on this machine.
CONFIG_TOOLS_TEST_URL
    The base URL of a test instance of Home Assistant, such as "http://127.0.0.1:8123".
    The integration tests make and delete items there, so it must not be an instance
    that a home depends on.
CONFIG_TOOLS_TEST_TOKEN
    A long-lived access token of an administrator of that instance.
CONFIG_TOOLS_TEST_DEPLOY
    A command that puts a build on the test instance and restarts it. The script gives it
    the folder custom_components as a tar stream on its standard input, and takes an exit
    code of 0 as a build that is in place. Write its paths with forward slashes.
CONFIG_TOOLS_TEST_PACKAGE
    A command that changes a YAML package on the test instance, with no restart of Home
    Assistant. The conversion test adds `<name> <file>` to it, to put a YAML file as
    the package `<name>`, or `--remove <name>`, to remove that package. An exit code of 0
    says that the test instance's configuration holds the change and passed Home
    Assistant's configuration check. Write its paths with forward slashes.
CONFIG_TOOLS_TEST_VERSION_CHECK
    Optional. A command that exits with 0 when the test instance runs the Home Assistant
    version that the tests must prove, such as the version that the instance which will
    run the integration runs. The script runs it before the deploy. When it fails, no build
    goes to the test instance, and no integration test runs.
CONFIG_TOOLS_TEST_REQUIRE_BROKER
    Optional. With the value 1, each integration test that needs a loaded MQTT entry on the
    test instance fails when the instance holds none. With no value, such a test skips.

The integration tests are the files in the folder integration_tests. They first wait
until the instance runs, and they call each tool over MCP, as an MCP client does.

hassfest is the validation of Home Assistant for an integration's manifest, translations,
services and other files. It has no release as a package, so the script runs the container
image that the GitHub action home-assistant/actions/hassfest runs. The image is named by
its digest, and the container gets no network and no volume: the files of
custom_components reach it as a tar stream on its standard input. Pull the image once
on the Docker host before the first run:

    docker pull <the value of HASSFEST_IMAGE below>

With --tree-is-the-commit, the script first refuses a working tree that holds more than
the commit: a tracked file with a change that the commit leaves out, or an untracked file.
The checks read the working tree, so only then do they check the commit. A pre-commit hook
passes this option.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import io
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[1]

# The arguments after the Python executable, for each check that is a Python module. The
# Validate workflow runs the same commands, and tests/test_validate.py compares the two.
PYTHON_CHECKS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("unit tests", ("-m", "unittest", "discover", "-s", "tests")),
    ("ruff check", ("-m", "ruff", "check", ".")),
    ("ruff format", ("-m", "ruff", "format", "--check", ".")),
    ("mypy", ("-m", "mypy")),
    (
        "mypy with the types of Home Assistant",
        ("-m", "mypy", "--config-file", "mypy-homeassistant.ini"),
    ),
)
# The check that needs MYPYPATH.
FULL_TYPE_CHECK = "mypy with the types of Home Assistant"

# The hassfest action's image, by its digest. A tag can move to another image, and a
# digest cannot. To take a newer image, pull the tag "latest" on the Docker host, and put
# the digest that docker prints here.
HASSFEST_IMAGE = (
    "ghcr.io/home-assistant/hassfest"
    "@sha256:d5269221a05a4b744f2bf88d22af9449f8c490bbc54c9097a9c53cd9cfc76bfe"
)
# The command inside the container. It unpacks the tar stream from the standard input
# into the folder that the image's entry point reads, and then starts that entry point,
# which finds each manifest.json under custom_components and runs hassfest on its folder.
# The tar option -o keeps the files' owner out, because the container holds no capability
# to change an owner.
HASSFEST_IN_CONTAINER = (
    "tar -x -o -f - -C /github/workspace"
    " && exec /usr/src/homeassistant/script/hassfest/docker/entrypoint.sh"
)
# --pull never: a run never fetches an image. A host with no image copy fails.
# --network none, and no volume: the container reaches no host and no host file.
# --cap-drop ALL and no-new-privileges: the processes in the container hold no capability.
# The three limits keep a run small beside the host's other work.
HASSFEST_DOCKER: tuple[str, ...] = (
    "docker",
    "run",
    "--rm",
    "-i",
    "--pull",
    "never",
    "--network",
    "none",
    "--cap-drop",
    "ALL",
    "--security-opt",
    "no-new-privileges",
    "--memory",
    "2g",
    "--pids-limit",
    "512",
    "--cpus",
    "2",
    "--entrypoint",
    "sh",
    HASSFEST_IMAGE,
    "-c",
    HASSFEST_IN_CONTAINER,
)
# The last line of a hassfest run that found no error.
HASSFEST_PASS = "Invalid integrations: 0"
# hassfest marks each finding with one of these. It exits with 0 for a warning, and this
# script fails for both.
HASSFEST_FINDINGS = ("[ERROR]", "[WARNING]")

# The integration tests, as arguments after the Python executable.
INTEGRATION_TESTS: tuple[str, ...] = (
    "-m",
    "unittest",
    "discover",
    "-s",
    "integration_tests",
)
# The environment variables that the integration tests need. Each one is necessary.
INTEGRATION_VARIABLES: tuple[str, ...] = (
    "CONFIG_TOOLS_TEST_URL",
    "CONFIG_TOOLS_TEST_TOKEN",
    "CONFIG_TOOLS_TEST_DEPLOY",
    "CONFIG_TOOLS_TEST_PACKAGE",
)
DEPLOY_VARIABLE = "CONFIG_TOOLS_TEST_DEPLOY"
# The optional command that checks the test instance's version before the deploy.
VERSION_CHECK_VARIABLE = "CONFIG_TOOLS_TEST_VERSION_CHECK"

type Result = tuple[bool, str]
type Check = tuple[str, Callable[[], Result]]


def without_git(environment: Mapping[str, str]) -> dict[str, str]:
    """Return the environment with no variable of git.

    In a hook, git sets variables such as GIT_DIR and GIT_INDEX_FILE, which name this
    repository. A check that starts git in another folder would then act on this
    repository: a unit test that made a scratch repository changed the clone's settings
    that way. So only the working tree check gets these variables.
    """
    return {
        name: value
        for name, value in environment.items()
        if not name.upper().startswith("GIT_")
    }


def robust_output() -> None:
    """Let the output streams of this script take each character.

    The output of a check can hold a character that the encoding of a stream lacks, such
    as on a Windows console. Such a character then shows as its escape. Without this
    setting, the script stops there, and the output of a failed check is lost.
    """
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")


def python_check(arguments: Sequence[str], environment: Mapping[str, str]) -> Result:
    """Run one Python module in the repository's root, with this run's Python.

    The module writes its output as UTF-8, which this function reads. With no such
    setting, a Python on Windows writes to a pipe in the system's encoding.
    """
    done = subprocess.run(
        [sys.executable, *arguments],
        cwd=ROOT,
        env={**without_git(environment), "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return done.returncode == 0, done.stdout + done.stderr


def tested_version() -> str:
    """Return TESTED_VERSION from the converter's mapping module, read as text."""
    mapping = ROOT / "custom_components" / "config_tools" / "converter" / "mapping.py"
    found = re.search(
        r'^TESTED_VERSION = "([^"]+)"$',
        mapping.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    if found is None:
        raise ValueError(f"{mapping} holds no TESTED_VERSION")
    return found.group(1)


def core_source_version(folder: Path) -> str | None:
    """Return the version that a core clone's homeassistant/const.py names, or None."""
    try:
        text = (folder / "homeassistant" / "const.py").read_text(encoding="utf-8")
    except OSError:
        return None
    parts = [
        re.search(rf"^{name}: Final = (.+)$", text, re.MULTILINE)
        for name in ("MAJOR_VERSION", "MINOR_VERSION", "PATCH_VERSION")
    ]
    if None in parts:
        return None
    return ".".join(part.group(1).strip().strip('"') for part in parts if part)


def full_type_check(environment: Mapping[str, str]) -> Result:
    """Run the type check that reads the source of Home Assistant core.

    The clone must hold the version that the tests ran against, or the check would
    pass against a stale clone (finding D10).
    """
    if not environment.get("MYPYPATH"):
        return False, (
            "MYPYPATH is not set. It names a clone of Home Assistant core, and "
            "mypy-homeassistant.ini says how to make the clone."
        )
    found = core_source_version(Path(environment["MYPYPATH"]))
    wanted = tested_version()
    if found != wanted:
        return False, (
            f"MYPYPATH names a core source of version {found}, and the tests ran "
            f"against {wanted}. Clone the core source at the tag {wanted}, as "
            "mypy-homeassistant.ini says."
        )
    arguments = dict(PYTHON_CHECKS)[FULL_TYPE_CHECK]
    return python_check(arguments, environment)


def tracked_files() -> list[str]:
    """Return the paths under custom_components that the index of git holds."""
    done = subprocess.run(
        ["git", "ls-files", "-z", "--", "custom_components"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    )
    return [path for path in done.stdout.decode("utf-8").split("\0") if path]


def integration_tar() -> bytes:
    """Return the tracked files of custom_components as a tar stream.

    The build leaves out an untracked file, such as an editor's swap file.
    """
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for path in tracked_files():
            archive.add(ROOT / path, arcname=path, recursive=False)
    return stream.getvalue()


def build() -> tuple[bytes | None, str]:
    """Return the integration's tar stream, or None and the reason why none exists.

    The stream is made before a command starts, so its fault is never reported as a
    missing program (finding D8). A tracked file that is gone raises OSError, and a git
    that fails raises CalledProcessError.
    """
    try:
        return integration_tar(), ""
    except subprocess.CalledProcessError as error:
        text = (error.stderr or b"").decode("utf-8", errors="replace").strip()
        return None, (
            f"git ls-files ended with exit code {error.returncode}, so no build "
            f"exists: {text}"
        )
    except OSError as error:
        return (
            None,
            f"The build cannot read a tracked file, so no build exists: {error}",
        )


def hassfest_command(ssh_arguments: str | None) -> list[str]:
    """Return the command that runs hassfest: docker here, or docker on a host over ssh.

    BatchMode makes ssh fail where it would ask for a password or for a host key.
    """
    if not ssh_arguments:
        return list(HASSFEST_DOCKER)
    return [
        "ssh",
        "-o",
        "BatchMode=yes",
        *shlex.split(ssh_arguments),
        shlex.join(HASSFEST_DOCKER),
    ]


def hassfest_verdict(returncode: int, output: str) -> bool:
    """True when hassfest ran to its end with no error and no warning.

    The exit code alone is not enough: it is 0 for a warning, and a run that printed no
    result at all, such as one with no integration, must not count as a pass.
    """
    return (
        returncode == 0
        and HASSFEST_PASS in output
        and not any(mark in output for mark in HASSFEST_FINDINGS)
    )


def hassfest_check(environment: Mapping[str, str]) -> Result:
    """Run hassfest on the integration in a container, and return its verdict."""
    command = hassfest_command(environment.get("CONFIG_TOOLS_HASSFEST_SSH"))
    stream, fault = build()
    if stream is None:
        return False, fault
    try:
        done = subprocess.run(
            command,
            input=stream,
            env=without_git(environment),
            capture_output=True,
            check=False,
        )
    except FileNotFoundError:
        return False, f"The program {command[0]} is not on this machine."
    output = (done.stdout + done.stderr).decode("utf-8", errors="replace")
    return hassfest_verdict(done.returncode, output), output


def integration_check(environment: Mapping[str, str]) -> Result:
    """Put the build on the test instance, and run the integration tests against it.

    A variable with no value fails the check: a run with no test instance must not look
    like a run that passed. The version check is optional, and it runs first, so a test
    instance at another version gets no build. The deploy command gets the same tar
    stream as hassfest.
    """
    missing = [name for name in INTEGRATION_VARIABLES if not environment.get(name)]
    if missing:
        return False, (
            f"{' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} not set. "
            "The comment at the top of scripts/validate.py says what each one holds."
        )
    output = ""
    if environment.get(VERSION_CHECK_VARIABLE):
        command = shlex.split(environment[VERSION_CHECK_VARIABLE])
        try:
            checked = subprocess.run(
                command,
                env=without_git(environment),
                capture_output=True,
                check=False,
            )
        except FileNotFoundError:
            return False, f"The program {command[0]} is not on this machine."
        output = (checked.stdout + checked.stderr).decode("utf-8", errors="replace")
        if checked.returncode != 0:
            return False, (
                f"The version check ended with exit code {checked.returncode}, so no "
                f"build went to the test instance, and no integration test ran.\n{output}"
            )
    command = shlex.split(environment[DEPLOY_VARIABLE])
    stream, fault = build()
    if stream is None:
        return False, f"{fault}\nNo build went to the test instance.\n{output}"
    try:
        deployed = subprocess.run(
            command,
            input=stream,
            env=without_git(environment),
            capture_output=True,
            check=False,
        )
    except FileNotFoundError:
        return False, f"The program {command[0]} is not on this machine."
    output += (deployed.stdout + deployed.stderr).decode("utf-8", errors="replace")
    if deployed.returncode != 0:
        return False, (
            f"The deploy command ended with exit code {deployed.returncode}, so no "
            f"integration test ran.\n{output}"
        )
    passed, tests_output = python_check(INTEGRATION_TESTS, environment)
    return passed, output + tests_output


def tree_check(environment: Mapping[str, str]) -> Result:
    """Fail when the working tree holds more than the commit that git prepares.

    `git status --porcelain` gives two letters for each path: the state in the index, and
    the state in the working tree against the index. A letter in the second place is a
    change that the commit leaves out, and "??" is an untracked file. In a pre-commit
    hook, git gives the commit's index also for a commit that names its paths. Git's
    hooks document does not say so, and a test in tests/test_validate.py holds it.
    This check keeps git's variables, because they name that index. The option
    --untracked-files=all shows each untracked file, also when the setting
    status.showUntrackedFiles hides them (finding D9).
    """
    done = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=ROOT,
        env=dict(environment),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if done.returncode != 0:
        return False, done.stdout + done.stderr
    left_out = [line for line in done.stdout.splitlines() if line[1:2] != " "]
    # git status shows no change of a path that is marked skip-worktree or assume
    # unchanged. `git ls-files -v` tags such a path with S or a lowercase letter.
    marked = subprocess.run(
        ["git", "ls-files", "-v"],
        cwd=ROOT,
        env=dict(environment),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    left_out += [
        f"{line} (marked, so git status hides its change)"
        for line in marked.stdout.splitlines()
        if line[:1] == "S" or line[:1].islower()
    ]
    if not left_out:
        return True, ""
    return False, (
        "The checks read the working tree, and these paths are not as in the commit. "
        "Commit them, or move them away, and run again:\n" + "\n".join(left_out)
    )


def checks(environment: Mapping[str, str], tree_is_the_commit: bool) -> list[Check]:
    """Return each check with its name, in run order."""
    found: list[Check] = []
    if tree_is_the_commit:
        found.append(
            ("the working tree is the commit", lambda: tree_check(environment))
        )
    for name, arguments in PYTHON_CHECKS:
        if name == FULL_TYPE_CHECK:
            found.append((name, lambda: full_type_check(environment)))
        else:
            found.append(
                (name, lambda arguments=arguments: python_check(arguments, environment))
            )
    found.append(("hassfest", lambda: hassfest_check(environment)))
    found.append(("integration tests", lambda: integration_check(environment)))
    return found


def run(to_run: Sequence[Check], show: Callable[[str], None] = print) -> int:
    """Run each check, also after a failed one, and return the exit code."""
    failed: list[str] = []
    for name, check in to_run:
        passed, output = check()
        show(f"{'PASS' if passed else 'FAIL'}  {name}")
        if not passed:
            failed.append(name)
            for line in output.rstrip().splitlines():
                show(f"      {line}")
    if failed:
        show(f"{len(failed)} of {len(to_run)} checks failed: {', '.join(failed)}")
        return 1
    show(f"All {len(to_run)} checks passed.")
    return 0


def main(arguments: Sequence[str]) -> int:
    """Run the checks. The one option is --tree-is-the-commit."""
    robust_output()
    unknown = [item for item in arguments if item != "--tree-is-the-commit"]
    if unknown:
        print(f"Unknown argument: {' '.join(unknown)}", file=sys.stderr)
        return 2
    return run(checks(os.environ, "--tree-is-the-commit" in arguments))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
