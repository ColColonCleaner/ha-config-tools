"""The record of a write: its name, its content, and the file on the disk."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from support import load

records = load("records")

TIME = datetime.datetime(2026, 11, 30, 4, 5, 6, 789, tzinfo=datetime.UTC)


class RecordNameTest(unittest.TestCase):
    """The file name of a record."""

    def test_name_holds_the_utc_time_the_kind_and_the_id(self) -> None:
        self.assertEqual(
            records.record_name(TIME, "automation", "evening"),
            "20261130T040506000789Z-automation-evening.json",
        )

    def test_time_of_another_zone_becomes_utc(self) -> None:
        zone = datetime.timezone(datetime.timedelta(hours=-6))
        local = datetime.datetime(2026, 11, 29, 22, 5, 6, 789, tzinfo=zone)
        self.assertEqual(
            records.record_name(local, "automation", "evening"),
            records.record_name(TIME, "automation", "evening"),
        )

    def test_id_is_never_a_path(self) -> None:
        name = records.record_name(TIME, "automation", "../../etc/passwd x:y")
        self.assertEqual(
            name, "20261130T040506000789Z-automation-______etc_passwd_x_y.json"
        )
        self.assertNotIn("/", name)
        self.assertNotIn("..", name)

    def test_long_id_is_cut(self) -> None:
        name = records.record_name(TIME, "automation", "a" * 200)
        self.assertEqual(len(name), len("20261130T040506000789Z-automation-.json") + 60)


class RecordContentTest(unittest.TestCase):
    """What a record holds."""

    def test_record_holds_the_item_before_and_after_with_the_time_and_the_tool(
        self,
    ) -> None:
        content = records.record(
            time=TIME,
            tool="config_tools__save_automation",
            user_id="user-1",
            kind="automation",
            key="evening",
            before={"id": "evening", "alias": "old"},
            after={"id": "evening", "alias": "new"},
        )
        self.assertEqual(
            content,
            {
                "time": "2026-11-30 04:05:06 UTC",
                "tool": "config_tools__save_automation",
                "user_id": "user-1",
                "kind": "automation",
                "id": "evening",
                "before": {"id": "evening", "alias": "old"},
                "after": {"id": "evening", "alias": "new"},
            },
        )

    def test_new_item_has_no_before_and_a_delete_has_no_after(self) -> None:
        made = records.record(
            time=TIME, tool="t", user_id=None, kind="k", key="a", before=None, after={}
        )
        gone = records.record(
            time=TIME, tool="t", user_id=None, kind="k", key="a", before={}, after=None
        )
        self.assertIsNone(made["before"])
        self.assertIsNone(gone["after"])
        self.assertIsNone(made["user_id"])

    def test_value_that_json_cannot_hold_becomes_its_text(self) -> None:
        content = records.record(
            time=TIME,
            tool="t",
            user_id=None,
            kind="k",
            key="a",
            before={"at": datetime.date(2026, 11, 30)},
            after=None,
        )
        self.assertEqual(content["before"], {"at": "2026-11-30"})


class WriteRecordTest(unittest.TestCase):
    """The record file on the disk."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name) / "config_tools" / "records"
        self.content = {"id": "evening", "before": {"alias": "Küche"}, "after": None}

    def test_file_holds_the_content_and_the_folder_is_made(self) -> None:
        path = records.write_record(str(self.folder), "r.json", self.content)
        self.assertEqual(Path(path), self.folder / "r.json")
        self.assertEqual(
            json.loads(Path(path).read_text(encoding="utf-8")), self.content
        )

    def test_file_is_utf8_with_lf_and_a_last_newline(self) -> None:
        path = records.write_record(str(self.folder), "r.json", self.content)
        data = Path(path).read_bytes()
        self.assertIn("Küche".encode(), data)
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"}\n"))

    def test_folder_that_cannot_be_made_is_a_record_error(self) -> None:
        # A file in the place of the folder fails the write itself (L4).
        self.folder.parent.mkdir(parents=True)
        self.folder.write_text("in the way", encoding="utf-8")
        with self.assertRaises(records.RecordError) as raised:
            records.write_record(str(self.folder), "r.json", self.content)
        self.assertIn("does not reach the disk", str(raised.exception))

    def test_no_temporary_file_stays(self) -> None:
        records.write_record(str(self.folder), "r.json", self.content)
        self.assertEqual([p.name for p in self.folder.iterdir()], ["r.json"])

    def test_file_that_reads_back_with_another_content_is_an_error(self) -> None:
        with (
            mock.patch.object(records.json, "loads", return_value={"other": 1}),
            self.assertRaises(records.RecordError) as raised,
        ):
            records.write_record(str(self.folder), "r.json", self.content)
        self.assertIn("another content", str(raised.exception))

    def test_file_that_does_not_read_back_is_an_error(self) -> None:
        with (
            mock.patch.object(records.json, "loads", side_effect=ValueError("bad")),
            self.assertRaises(records.RecordError) as raised,
        ):
            records.write_record(str(self.folder), "r.json", self.content)
        self.assertIn("does not read back", str(raised.exception))

    def test_folder_of_the_records_is_below_the_configuration_folder(self) -> None:
        self.assertEqual(records.RECORD_FOLDER, ("config_tools", "records"))


if __name__ == "__main__":
    unittest.main()
