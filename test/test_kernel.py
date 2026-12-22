import ast
import sys
import unittest
from pathlib import Path

from core import Kind, Plugin
from kernel import DuplicateModuleError, Kernel, LifecycleError, StartError, State, StopError
from registry import Registry, UnknownNameError

KERNEL = Path(__file__).resolve().parents[1] / "kernel"


class Example(Plugin):
    """Logs its steps, and raises the errors it was given."""

    def __init__(self, name, log, start_error=None, stop_error=None):
        self._name = name
        self.log = log
        self.start_error = start_error
        self.stop_error = stop_error
        self.context = None

    @property
    def name(self):
        return self._name

    def start(self, context):
        self.log.append(f"start {self.name}")
        self.context = context
        if self.start_error:
            raise self.start_error

    def stop(self):
        self.log.append(f"stop {self.name}")
        if self.stop_error:
            raise self.stop_error


class KernelTests(unittest.TestCase):
    def setUp(self):
        self.registry = Registry()
        self.kernel = Kernel(self.registry)
        self.log = []

    def add(self, name, **errors):
        module = Example(name, self.log, **errors)
        self.kernel.add(module)
        return module

    def assert_refused(self, step, call, state):
        with self.assertRaisesRegex(LifecycleError, f"can't {step} while the kernel is {state.value}"):
            call()
        self.assertIs(self.kernel.state, state)

    def test_a_registered_module_is_found_started_and_stopped(self):
        self.registry.register(Kind.PLUGIN, "example", lambda: Example("example", self.log))
        self.kernel.add_registered(Kind.PLUGIN, "example")
        self.assertIs(self.kernel.state, State.CREATED)
        self.kernel.start()
        self.assertIs(self.kernel.state, State.RUNNING)
        self.assertEqual(self.log, ["start example"])
        self.kernel.stop()
        self.assertIs(self.kernel.state, State.STOPPED)
        self.assertEqual(self.log, ["start example", "stop example"])

    def test_an_unregistered_name_is_refused(self):
        with self.assertRaises(UnknownNameError):
            self.kernel.add_registered(Kind.PLUGIN, "missing")

    def test_modules_start_in_the_order_added_and_stop_in_reverse(self):
        self.registry.register(Kind.PLUGIN, "a", lambda: Example("a", self.log))
        self.add("c")
        self.kernel.add_registered(Kind.PLUGIN, "a")
        self.add("b")
        self.kernel.start()
        self.kernel.stop()
        self.assertEqual(self.log, ["start c", "start a", "start b", "stop b", "stop a", "stop c"])

    def test_two_modules_with_the_same_name_are_refused(self):
        self.registry.register(Kind.PLUGIN, "other", lambda: Example("same", self.log))
        self.add("same")
        with self.assertRaisesRegex(DuplicateModuleError, "'same'"):
            self.add("same")
        with self.assertRaisesRegex(DuplicateModuleError, "'same'"):
            self.kernel.add_registered(Kind.PLUGIN, "other")
        self.kernel.start()
        self.assertEqual(self.log, ["start same"])

    def test_steps_outside_the_lifecycle_are_refused(self):
        created = []
        self.registry.register(Kind.PLUGIN, "late", lambda: created.append("late"))
        self.add("a")
        self.assert_refused("stop", self.kernel.stop, State.CREATED)
        self.kernel.start()
        self.assert_refused("start", self.kernel.start, State.RUNNING)
        self.assert_refused("add", lambda: self.add("late"), State.RUNNING)
        self.assert_refused("add", lambda: self.kernel.add_registered(Kind.PLUGIN, "late"), State.RUNNING)
        self.kernel.stop()
        self.assert_refused("start", self.kernel.start, State.STOPPED)
        self.assert_refused("stop", self.kernel.stop, State.STOPPED)
        self.assert_refused("add", lambda: self.add("late"), State.STOPPED)
        self.assertEqual(self.log, ["start a", "stop a"])
        self.assertEqual(created, [])

    def test_a_failed_start_stops_the_started_modules_in_reverse(self):
        cause = OSError("no connection")
        stop_error = ValueError("stuck")
        self.add("a")
        self.add("b", stop_error=stop_error)
        self.add("c", start_error=cause)
        self.add("d")
        with self.assertRaisesRegex(StartError, "'c' failed to start.*no connection.*'b'.*stuck") as caught:
            self.kernel.start()
        self.assertEqual(caught.exception.module, "c")
        self.assertIs(caught.exception.__cause__, cause)
        self.assertEqual(caught.exception.stop_failures, {"b": stop_error})
        self.assertEqual(self.log, ["start a", "start b", "start c", "stop b", "stop a"])
        self.assert_refused("start", self.kernel.start, State.FAILED)
        self.assert_refused("stop", self.kernel.stop, State.FAILED)
        self.assert_refused("add", lambda: self.add("e"), State.FAILED)

    def test_an_interrupted_start_stops_the_started_modules(self):
        self.add("a")
        self.add("b", start_error=KeyboardInterrupt())
        with self.assertRaises(KeyboardInterrupt):
            self.kernel.start()
        self.assertEqual(self.log, ["start a", "start b", "stop a"])
        self.assertIs(self.kernel.state, State.FAILED)

    def test_a_failed_stop_still_stops_the_others_and_reports_every_failure(self):
        first, second = ValueError("one"), OSError("two")
        self.add("a", stop_error=second)
        self.add("b")
        self.add("c", stop_error=first)
        self.kernel.start()
        with self.assertRaisesRegex(StopError, "'c'.*one.*'a'.*two") as caught:
            self.kernel.stop()
        self.assertEqual(caught.exception.failures, {"c": first, "a": second})
        self.assertEqual(self.log[3:], ["stop c", "stop b", "stop a"])
        self.assert_refused("start", self.kernel.start, State.FAILED)

    def test_modules_read_each_other_but_write_only_under_their_own_name(self):
        a, b = self.add("a"), self.add("b")
        self.kernel.start()
        a.context.publish("key", 1)
        self.assertEqual(b.context.read("a", "key"), 1)
        with self.assertRaises(KeyError):
            b.context.read("b", "key")
        with self.assertRaises(KeyError):
            b.context.read("missing", "key")
        b.context.publish("key", 2)
        self.assertEqual(a.context.read("a", "key"), 1)
        self.assertEqual(a.context.read("b", "key"), 2)

    def test_kernel_imports_only_the_standard_library_core_and_registry(self):
        allowed = sys.stdlib_module_names | {"core", "registry", "kernel"}
        for path in KERNEL.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    names = [node.module]
                else:
                    continue
                for name in names:
                    self.assertIn(name.split(".")[0], allowed, path.name)


if __name__ == "__main__":
    unittest.main()
