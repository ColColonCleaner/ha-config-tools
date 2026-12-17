"""The broker gate of the MQTT integration tests, with no import of the MCP client.

A test that needs a loaded MQTT entry on the test instance skips when the instance holds
none, and fails instead when CONFIG_TOOLS_TEST_REQUIRE_BROKER is 1, so that a lost MQTT
entry cannot pass a validation unseen. The unit tests load this module alone, because the
validation workflow's unit test job installs no package that the MCP client needs.
"""

from __future__ import annotations

import os
import unittest

NO_BROKER = "The test instance holds no loaded MQTT entry, so no broker runs for it."
REQUIRE_BROKER_VARIABLE = "CONFIG_TOOLS_TEST_REQUIRE_BROKER"


def need_broker(case: unittest.TestCase, loaded: bool) -> None:
    """Return when an MQTT entry is loaded. Else skip the case, or fail it when required."""
    if loaded:
        return
    if os.environ.get(REQUIRE_BROKER_VARIABLE) == "1":
        case.fail(f"{NO_BROKER} {REQUIRE_BROKER_VARIABLE} is 1.")
    case.skipTest(NO_BROKER)
