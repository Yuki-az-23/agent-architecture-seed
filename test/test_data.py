import ast
import io
import json
import sys
import threading
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from core import Plugin
from data import SCHEMAS, DataEngine, RecordingError, SchemaError
from kernel import Kernel
from registry import Registry

DATA = Path(__file__).resolve().parents[1] / "data"
TIME = datetime(2026, 1, 2, 3, 4, 5, 6, tzinfo=timezone(timedelta(hours=2)))
TRADE = {"symbol": "ABC", "price": Decimal("0.10000000000000000001"), "quantity": Decimal("3.00")}
QUOTE = {
    "symbol": "ABC",
    "bid_price": Decimal("1.1"),
    "bid_quantity": Decimal("2"),
    "ask_price": Decimal("1.2"),
    "ask_quantity": Decimal("1E+3"),
}


def submit(engine, type="trade", source="feed", time=TIME, data=TRADE):
    engine.submit(type, source, time, data)


def subscribed(engine):
    received = []
    engine.subscribe(received.append)
    return received


def recorded(count=3):
    record = io.StringIO()
    engine = DataEngine(record)
    for _ in range(count):
        submit(engine)
    return record.getvalue().splitlines(keepends=True)


def exact(events):
    """What `==` overlooks: the offset of a time and the digits of a `Decimal`."""
    return [(event.time.isoformat(), {name: repr(value) for name, value in event.data.items()}) for event in events]


class SchemaTests(unittest.TestCase):
    def test_the_declared_types_and_fields(self):
        self.assertEqual(
            {kind: dict(fields) for kind, fields in SCHEMAS.items()},
            {
                "trade": {name: type(value) for name, value in TRADE.items()},
                "quote": {name: type(value) for name, value in QUOTE.items()},
                "order_accepted": {"order_id": str},
                "order_filled": {
                    "order_id": str,
                    "fill_id": str,
                    "symbol": str,
                    "side": str,
                    "price": Decimal,
                    "quantity": Decimal,
                    "currency": str,
                },
                "order_fee": {
                    "order_id": str,
                    "fill_id": str,
                    "fee_id": str,
                    "amount": Decimal,
                    "currency": str,
                },
                "order_rejected": {"order_id": str, "reason": str},
                "account_position": {"snapshot_id": str, "symbol": str, "quantity": Decimal},
                "account_balance": {"snapshot_id": str, "currency": str, "amount": Decimal},
                "account_exposure": {"snapshot_id": str, "symbol": str, "amount": Decimal},
                "account_pnl": {"snapshot_id": str, "currency": str, "realized": Decimal, "unrealized": Decimal},
                "account_snapshot": {"snapshot_id": str, "figures": Decimal},
            },
        )

    def test_invalid_input_is_refused_by_name_and_leaves_no_trace(self):
        without_price = {name: value for name, value in TRADE.items() if name != "price"}
        cases = [
            ({"type": "candle"}, "type"),
            ({"type": ["trade"]}, "type"),
            ({"source": ""}, "source"),
            ({"source": 1}, "source"),
            ({"time": "2026-01-02"}, "time"),
            ({"time": datetime(2026, 1, 2)}, "time"),
            ({"data": None}, "data"),
            ({"data": without_price}, "price"),
            ({"data": {**TRADE, "venue": "x"}}, "venue"),
            ({"data": {**TRADE, "price": 1.5}}, "price"),
            ({"data": {**TRADE, "quantity": 3}}, "quantity"),
            ({"data": {**TRADE, "symbol": Decimal(1)}}, "symbol"),
            ({"data": {**TRADE, "price": Decimal("NaN")}}, "price"),
            ({"data": {**TRADE, "price": Decimal("sNaN")}}, "price"),
            ({"data": {**TRADE, "quantity": Decimal("-Infinity")}}, "quantity"),
        ]
        record = io.StringIO()
        engine = DataEngine(record)
        received = subscribed(engine)
        submit(engine)
        before = record.getvalue()
        for change, field in cases:
            with self.subTest(change=change):
                kind = change.get("type", "trade")
                with self.assertRaises(SchemaError) as caught:
                    submit(engine, **change)
                self.assertEqual((caught.exception.event_type, caught.exception.field), (kind, field))
                self.assertIn(f"event type {kind!r}, field {field!r}", str(caught.exception))
        self.assertEqual(len(received), 1)
        self.assertEqual(record.getvalue(), before)
        submit(engine)
        self.assertEqual([event.sequence for event in received], [1, 2])


    def test_a_fill_without_a_currency_and_an_incomplete_fee_are_refused(self):
        fill = {"order_id": "o", "fill_id": "f", "symbol": "ABC", "side": "buy",
                "price": Decimal(1), "quantity": Decimal(1), "currency": "EUR"}
        fee = {"order_id": "o", "fill_id": "f", "fee_id": "x", "amount": Decimal(1), "currency": "EUR"}
        engine = DataEngine()
        received = subscribed(engine)
        for kind, data, missing in [("order_filled", fill, ["currency"]), ("order_fee", fee, list(fee))]:
            for field in missing:
                with self.subTest(kind=kind, field=field):
                    with self.assertRaises(SchemaError) as caught:
                        submit(engine, kind, data={k: v for k, v in data.items() if k != field})
                    self.assertEqual(caught.exception.field, field)
        self.assertEqual(received, [])


