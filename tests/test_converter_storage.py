"""The files that the converter keeps."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from support import load

storage = load("converter.storage")

BATCH = "0a1b2c3d"


class StorageTest(unittest.TestCase):
    """The paths, the JSON files and the filter stages."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.record = storage.record_path(self.root, BATCH, "sensor.x")

    def test_each_file_is_in_the_folder_of_the_converter(self) -> None:
        paths = (
            storage.proposal_path(self.root, BATCH),
            self.record,
            storage.stages_path(self.root),
        )
        self.assertEqual(
            [path.relative_to(self.root).as_posix() for path in paths],
            [
                "config_tools/converter/0a1b2c3d.json",
                "config_tools/converter/records/0a1b2c3d/sensor.x.json",
                "config_tools/converter/stages.json",
            ],
        )

    def test_file_that_does_not_exist_reads_as_none(self) -> None:
        self.assertIsNone(storage.read_json(self.record))

    def test_batch_with_no_record_is_not_started(self) -> None:
        self.assertFalse(storage.batch_started(self.root, BATCH))

    def test_value_reads_back_as_its_plain_form_and_a_set_becomes_text(self) -> None:
        value = {"b": [1, {"c": None}], "a": "é", "labels": {"x"}}
        storage.write_json(self.record, value)
        self.assertEqual(storage.read_json(self.record), storage.plain(value))
        self.assertEqual(storage.plain(value)["a"], "é")
        self.assertIsInstance(storage.plain(value)["labels"], str)

    def test_write_leaves_no_second_file_and_ends_with_one_newline(self) -> None:
        storage.write_json(self.record, {"a": 1})
        self.assertEqual(
            [path.name for path in self.record.parent.iterdir()], ["sensor.x.json"]
        )
        content = self.record.read_bytes()
        self.assertTrue(content.endswith(b"}\n"))
        self.assertNotIn(b"\r", content)

    def test_batch_with_a_record_is_started(self) -> None:
        storage.write_json(self.record, {"a": 1})
        self.assertTrue(storage.batch_started(self.root, BATCH))

    def test_stages_file_reads_as_empty_before_the_first_stage(self) -> None:
        self.assertEqual(storage.read_stages(self.root), {})

    def test_stage_is_kept_and_a_stage_with_none_is_forgotten(self) -> None:
        storage.save_stage(
            self.root, "key-1", {"entry_id": "e1", "entity_id": "sensor.a"}
        )
        storage.save_stage(
            self.root, "key-2", {"entry_id": "e2", "entity_id": "sensor.b"}
        )
        storage.save_stage(self.root, "key-1", None)
        storage.save_stage(self.root, "never-there", None)
        self.assertEqual(
            storage.read_stages(self.root),
            {"key-2": {"entry_id": "e2", "entity_id": "sensor.b"}},
        )

    def test_stages_file_that_holds_no_mapping_reads_as_empty(self) -> None:
        storage.stages_path(self.root).parent.mkdir(parents=True)
        storage.stages_path(self.root).write_text("[1, 2]\n", encoding="utf-8")
        self.assertEqual(storage.read_stages(self.root), {})


if __name__ == "__main__":
    unittest.main()
