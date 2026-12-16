"""How a caller names a config entry, what a tool shows of one, and its new title."""

from __future__ import annotations

from typing import Any, ClassVar
import unittest

from support import load

entry_ids = load("entry_ids")

ENTRIES = [
    {"entry_id": "01JABCDEFGHJKMNPQRSTVWX001", "domain": "template"},
    {"entry_id": "01JABCDEFGHJKMNPQRSTVWX002", "domain": "template"},
    {"entry_id": "01JABCDEFGHJKMNPQRSTVAA002", "domain": "template"},
    {"entry_id": "01JABCDEFGHJKMNPQRSTVWX001X", "domain": "filter"},
    {"entry_id": "template:X001", "domain": "odd"},
]


class FindEntryTest(unittest.TestCase):
    """The entry that a text names."""

    def error(self, given: str) -> str:
        with self.assertRaises(entry_ids.EntryNotFound) as caught:
            entry_ids.find_entry(ENTRIES, given)
        return str(caught.exception)

    def test_full_id_names_its_entry(self) -> None:
        for entry in ENTRIES:
            self.assertIs(entry_ids.find_entry(ENTRIES, entry["entry_id"]), entry)

    def test_full_id_comes_before_the_short_form(self) -> None:
        # One entry has an ID in the shape of a short form of another entry.
        self.assertEqual(
            entry_ids.find_entry(ENTRIES, "template:X001")["domain"], "odd"
        )

    def test_short_form_names_the_one_entry_of_the_domain_with_that_end(self) -> None:
        found = entry_ids.find_entry(ENTRIES, "template:WX001")
        self.assertEqual(found["entry_id"], "01JABCDEFGHJKMNPQRSTVWX001")
        found = entry_ids.find_entry(ENTRIES, "filter:001X")
        self.assertEqual(found["domain"], "filter")

    def test_short_form_takes_the_domain_in_any_letter_case(self) -> None:
        # Core's resolver looks the domain up in lower case (L10).
        self.assertEqual(
            entry_ids.find_entry(ENTRIES, "Template:WX001"),
            entry_ids.find_entry(ENTRIES, "template:WX001"),
        )

    def test_short_form_of_another_domain_finds_nothing(self) -> None:
        self.assertIn("No config entry of filter", self.error("filter:X002"))

    def test_short_form_tells_two_entries_with_a_similar_end_apart(self) -> None:
        found = entry_ids.find_entry(ENTRIES, "template:X002")
        self.assertEqual(found["entry_id"], "01JABCDEFGHJKMNPQRSTVWX002")
        found = entry_ids.find_entry(ENTRIES, "template:A002")
        self.assertEqual(found["entry_id"], "01JABCDEFGHJKMNPQRSTVAA002")
        self.assertIn("No config entry of template", self.error("template:0002"))

    def test_two_matches_are_refused(self) -> None:
        entries = [
            {"entry_id": "AAAA1234", "domain": "template"},
            {"entry_id": "BBBB1234", "domain": "template"},
        ]
        with self.assertRaises(entry_ids.EntryNotFound) as caught:
            entry_ids.find_entry(entries, "template:1234")
        self.assertIn("2 config entries of template", str(caught.exception))
        self.assertIn("more of its last characters", str(caught.exception))
        found = entry_ids.find_entry(entries, "template:B1234")
        self.assertEqual(found["entry_id"], "BBBB1234")

    def test_short_form_needs_four_characters(self) -> None:
        self.assertIn("at least 4", self.error("template:001"))

    def test_text_that_is_no_id_names_both_forms(self) -> None:
        for given in ("", "template", ":X001", "no-such-entry"):
            with self.subTest(given=given):
                text = self.error(given)
                self.assertIn("the full entry ID", text)
                self.assertIn(repr(given), text)


