"""The file format of the journal, its writer and its checking reader.

The journal stores lines of text and does not interpret them.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterator
from typing import NamedTuple

_START = "0" * 64  # stands for the hash before the first record


class Head(NamedTuple):
    """The number of records and the hash of the last one."""

    count: int
    hash: str


class JournalError(ValueError):
    """A journal was refused. `place` is the first bad record, counted from 1."""

    def __init__(self, place: int, problem: str) -> None:
        super().__init__(f"journal record {place}: {problem}")
        self.place = place


class JournalWriter:
    """Writes a new journal. It fits where a text stream is written to line by line."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        """Create the file at `path`. One that exists raises `FileExistsError`."""
        self._file = open(path, "xb", buffering=0)  # no buffer, so nothing is written later
        self._head = Head(0, _START)
        self._failed = False
        # Sync the directory too, or a crash can lose the new file as a whole.
        directory = os.open(os.path.dirname(os.path.abspath(path)), os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    @property
    def head(self) -> Head:
        """The head after the last record that was written and synced."""
        return self._head

    def write(self, line: str) -> int:
        """Append `line` as one record, and return only when it is on disk."""
        if self._failed:
            raise RuntimeError("the journal refuses further writes after a failed one")
        if not isinstance(line, str):
            raise TypeError("the journal stores text")
        try:
            place = self._head.count + 1
            digest = _hash(self._head.hash, place, line)
            rest = memoryview(_encode(place, line, digest) + b"\n")
            while rest:
                rest = rest[self._file.write(rest):]
            os.fsync(self._file.fileno())
        except BaseException:
            self._failed = True  # the file may end in half a record
            raise
        self._head = Head(place, digest)
        return len(line)

    def close(self) -> None:
        self._file.close()

    def __enter__(self) -> JournalWriter:
        return self

    def __exit__(self, *error: object) -> None:
        self.close()


class Journal:
    """A checked journal. Iterating gives the lines that were written, in order.

    `head` is the head of the complete records. `incomplete` is the place of a
    last record without its line end, which is left out, or `None`.
    """

    def __init__(self, lines: tuple[str, ...], head: Head, incomplete: int | None) -> None:
        self._lines = lines
        self.head = head
        self.incomplete = incomplete

    def __iter__(self) -> Iterator[str]:
        return iter(self._lines)


def read(path: str | os.PathLike[str], expected: Head | None = None) -> Journal:
    """Check the whole chain of the file at `path`, then return its records.

    A changed, removed or inserted record raises `JournalError`. With `expected`,
    a head kept earlier, so does a journal that lacks that record or has another
    one in its place. Records after it are checked by the chain alone.
    """
    if expected is not None and expected.count < 0:
        raise ValueError("an expected head can't have a negative count")
    with open(path, "rb") as file:
        *records, rest = file.read().split(b"\n")
    lines: list[str] = []
    hashes = [_START]
    for place, stored in enumerate(records, start=1):
        try:
            line = json.loads(stored)["line"]
            digest = _hash(hashes[-1], place, line)
            # Comparing the bytes also refuses a change that reads the same as JSON.
            # Only text: the number 5 hashes like "5", and would be encoded as itself.
            intact = isinstance(line, str) and stored == _encode(place, line, digest)
        except (ValueError, KeyError, TypeError, RecursionError):
            intact = False
        if not intact:
            raise JournalError(place, "changed, or a record was removed or inserted here")
        lines.append(line)
        hashes.append(digest)
    if expected is not None:
        if expected.count > len(lines):
            raise JournalError(len(lines) + 1, f"missing: expected at least {expected.count} records")
        if hashes[expected.count] != expected.hash:
            raise JournalError(expected.count, "its hash differs from the expected head")
    return Journal(tuple(lines), Head(len(lines), hashes[-1]), len(lines) + 1 if rest else None)


def _hash(previous: str, place: int, line: str) -> str:
    return hashlib.sha256(f"{previous}{place}\n{line}".encode("utf-8")).hexdigest()


def _encode(place: int, line: str, digest: str) -> bytes:
    """One stored record, without its line end. JSON escapes the line ends in `line`."""
    return json.dumps({"place": place, "line": line, "hash": digest}).encode("ascii")
