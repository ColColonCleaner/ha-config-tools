"""Tests for the broker gate of the MQTT integration tests.

A test that needs a loaded MQTT entry skips when the test instance holds none, and fails
instead when CONFIG_TOOLS_TEST_REQUIRE_BROKER is 1.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
INTEGRATION = ROOT / "integration_tests"


def _load():
    sys.path.insert(0, str(INTEGRATION))
    try:
        spec = importlib.util.spec_from_file_location(
            "broker_gate_target", INTEGRATION / "test_mqtt_bluetooth_and_apps.py"
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(INTEGRATION))


_target = _load()


class _Probe:
    """A plain test case with no instance, for need_broker alone.

    A subclass of the integration test class would bring its tests into this suite.
    """

    def __init__(self, loaded: bool) -> None:
        self.case = unittest.TestCase()
        self.case.mqtt_loaded = loaded  # type: ignore[attr-defined]

    def need_broker(self) -> None:
        _target.ListeningAndAppTest.need_broker(self.case)


class BrokerGateTest(unittest.TestCase):
    def _probe(self, loaded: bool) -> _Probe:
        return _Probe(loaded)

    def test_a_loaded_entry_passes(self) -> None:
        with mock.patch.dict(os.environ, {_target.REQUIRE_BROKER_VARIABLE: "1"}):
            self.assertIsNone(self._probe(True).need_broker())

    def test_no_entry_skips_without_the_variable(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(_target.REQUIRE_BROKER_VARIABLE, None)
            with self.assertRaises(unittest.SkipTest):
                self._probe(False).need_broker()

    def test_no_entry_fails_with_the_variable(self) -> None:
        with (
            mock.patch.dict(os.environ, {_target.REQUIRE_BROKER_VARIABLE: "1"}),
            self.assertRaises(AssertionError) as caught,
        ):
            self._probe(False).need_broker()
        self.assertIn(_target.REQUIRE_BROKER_VARIABLE, str(caught.exception))

    def test_another_value_skips(self) -> None:
        with (
            mock.patch.dict(os.environ, {_target.REQUIRE_BROKER_VARIABLE: "yes"}),
            self.assertRaises(unittest.SkipTest),
        ):
            self._probe(False).need_broker()


if __name__ == "__main__":
    unittest.main()
