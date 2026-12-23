"""Recovery: crash a live run of the parity scenario, and replay what the journal holds."""

import io
import logging
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from uuid import UUID

from execution import OrderState
from journal import JournalWriter, read
from kernel.runtime import Mode
from test.test_kernel_parity import World, observe, run, start_up


class Crash(BaseException):
    """Ends the run like a killed process: nothing in the program catches it."""


class DyingFile:
    """Writes `whole` records, then `share` of the next one, and crashes."""

    def __init__(self, file, whole, share):
        self.file, self.left, self.share = file, whole, share

    def write(self, data):
        if not self.left:
            self.file.write(data[:int(len(data) * self.share)])
            raise Crash
        self.left -= 1
        return self.file.write(data)

    def __getattr__(self, name):
        return getattr(self.file, name)


class RecoveryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        logging.disable(logging.CRITICAL)  # the scenario fails on purpose
        cls.addClassCleanup(logging.disable, logging.NOTSET)
        # The adapter gives each snapshot a random id. Fixed, two live runs record the same lines.
        fixed = mock.patch("adapters.example.uuid4", lambda: UUID(int=1))
        fixed.start()
        cls.addClassCleanup(fixed.stop)
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)
        modules = cls.live("full")
        cls.events, cls.states = modules["observer"].events, modules["observer"].states
        cls.lines = list(read(cls.folder / "full"))

    @classmethod
    def live(cls, name, die_after=None, share=0, world=None):
        with JournalWriter(cls.folder / name) as journal:
            if die_after is not None:
                journal._file = DyingFile(journal._file, die_after, share)
            runtime = start_up(Mode.LIVE, world or World(), journal)
            observe(runtime.modules)
            runtime.run()
        return runtime.modules

    def recover(self, whole, share):
        """Crash a live run after `whole` records, and replay what it left."""
        name = f"{self.id()}-{whole}-{share}"  # each run needs a new file
        world = World()
        with self.assertRaises(Crash):
            self.live(name, whole, share, world)
        journal = read(self.folder / name)
        self.assertEqual(list(journal), self.lines[:whole])
        self.assertEqual(journal.incomplete, whole + 1 if share else None)
        modules, _ = run(Mode.REPLAY, World(), journal)
        return modules, world

    def test_the_journal_takes_the_place_of_a_text_stream(self):
        modules, recording = run(Mode.LIVE, World())
        self.assertEqual(self.lines, io.StringIO(recording).readlines())
        replayed, _ = run(Mode.REPLAY, World(), read(self.folder / "full"))
        self.assertEqual(replayed["observer"].states, modules["observer"].states)

    def test_a_crash_at_any_record_gives_the_state_after_the_last_complete_one(self):
        for whole in range(len(self.lines)):
            for share in (0, 0.5):  # between two records, and in the middle of one
                with self.subTest(whole=whole, share=share):
                    observer = self.recover(whole, share)[0]["observer"]
                    self.assertEqual(len(observer.events), whole)
                    if whole:
                        # The time of the state, the orders, the snapshot and the report.
                        self.assertEqual(observer.states[-1], self.states[whole - 1])

    def test_a_crash_around_the_approval_shows_whether_the_order_can_have_been_sent(self):
        approval = next(number for number, event in enumerate(self.events, start=1)
                        if event.type == "order_approved" and event.data["order_id"] == "plugin-1")
        self.assertEqual([(event.type, event.data["order_id"]) for event in self.events[approval - 2:approval + 1]],
                         [(kind, "plugin-1") for kind in ("order_requested", "order_approved", "order_accepted")])
        for whole, sent, state in ((approval - 1, False, OrderState.CREATED), (approval, True, OrderState.SENT)):
            with self.subTest(state=state):
                modules, world = self.recover(whole, 0.5)
                self.assertEqual("order plugin-1" in world.calls, sent)  # whether it did reach the provider
                order = modules["execution"].order("plugin-1")
                self.assertEqual((order.state, order.filled), (state, 0))


if __name__ == "__main__":
    unittest.main()
