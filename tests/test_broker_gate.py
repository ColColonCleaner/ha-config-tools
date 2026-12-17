"""Tests for the broker gate of the MQTT integration tests.

A test that needs a loaded MQTT entry skips when the test instance holds none, and fails
instead when CONFIG_TOOLS_TEST_REQUIRE_BROKER is 1. The gate lives in
integration_tests/broker_gate.py, which imports the standard library only, so the
validation workflow's unit test job, which installs PyYAML alone, can load it.
"""

from __future__ import annotations

import ast
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT / "integration_tests" / "broker_gate.py"


def _load():
    spec = importlib.util.spec_from_file_location("broker_gate_target", GATE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = _load()


class BrokerGateTest(unittest.TestCase):
    def test_a_loaded_entry_passes(self) -> None:
        with mock.patch.dict(os.environ, {gate.REQUIRE_BROKER_VARIABLE: "1"}):
            self.assertIsNone(gate.need_broker(unittest.TestCase(), True))

    def test_no_entry_skips_without_the_variable(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(gate.REQUIRE_BROKER_VARIABLE, None)
            with self.assertRaises(unittest.SkipTest):
                gate.need_broker(unittest.TestCase(), False)

    def test_no_entry_fails_with_the_variable(self) -> None:
        with (
            mock.patch.dict(os.environ, {gate.REQUIRE_BROKER_VARIABLE: "1"}),
            self.assertRaises(AssertionError) as caught,
        ):
            gate.need_broker(unittest.TestCase(), False)
        self.assertIn(gate.REQUIRE_BROKER_VARIABLE, str(caught.exception))

    def test_another_value_skips(self) -> None:
        with (
            mock.patch.dict(os.environ, {gate.REQUIRE_BROKER_VARIABLE: "yes"}),
            self.assertRaises(unittest.SkipTest),
        ):
            gate.need_broker(unittest.TestCase(), False)

    def test_the_gate_imports_the_standard_library_only(self) -> None:
        tree = ast.parse(GATE.read_text(encoding="utf-8"))
        names = {
            alias.name.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        } | {
            (node.module or "").split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
        }
        self.assertLessEqual(names, set(sys.stdlib_module_names))


class UnitTestImportsTest(unittest.TestCase):
    """The unit tests run with PyYAML as their only package, as the workflow runs them."""

    def test_no_unit_test_loads_a_module_that_imports_the_mcp_client(self) -> None:
        paths = sorted((ROOT / "tests").glob("*.py"))
        # The standard library, PyYAML, and each module in tests/, which a unit test
        # can import beside it.
        allowed = (
            set(sys.stdlib_module_names) | {"yaml"} | {path.stem for path in paths}
        )
        for path in paths:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    roots = {alias.name.split(".")[0] for alias in node.names}
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    roots = {(node.module or "").split(".")[0]}
                else:
                    continue
                with self.subTest(file=path.name):
                    self.assertEqual(roots - allowed, set())
            if path != Path(__file__).resolve():
                self.assertNotIn(
                    "test_mqtt_bluetooth_and_apps", path.read_text(encoding="utf-8")
                )


if __name__ == "__main__":
    unittest.main()