class DescribedTest(unittest.TestCase):
    """What a tool shows of an entry: no data and no option."""

    ENTRY: ClassVar[dict[str, Any]] = {
        "entry_id": "01JABCDEFGHJKMNPQRSTVWX001",
        "domain": "template",
        "title": "Zero Reading",
        "source": "user",
        "disabled_by": None,
        "integration_type": "helper",
        "data": {"token": "the-value-that-no-output-may-hold"},
        "options": {"state": "{{ 0 }}"},
    }

    def test_view_holds_the_identity_the_entities_and_the_devices(self) -> None:
        view = entry_ids.described(
            self.ENTRY,
            [{"entity_id": "sensor.b"}, {"entity_id": "sensor.a"}],
            [{"name": "Hub"}, {"name": None}],
        )
        self.assertEqual(
            view,
            {
                "entry_id": "01JABCDEFGHJKMNPQRSTVWX001",
                "domain": "template",
                "title": "Zero Reading",
                "source": "user",
                "disabled_by": None,
                "integration_type": "helper",
                "holds_setup_data": True,
                "entities": ["sensor.a", "sensor.b"],
                "devices": ["Hub", "a device with no name"],
            },
        )

    def test_view_holds_no_value_of_the_data_and_of_the_options(self) -> None:
        view = entry_ids.described(self.ENTRY, [], [])
        self.assertNotIn("the-value-that-no-output-may-hold", repr(view))
        self.assertNotIn("{{ 0 }}", repr(view))

    def test_entry_with_no_data_says_so(self) -> None:
        view = entry_ids.described({**self.ENTRY, "data": {}}, [], [])
        self.assertIs(view["holds_setup_data"], False)

    def test_record_holds_the_options_and_only_the_names_of_the_data(self) -> None:
        entities = [
            {
                "entity_id": "sensor.a",
                "unique_id": "u1",
                "name": "My A",
                "original_name": "A",
                "platform": "template",
            }
        ]
        kept = entry_ids.recorded(self.ENTRY, entities, [{"name": "Hub"}])
        self.assertEqual(kept["options"], {"state": "{{ 0 }}"})
        self.assertEqual(kept["data_keys"], ["token"])
        self.assertEqual(kept["entities"], entities)
        self.assertNotIn("the-value-that-no-output-may-hold", repr(kept))
        self.assertNotIn("data", kept)


class CheckTitleTest(unittest.TestCase):
    """The new title that a tool sets for an entry."""

    def error(self, now: str, new: str) -> str:
        with self.assertRaises(entry_ids.TitleRefused) as caught:
            entry_ids.check_title(now, new)
        return str(caught.exception)

    def test_new_title_is_returned_as_it_is(self) -> None:
        self.assertEqual(
            entry_ids.check_title("demo-board-7", "Demo Board 7"), "Demo Board 7"
        )
        # The UI's rename dialog sends the text as it is, with no strip.
        self.assertEqual(entry_ids.check_title("A", " B "), " B ")

    def test_title_with_no_character_other_than_a_space_is_refused(self) -> None:
        for new in ("", " ", "  \t\n"):
            with self.subTest(new=new):
                self.assertIn(
                    "a character other than a space", self.error("Demo Title", new)
                )

    def test_title_that_the_entry_holds_already_is_refused(self) -> None:
        text = self.error("17 Demo Lamp", "17 Demo Lamp")
        self.assertIn("already", text)
        self.assertIn("'17 Demo Lamp'", text)

    def test_title_in_another_letter_case_is_a_change(self) -> None:
        self.assertEqual(entry_ids.check_title("demo lamp", "Demo Lamp"), "Demo Lamp")


class CheckChangesTest(unittest.TestCase):
    """The values that a tool changes for an entry: a title and the system options."""

    NOW: ClassVar[dict[str, object]] = {
        "title": "Demo Lamp",
        "pref_disable_polling": False,
        "pref_disable_new_entities": False,
    }

    def error(self, given: dict[str, object]) -> str:
        with self.assertRaises(entry_ids.TitleRefused) as caught:
            entry_ids.check_changes(self.NOW, given)
        return str(caught.exception)

    def test_each_given_field_in_the_order_of_the_fields(self) -> None:
        self.assertEqual(
            entry_ids.check_changes(
                self.NOW, {"pref_disable_polling": True, "title": "Demo Lamp 2"}
            ),
            {"title": "Demo Lamp 2", "pref_disable_polling": True},
        )

    def test_no_field_is_refused(self) -> None:
        self.assertIn("at least one", self.error({}))

    def test_option_that_the_entry_holds_already_is_refused(self) -> None:
        text = self.error({"title": "Demo Lamp 2", "pref_disable_polling": False})
        self.assertIn("pref_disable_polling", text)
        self.assertIn("already", text)

    def test_title_keeps_its_own_checks(self) -> None:
        self.assertIn("a character other than a space", self.error({"title": " "}))


if __name__ == "__main__":
    unittest.main()
