"""The mask of credential values in returned data, and the way back in a change."""

from __future__ import annotations

import unittest

from support import load

masks = load("masks")

MASK = masks.MASK
# Invented values only.
NOW = {
    "login": "example_user",
    "password": "example-pass-1",
    "port": 1883,
    "debug": False,
    "api_key": "abc123def",
    "arm_code": 4321,
    "radio": {"network": "example_net", "psk": "example-psk-2"},
    "users": [
        {"username": "ann", "password": "example-pass-3"},
        {"username": "bob", "password": "example-pass-4"},
    ],
    "tokens": ["t-one", "t-two"],
    "reference": "!secret example_password",
    "password_ref": "!secret example_password",
    "note": "Bearer abcdef123456",
}


def text_mask(text: str) -> str:
    """Stand-in for core's log mask: it hides a bearer token."""
    return text.replace("abcdef123456", MASK)


class MaskTest(unittest.TestCase):
    def test_each_credential_value_is_masked_and_each_other_value_stays(self) -> None:
        shown = masks.masked(NOW, text_mask)
        self.assertEqual(shown["login"], "example_user")
        self.assertEqual(shown["password"], MASK)
        self.assertEqual(shown["port"], 1883)
        self.assertIs(shown["debug"], False)
        self.assertEqual(shown["api_key"], MASK)
        self.assertEqual(shown["arm_code"], MASK)
        self.assertEqual(shown["radio"], {"network": "example_net", "psk": MASK})
        self.assertEqual(
            shown["users"],
            [
                {"username": "ann", "password": MASK},
                {"username": "bob", "password": MASK},
            ],
        )
        self.assertEqual(shown["tokens"], [MASK, MASK])
        # A reference to secrets.yaml holds no secret.
        self.assertEqual(shown["password_ref"], "!secret example_password")
        self.assertEqual(shown["note"], f"Bearer {MASK}")
        # The given value stays as it was.
        self.assertEqual(NOW["password"], "example-pass-1")

    def test_key_names(self) -> None:
        for key in (
            "password",
            "mqtt_passwd",
            "access_token",
            "client_secret",
            "api-key",
            "apikey",
            "private_key",
            "passphrase",
            "credentials",
            "code",
            "alarm_code",
            "psk",
            "encryption_key",
            "pin",
        ):
            with self.subTest(key=key):
                self.assertTrue(masks.secret_key(key))
        for key in ("login", "port", "keyboard", "monkey_mode", "spinner", "codec"):
            with self.subTest(key=key):
                self.assertFalse(masks.secret_key(key))

    def test_hidden_values(self) -> None:
        hidden = masks.hidden_values(NOW)
        self.assertIn("example-pass-1", hidden)
        self.assertIn("4321", hidden)
        self.assertNotIn("example_user", hidden)
        self.assertNotIn("!secret example_password", hidden)

    def test_scrub_removes_each_hidden_value_and_the_got_part(self) -> None:
        text = (
            "expected int for dictionary value @ data['port']. Got 'example-pass-1'\n"
            "the value example-pass-1 is wrong"
        )
        scrubbed = masks.scrub(text, masks.hidden_values(NOW))
        self.assertNotIn("example-pass-1", scrubbed)
        self.assertIn("data['port']", scrubbed)


class RestoreTest(unittest.TestCase):
    def restore(self, new: object) -> object:
        return masks.restore(new, NOW, text_mask)

    def test_the_shown_form_restores_the_whole_value(self) -> None:
        self.assertEqual(self.restore(masks.masked(NOW, text_mask)), NOW)

    def test_a_mask_at_a_key_keeps_the_value_now(self) -> None:
        self.assertEqual(
            self.restore({"password": MASK, "port": 1884}),
            {"password": "example-pass-1", "port": 1884},
        )
        self.assertEqual(
            self.restore({"radio": {"network": "other_net", "psk": MASK}}),
            {"radio": {"network": "other_net", "psk": "example-psk-2"}},
        )

    def test_a_new_value_replaces_the_value_now(self) -> None:
        self.assertEqual(
            self.restore({"password": "new-pass"}), {"password": "new-pass"}
        )

    def test_a_list_item_that_equals_its_shown_form_keeps_its_values(self) -> None:
        shown_bob = {"username": "bob", "password": MASK}
        new = {"users": [shown_bob, {"username": "cay", "password": "pass-5"}]}
        self.assertEqual(
            self.restore(new),
            {
                "users": [
                    {"username": "bob", "password": "example-pass-4"},
                    {"username": "cay", "password": "pass-5"},
                ]
            },
        )
        self.assertEqual(
            self.restore({"tokens": [MASK, MASK]}), {"tokens": ["t-one", "t-two"]}
        )

    def test_a_changed_list_item_with_a_mask_is_refused(self) -> None:
        with self.assertRaises(masks.MaskError) as caught:
            self.restore({"users": [{"username": "ann2", "password": MASK}]})
        self.assertIn("/users/0", str(caught.exception))

    def test_an_unclear_list_item_is_refused(self) -> None:
        with self.assertRaises(masks.MaskError):
            self.restore({"tokens": [MASK]})

    def test_a_mask_where_no_masked_value_is_held_is_refused(self) -> None:
        for new in ({"login": MASK}, {"new_key": MASK}, {"note": "Bearer *** x"}):
            with self.subTest(new=new), self.assertRaises(masks.MaskError):
                self.restore(new)

    def test_a_partly_masked_text_restores_when_unchanged(self) -> None:
        self.assertEqual(
            self.restore({"note": f"Bearer {MASK}"}), {"note": "Bearer abcdef123456"}
        )

    def test_contains_mask(self) -> None:
        self.assertTrue(masks.contains_mask({"a": [1, {"b": f"x{MASK}"}]}))
        self.assertFalse(masks.contains_mask({"a": [1, {"b": "x"}]}))


if __name__ == "__main__":
    unittest.main()
