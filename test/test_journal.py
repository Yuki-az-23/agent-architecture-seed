"""The journal file alone: its chain, its head and its writer."""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from journal import Head, JournalError, JournalWriter, read

LINES = ["one\n", "two\n", "ü \"three\"\nstill three\n", "four\n"]


class JournalCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "journal"

    def write(self, lines=LINES):
        with JournalWriter(self.path) as writer:
            for line in lines:
                writer.write(line)
        return writer.head

    def stored(self):
        return self.path.read_bytes().splitlines(keepends=True)


class ReadTests(JournalCase):
    def refused_at(self, records, place, expected=None):
        self.path.write_bytes(b"".join(records))
        with self.assertRaises(JournalError) as caught:
            read(self.path, expected)  # raises here, before a line can be taken
        self.assertEqual(caught.exception.place, place)

    def test_the_lines_and_the_head_come_back(self):
        head = self.write()
        journal = read(self.path, head)
        self.assertEqual(list(journal), LINES)
        self.assertEqual((journal.head, journal.incomplete), (head, None))
        self.assertEqual(head.count, 4)

    def test_each_record_holds_its_place_line_and_chained_hash(self):
        self.write()
        previous = "0" * 64
        for place, (stored, line) in enumerate(zip(self.stored(), LINES), start=1):
            previous = hashlib.sha256(f"{previous}{place}\n{line}".encode()).hexdigest()
            self.assertEqual(json.loads(stored), {"place": place, "line": line, "hash": previous})

    def test_a_changed_removed_inserted_or_swapped_record_is_refused_with_its_place(self):
        self.write()
        a, b, c, d = self.stored()
        other_hash = c[:-4] + (b"0" if c[-4:-3] != b"0" else b"1") + c[-3:]
        for name, records, place in (
            ("changed line", [a, b.replace(b"two", b"owt"), c, d], 2),
            ("changed place", [a, b.replace(b'"place": 2', b'"place": 5'), c, d], 2),
            ("changed hash", [a, b, other_hash, d], 3),
            ("changed spacing", [a, b.replace(b": ", b":"), c, d], 2),
            ("not a record", [a, b"[]\n", c, d], 2),
            ("removed first", [b, c, d], 1),
            ("removed", [a, c, d], 2),
            ("inserted", [a, b, b, c, d], 3),
            ("swapped", [a, c, b, d], 2),
            ("lost line end", [a, b[:-1], c, d], 2),
        ):
            with self.subTest(name):
                self.refused_at(records, place)

    def test_a_line_changed_to_a_value_that_prints_the_same_is_refused(self):
        for text, value in (("5", b"5"), ("1.5", b"1.5"), ("None", b"null"), ("True", b"true")):
            with self.subTest(text):
                self.path.unlink(missing_ok=True)
                head = self.write(["one\n", text])
                a, b = self.stored()
                self.refused_at([a, b.replace(f'"{text}"'.encode(), value)], 2, head)

    def test_cut_off_records_are_detected_only_with_the_expected_head(self):
        head = self.write()
        kept = self.stored()[:2]
        self.path.write_bytes(b"".join(kept))
        self.assertEqual(list(read(self.path)), LINES[:2])
        self.refused_at(kept, 3, head)

    def test_an_older_head_is_accepted_and_another_hash_is_not(self):
        older = self.write(LINES[:2])
        self.path.unlink()
        self.write()
        self.assertEqual(list(read(self.path, older)), LINES)
        self.refused_at(self.stored(), 2, Head(2, "f" * 64))

    def test_an_expected_head_with_a_negative_count_is_refused(self):
        head = self.write()
        with self.assertRaises(ValueError):
            read(self.path, Head(-1, head.hash))

    def test_a_last_line_without_its_end_is_incomplete_and_the_others_are_given(self):
        head = self.write()
        whole = self.path.read_bytes()
        for cut in (1, 20):
            with self.subTest(cut=cut):
                self.path.write_bytes(whole[:-cut])
                journal = read(self.path)
                self.assertEqual((list(journal), journal.incomplete), (LINES[:3], 4))
                self.assertEqual(journal.head.count, 3)
                self.refused_at([whole[:-cut]], 4, head)


class WriterTests(JournalCase):
    def test_a_new_file_is_synced_with_its_folder(self):
        synced = []
        with mock.patch.object(os, "fsync", lambda number: synced.append(os.fstat(number).st_ino)):
            JournalWriter(self.path).close()
        self.assertEqual(synced, [self.path.parent.stat().st_ino])

    def test_a_record_that_the_disk_takes_in_parts_is_stored_whole(self):
        with JournalWriter(self.path) as writer:
            file = writer._file
            with mock.patch.object(writer, "_file", wraps=file) as slow:
                slow.write.side_effect = lambda data: file.write(data[:7])
                writer.write("one\n")
            writer.write("two\n")
        self.assertEqual(list(read(self.path)), ["one\n", "two\n"])

    def test_a_record_is_in_the_file_and_synced_when_write_returns(self):
        synced = []
        with JournalWriter(self.path) as writer:
            with mock.patch.object(os, "fsync", lambda number: synced.append(self.path.read_bytes())):
                writer.write("one\n")
        self.assertEqual(synced, [self.path.read_bytes()])
        self.assertTrue(synced[0].endswith(b"\n"))

    def test_there_is_no_way_to_change_or_remove_a_record(self):
        with JournalWriter(self.path) as writer:
            public = {name for name in dir(writer) if not name.startswith("_")}
            self.assertEqual(public, {"write", "close", "head"})

    def test_an_existing_file_is_refused_and_left_unchanged(self):
        self.path.write_bytes(b"kept")
        with self.assertRaises(FileExistsError):
            JournalWriter(self.path)
        self.assertEqual(self.path.read_bytes(), b"kept")

    def test_a_line_that_is_not_text_is_refused_and_nothing_is_written(self):
        with JournalWriter(self.path) as writer:
            with self.assertRaises(TypeError):
                writer.write(5)
            writer.write("one\n")
        self.assertEqual(list(read(self.path)), ["one\n"])

    def test_a_failed_write_stops_further_writes(self):
        with JournalWriter(self.path) as writer:
            writer.write("one\n")
            head = writer.head
            with mock.patch.object(os, "fsync", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    writer.write("two\n")
            left = self.path.read_bytes()
            with self.assertRaises(RuntimeError):
                writer.write("three\n")
            self.assertEqual(writer.head, head)
        self.assertEqual(self.path.read_bytes(), left)


if __name__ == "__main__":
    unittest.main()