class DeliveryTests(unittest.TestCase):
    def test_all_subscribers_get_the_same_order_when_one_raises_and_one_submits(self):
        engine = DataEngine()
        calls = []

        def raises(event):
            calls.append(("raises", event.sequence))
            raise RuntimeError("broken")

        def submits(event):
            calls.append(("submits", event.sequence))
            if event.sequence == 1:
                submit(engine, "quote", data=QUOTE)

        def last(event):
            calls.append(("last", event.sequence))

        for receive in (raises, submits, last):
            engine.subscribe(receive)
        with self.assertLogs("data.engine", "ERROR") as logs:
            submit(engine)
        self.assertEqual(len(logs.records), 2)
        self.assertEqual(calls, [(name, number) for number in (1, 2) for name in ("raises", "submits", "last")])

    def test_a_subscriber_added_during_delivery_starts_with_the_next_event(self):
        engine = DataEngine()
        late = []
        engine.subscribe(lambda event: event.sequence == 1 and engine.subscribe(late.append))
        submit(engine)
        submit(engine)
        self.assertEqual([event.sequence for event in late], [2])

    def test_another_thread_waits_for_the_delivery_in_progress(self):
        engine = DataEngine()
        other = threading.Thread(target=submit, args=(engine,))
        waited = []

        def receive(event):
            if event.sequence == 1:
                other.start()
                other.join(0.1)
                waited.append(other.is_alive())

        engine.subscribe(receive)
        received = subscribed(engine)
        submit(engine)
        other.join()
        self.assertEqual(waited, [True])
        self.assertEqual([event.sequence for event in received], [1, 2])

    def test_a_failed_write_uses_no_number(self):
        class Full(io.StringIO):
            full = True

            def write(self, text):
                if self.full:
                    raise OSError("disk full")
                return super().write(text)

        record = Full()
        engine = DataEngine(record)
        received = subscribed(engine)
        with self.assertRaises(OSError):
            submit(engine)
        record.full = False
        submit(engine)
        self.assertEqual([event.sequence for event in received], [1])

    def test_the_kernel_start_makes_the_engine_reachable(self):
        found = {}

        class Reader(Plugin):
            name = "reader"

            def start(self, context):
                found.update(sink=context.read("data", "sink"), stream=context.read("data", "stream"))

            def stop(self):
                pass

        engine = DataEngine()
        kernel = Kernel(Registry())
        kernel.add(engine)
        kernel.add(Reader())
        kernel.start()
        kernel.stop()
        self.assertEqual(found, {"sink": engine, "stream": engine})


class ReplayTests(unittest.TestCase):
    def test_a_replay_gives_the_same_events_even_with_a_submitting_subscriber(self):
        def run(feed):
            record = io.StringIO()
            engine = DataEngine(record)

            def derive(event):
                if event.type == "trade":
                    submit(engine, "quote", "derived", data=QUOTE)

            engine.subscribe(derive)
            received = subscribed(engine)
            feed(engine)
            return engine, received, record.getvalue()

        def live(engine):
            # The repeated hour when summer time ends, and text outside ASCII.
            fold = datetime(2026, 10, 25, 2, 30, fold=1, tzinfo=ZoneInfo("Europe/Berlin"))
            submit(engine, time=fold)
            submit(engine, data={**TRADE, "symbol": "\u00c4\u20ac"})

        _, first, record = run(live)
        engine, second, rerecord = run(lambda engine: engine.replay(io.StringIO(record)))
        self.assertEqual(second, first)
        self.assertEqual(exact(second), exact(first))
        self.assertEqual([event.sequence for event in second], [1, 2, 3, 4])
        self.assertEqual(second[0].time.utcoffset(), timedelta(hours=1))
        self.assertEqual(rerecord, record)
        submit(engine)
        self.assertEqual([event.sequence for event in second[4:]], [5, 6])

    def assert_refused(self, lines, number, problem):
        engine = DataEngine()
        received = subscribed(engine)
        with self.assertRaisesRegex(RecordingError, f"line {number}: .*{problem}") as caught:
            engine.replay(io.StringIO("".join(lines)))
        self.assertEqual(caught.exception.line, number)
        self.assertEqual([event.sequence for event in received], list(range(1, number)))

    def test_a_sequence_gap_is_refused_with_its_line(self):
        first, second, third = recorded()
        self.assert_refused([first, third], 2, "expected 2, found 3")
        self.assert_refused([first, first], 2, "expected 2, found 1")
        self.assert_refused([second], 1, "expected 1, found 2")

    def test_a_damaged_line_is_refused_with_its_line(self):
        first, second, third = recorded()
        good = json.loads(second)
        damaged = {
            "cut short": (second[:20], ""),
            "blank": ("", ""),
            "undecodable bytes": (second.replace("ABC", "A\ufffdC"), "not ASCII"),
            "not an object": ("[1]", "damaged"),
            "no time": (json.dumps({k: v for k, v in good.items() if k != "time"}), "damaged"),
            "text sequence": (json.dumps({**good, "sequence": "2"}), "sequence"),
            "bad time": (json.dumps({**good, "time": "yesterday"}), "yesterday"),
            "unknown type": (json.dumps({**good, "type": "candle"}), "'candle'"),
            "bad price": (json.dumps({**good, "data": {**good["data"], "price": "x"}}), "'price'"),
            "number price": (json.dumps({**good, "data": {**good["data"], "price": 1.5}}), "'price'"),
        }
        for case, (line, problem) in damaged.items():
            with self.subTest(case):
                self.assert_refused([first, line.rstrip("\n") + "\n", third], 2, problem)


class ImportTests(unittest.TestCase):
    def test_data_imports_only_the_standard_library_and_core(self):
        allowed = sys.stdlib_module_names | {"core", "data"}
        for path in DATA.rglob("*.py"):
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
