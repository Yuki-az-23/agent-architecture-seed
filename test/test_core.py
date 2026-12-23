import ast
import sys
import unittest
from dataclasses import FrozenInstanceError, fields
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from core import (
    Adapter,
    Clock,
    Context,
    Event,
    EventSink,
    EventStream,
    Kind,
    Module,
    OrderRequest,
    OrderSink,
    Plugin,
    Side,
)

CORE = Path(__file__).resolve().parents[1] / "core"

MODULE_METHODS = {
    "name": "example",
    "start": lambda self, context: context.publish("ready", True),
    "stop": lambda self: None,
}
CONTEXT_METHODS = {
    "publish": lambda self, key, value: None,
    "read": lambda self, module, key: None,
}
SINK_METHODS = {"submit": lambda self, type, source, time, data: None}
STREAM_METHODS = {"subscribe": lambda self, receive: None}
CLOCK_METHODS = {"now": lambda self: datetime(2026, 1, 1, tzinfo=timezone.utc)}
ORDER_METHODS = {"send": lambda self, order: None}
INTERFACES = [
    (Context, CONTEXT_METHODS),
    (EventSink, SINK_METHODS),
    (EventStream, STREAM_METHODS),
    (Clock, CLOCK_METHODS),
    (OrderSink, ORDER_METHODS),
]


def example_event(data):
    return Event("example", "adapter", datetime(2026, 1, 1, tzinfo=timezone.utc), 1, data)


class CoreContractTests(unittest.TestCase):
    def test_complete_examples_can_be_created(self):
        for base in (Module, Adapter, Plugin):
            with self.subTest(base=base.__name__):
                example = type("Example", (base,), MODULE_METHODS)()
                self.assertIsInstance(example, Module)
                self.assertEqual(example.name, "example")
        for base, methods in INTERFACES:
            with self.subTest(base=base.__name__):
                self.assertIsInstance(type("Example", (base,), methods)(), base)

    def test_a_missing_required_method_is_refused(self):
        cases = [(base, MODULE_METHODS) for base in (Module, Adapter, Plugin)] + INTERFACES
        for base, methods in cases:
            for missing in methods:
                with self.subTest(base=base.__name__, missing=missing):
                    rest = {name: value for name, value in methods.items() if name != missing}
                    with self.assertRaisesRegex(TypeError, missing):
                        type("Example", (base,), rest)()

    def test_an_event_cannot_be_changed(self):
        event = example_event({"value": 1})
        for field in fields(Event):
            with self.subTest(field=field.name):
                with self.assertRaises(FrozenInstanceError):
                    setattr(event, field.name, None)
                with self.assertRaises(FrozenInstanceError):
                    delattr(event, field.name)

    def test_event_data_cannot_be_changed(self):
        original = {"value": 1}
        event = example_event(original)
        with self.assertRaises(TypeError):
            event.data["value"] = 2
        with self.assertRaises(TypeError):
            del event.data["value"]
        original["value"] = 2
        self.assertEqual(event.data, {"value": 1})

    def test_events_with_the_same_fields_are_equal(self):
        event, same = example_event({"value": 1}), example_event({"value": 1})
        self.assertEqual(event, same)
        self.assertEqual(hash(event), hash(same))
        self.assertNotEqual(event, example_event({"value": 2}))

    def test_an_order_cannot_be_changed(self):
        order = OrderRequest("order-1", "ABC", Side.BUY, Decimal("2"), Decimal("10.5"))
        for field in fields(OrderRequest):
            with self.subTest(field=field.name):
                with self.assertRaises(FrozenInstanceError):
                    setattr(order, field.name, None)
                with self.assertRaises(FrozenInstanceError):
                    delattr(order, field.name)

    def test_the_limit_price_is_optional(self):
        self.assertIsNone(OrderRequest("order-1", "ABC", Side.SELL, Decimal("2")).limit_price)

    def test_only_adapters_and_plugins_can_be_registered(self):
        self.assertEqual([kind.name for kind in Kind], ["ADAPTER", "PLUGIN"])

    def test_core_imports_only_the_standard_library_and_itself(self):
        for path in CORE.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    names = [node.module]
                else:
                    continue
                for name in names:
                    self.assertIn(name.split(".")[0], sys.stdlib_module_names | {"core"}, path.name)


if __name__ == "__main__":
    unittest.main()
