"""The start-up part alone, with modules that only log what happens to them."""

import io
import unittest

from core import Adapter, Kind, Plugin
from kernel import State
from kernel.runtime import Mode, Runtime
from registry import Registry


class Part(Adapter, Plugin):
    def __init__(self, log, name, label=None):
        self.log = log
        self._name = name
        self.label = label or name
        log.append(f"create {self.label}")

    @property
    def name(self):
        return self._name

    def start(self, context):
        self.log.append(f"start {self.label}")

    def stop(self):
        self.log.append(f"stop {self.label}")


class Data(Part):
    def __init__(self, log, replaying):
        super().__init__(log, "data")
        log.append(f"replaying {replaying}")

    def replay(self, recording):
        self.log.append(f"replay {recording.read()}")


class RuntimeTest(unittest.TestCase):
    def setUp(self):
        self.log = []

    def runtime(self, mode, live=None):
        log = self.log
        registry, stand_ins = Registry(), Registry()
        registry.register(Kind.PLUGIN, "plugin", lambda: Part(log, "plugin"))
        registry.register(Kind.ADAPTER, "adapter", lambda: Part(log, "adapter", "real"))
        stand_ins.register(Kind.ADAPTER, "adapter", lambda: Part(log, "adapter", "stand-in"))
        return Runtime(
            mode,
            registry=registry,
            stand_ins=stand_ins,
            data=lambda replaying: Data(log, replaying),
            subscribers=[lambda: Part(log, "first"), lambda: Part(log, "second")],
            plugins=["plugin"],
            adapters=["adapter"],
            live=live or (lambda modules: log.append(f"live {' '.join(modules)}")),
        )

    def test_only_the_adapters_and_the_source_of_events_differ_between_the_modes(self):
        for mode, replaying, adapter, events in (
            (Mode.LIVE, False, "real", "live data first second plugin adapter"),
            (Mode.REPLAY, True, "stand-in", "replay lines"),
        ):
            with self.subTest(mode=mode):
                self.log.clear()
                runtime = self.runtime(mode)
                runtime.run(io.StringIO("lines"))
                order = ["data", "first", "second", "plugin", adapter]
                self.assertEqual(self.log, [
                    "create data", f"replaying {replaying}", *(f"create {name}" for name in order[1:]),
                    *(f"start {name}" for name in order),
                    events,
                    *(f"stop {name}" for name in reversed(order)),
                ])
                self.assertIs(runtime.kernel.state, State.STOPPED)

    def test_an_error_while_events_are_delivered_is_raised_after_the_kernel_has_stopped(self):
        def fail(modules):
            raise OSError("lost")

        runtime = self.runtime(Mode.LIVE, fail)
        with self.assertRaisesRegex(OSError, "lost"):
            runtime.run()
        self.assertIs(runtime.kernel.state, State.STOPPED)

    def test_a_replay_without_a_recording_is_refused_before_the_start(self):
        runtime = self.runtime(Mode.REPLAY)
        with self.assertRaisesRegex(ValueError, "needs a recording"):
            runtime.run()
        self.assertIs(runtime.kernel.state, State.CREATED)

    def test_an_unknown_mode_is_refused_before_anything_is_created(self):
        with self.assertRaises(ValueError):
            self.runtime("reply")
        self.assertEqual(self.log, [])


if __name__ == "__main__":
    unittest.main()
