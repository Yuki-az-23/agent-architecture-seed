import ast
import io
import sys
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from adapters import AdapterError, ExampleAdapter
from core import Event, Kind, Plugin
from data import DataEngine
from kernel import Kernel
from registry import Registry

ADAPTERS = Path(__file__).resolve().parents[1] / "adapters"
RAW = {"tkr": "ABC", "px": "10.50", "vol": "3", "ems": 1767323045006}


class Subscriber(Plugin):
    name = "subscriber"

    def __init__(self):
        self.received = []

    def start(self, context):
        context.read("data", "stream").subscribe(self.received.append)

    def stop(self):
        pass


def started(messages=None, record=None):
    """A running kernel. Without `messages` it has no adapter."""
    registry = Registry()
    registry.register(Kind.ADAPTER, "example", lambda: ExampleAdapter(messages))
    engine, subscriber, adapter = DataEngine(record), Subscriber(), None
    kernel = Kernel(registry)
    kernel.add(engine)
    kernel.add(subscriber)
    if messages is not None:
        adapter = registry.create(Kind.ADAPTER, "example")
        kernel.add(adapter)
    kernel.start()
    return kernel, engine, subscriber, adapter


class EventPathTests(unittest.TestCase):
    def test_raw_messages_arrive_as_canonical_events_and_replay_without_the_adapter(self):
        record = io.StringIO()
        kernel, _, live, adapter = started([RAW, {**RAW, "tkr": "XYZ", "px": "0.10000000000000000001"}], record)
        self.assertEqual(live.received, [])
        adapter.feed()
        kernel.stop()
        time = datetime(2026, 1, 2, 3, 4, 5, 6000, tzinfo=timezone.utc)
        expected = [
            Event("trade", "example", time, number, {"symbol": symbol, "price": Decimal(price), "quantity": Decimal(3)})
            for number, symbol, price in ((1, "ABC", "10.50"), (2, "XYZ", "0.10000000000000000001"))
        ]
        self.assertEqual(live.received, expected)

        kernel, engine, replayed, _ = started()
        engine.replay(io.StringIO(record.getvalue()))
        kernel.stop()
        self.assertEqual(replayed.received, live.received)


class RefusalTests(unittest.TestCase):
    def test_a_malformed_message_is_refused_by_name_and_delivers_nothing(self):
        cases = [(None, "not a mapping")]
        cases += [({k: v for k, v in RAW.items() if k != field}, f"'{field}' is missing") for field in RAW]
        cases += [
            ({**RAW, "tkr": 1}, "'tkr' must be str"),
            ({**RAW, "px": 10.5}, "'px' must be str"),
            ({**RAW, "vol": 3}, "'vol' must be str"),
            ({**RAW, "ems": "1767323045006"}, "'ems' must be int"),
            ({**RAW, "px": "ten"}, "'px' is not a finite number"),
            ({**RAW, "vol": "NaN"}, "'vol' is not a finite number"),
            ({**RAW, "ems": 10**20}, "'ems' is out of range"),
        ]
        for message, problem in cases:
            with self.subTest(problem=problem):
                record = io.StringIO()
                kernel, _, subscriber, adapter = started([message, RAW], record)
                with self.assertRaisesRegex(AdapterError, f"adapter 'example' .*{problem}"):
                    adapter.feed()
                self.assertEqual((subscriber.received, record.getvalue()), ([], ""))
                adapter.feed()
                self.assertEqual([event.sequence for event in subscriber.received], [1])
                kernel.stop()

    def test_feeding_outside_a_run_is_refused(self):
        with self.assertRaisesRegex(RuntimeError, "not started"):
            ExampleAdapter([RAW]).feed()
        kernel, _, subscriber, adapter = started([RAW])
        kernel.stop()
        with self.assertRaisesRegex(RuntimeError, "not started"):
            adapter.feed()
        self.assertEqual(subscriber.received, [])


class ImportTests(unittest.TestCase):
    """That `data/` does not import `adapters/` is tested in `test_data.py`."""

    def test_adapters_import_only_the_standard_library_and_core(self):
        allowed = sys.stdlib_module_names | {"core", "adapters"}
        for path in ADAPTERS.rglob("*.py"):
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
