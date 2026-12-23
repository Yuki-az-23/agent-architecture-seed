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

from core import Clock, Plugin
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
REQUEST = {
    "adapter": "example",
    "order_id": "o",
    "symbol": "ABC",
    "side": "buy",
    "quantity": Decimal("3.00"),
    "limit_price": Decimal("1.10"),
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


def causes(record):
    return [json.loads(line)["cause"] for line in record.getvalue().splitlines()]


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
                "order_requested": {name: type(value) for name, value in REQUEST.items()},
                "order_approved": {"order_id": str},
                "order_refused": {"order_id": str, "reason": str},
                "order_not_sent": {"order_id": str, "reason": str},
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

    def test_an_order_request_may_leave_out_only_its_limit_price(self):
        engine = DataEngine()
        received = subscribed(engine)
        cases = [({k: v for k, v in REQUEST.items() if k != field}, field) for field in REQUEST if field != "limit_price"]
        cases += [({**REQUEST, "limit_price": value}, "limit_price") for value in (None, "1.10", Decimal("NaN"))]
        for data, field in cases:
            with self.subTest(data=data):
                with self.assertRaises(SchemaError) as caught:
                    submit(engine, "order_requested", data=data)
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

    def test_the_cause_is_the_event_during_whose_delivery_another_was_submitted(self):
        record = io.StringIO()
        engine = DataEngine(record)

        def derive(event):
            if event.sequence == 1:
                submit(engine)
                submit(engine)
            elif event.sequence == 3:
                submit(engine)

        engine.subscribe(derive)
        submit(engine)
        submit(engine)
        self.assertEqual(causes(record), [None, 1, 1, 3, None])

    def test_another_thread_waits_for_the_delivery_in_progress(self):
        record = io.StringIO()
        engine = DataEngine(record)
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
        self.assertEqual(causes(record), [None, None])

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

    def test_order_requests_with_and_without_a_limit_price_survive_a_replay(self):
        without = {name: value for name, value in REQUEST.items() if name != "limit_price"}
        record = io.StringIO()
        live, replay = DataEngine(record), DataEngine(replaying=True)
        first, second = subscribed(live), subscribed(replay)
        for data in (REQUEST, without):
            submit(live, "order_requested", data=data)
        replay.replay(io.StringIO(record.getvalue()))
        self.assertEqual([dict(event.data) for event in second], [REQUEST, without])
        self.assertEqual(second, first)
        self.assertEqual(exact(second), exact(first))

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
            "no recorded time": (json.dumps({k: v for k, v in good.items() if k != "recorded"}), "damaged"),
            "number as recorded time": (json.dumps({**good, "recorded": 1}), "recorded"),
            "bad recorded time": (json.dumps({**good, "recorded": "yesterday"}), "yesterday"),
            "zoneless recorded time": (json.dumps({**good, "recorded": "2026-05-01T12:00:00"}), "not in UTC"),
            "earlier recorded time": (json.dumps({**good, "recorded": "1971-01-01T00:00:00+00:00"}), "earlier"),
            "no cause": (json.dumps({k: v for k, v in good.items() if k != "cause"}), "damaged"),
            **{f"cause {cause!r}": (json.dumps({**good, "cause": cause}), "not an earlier event")
               for cause in (2, 3, 0, -1, True, 1.0, "1")},
            "number price": (json.dumps({**good, "data": {**good["data"], "price": 1.5}}), "'price'"),
        }
        for case, (line, problem) in damaged.items():
            with self.subTest(case):
                self.assert_refused([first, line.rstrip("\n") + "\n", third], 2, problem)


START = datetime(2026, 5, 1, 12, tzinfo=timezone.utc)
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class Source:
    """A source of live time that a test sets. It counts how often it is read."""

    def __init__(self, time=START):
        self.time, self.reads = time, 0

    def __call__(self):
        self.reads += 1
        return self.time


def ticking():
    times = (START + timedelta(seconds=number) for number in range(100))
    return lambda: next(times)


class ClockTests(unittest.TestCase):
    def run_noting(self, engine, feed):
        """Note `now()` at the start and end of each delivery, and submit during the first."""
        noted = []

        def note(event):
            before = engine.now()
            if event.sequence == 1:
                submit(engine, "quote", "derived", data=QUOTE)
            noted.append((event.sequence, before, engine.now()))

        engine.subscribe(note)
        feed(engine)
        return noted

    def live_run(self):
        def feed(engine):
            submit(engine)
            submit(engine)

        record = io.StringIO()
        noted = self.run_noting(DataEngine(record, ticking()), feed)
        return noted, record.getvalue()

    def test_now_is_the_same_live_and_in_a_replay_also_for_a_submission_during_a_delivery(self):
        live, record = self.live_run()
        times = [START + timedelta(seconds=number) for number in range(3)]
        self.assertEqual(live, [(number, time, time) for number, time in enumerate(times, start=1)])
        self.assertEqual([json.loads(line)["recorded"] for line in record.splitlines()], [t.isoformat() for t in times])
        for replaying in (False, True):
            with self.subTest(replaying=replaying):
                engine = DataEngine(live_time=Source(EPOCH), replaying=replaying)
                replayed = self.run_noting(engine, lambda engine: engine.replay(io.StringIO(record)))
                self.assertEqual(replayed, live)
                self.assertEqual(engine.now(), times[-1])

    def test_a_replay_never_reads_the_source_of_live_time(self):
        _, record = self.live_run()
        source = Source()
        engine = DataEngine(live_time=source, replaying=True)
        received = subscribed(engine)
        self.assertEqual(engine.now(), EPOCH)
        submit(engine)  # as a module might from `start`
        engine.subscribe(lambda event: (engine.now(), submit(engine)))
        engine.replay(io.StringIO(record))
        submit(engine)
        engine.now()
        self.assertEqual(source.reads, 0)
        self.assertEqual([event.sequence for event in received], [1, 2, 3])

    def test_a_default_engine_stays_in_the_replay_after_replay_returns(self):
        _, record = self.live_run()
        source = Source(START + timedelta(hours=1))
        engine = DataEngine(live_time=source)
        engine.replay(io.StringIO(record))
        self.assertEqual(engine.now(), START + timedelta(seconds=2))
        self.assertEqual(source.reads, 0)

    def test_now_does_not_pass_an_event_left_waiting_by_an_interrupted_delivery(self):
        source = Source()
        engine = DataEngine(live_time=source)
        noted = []
        waiting, last = START + timedelta(seconds=1), START + timedelta(seconds=2)

        def interrupt(event):
            noted.append(engine.now())
            if event.sequence == 1:
                for time in (waiting, last):
                    source.time = time
                    submit(engine)
                raise KeyboardInterrupt

        engine.subscribe(interrupt)
        with self.assertRaises(KeyboardInterrupt):
            submit(engine)
        source.time = later = START + timedelta(hours=1)
        noted.append(engine.now())
        submit(engine)
        noted.append(engine.now())
        self.assertEqual(noted, [START, waiting, waiting, last, later, later])

    def test_a_replay_shows_the_time_to_the_microsecond(self):
        record, exact = io.StringIO(), START + timedelta(microseconds=1)
        submit(DataEngine(record, Source(exact)))
        engine = DataEngine(replaying=True)
        engine.replay(io.StringIO(record.getvalue()))
        self.assertEqual(engine.now(), exact)

    def test_a_default_engine_is_live_again_once_it_accepts_an_event(self):
        _, record = self.live_run()
        later = START + timedelta(hours=1)
        engine = DataEngine(live_time=Source(later))
        engine.replay(io.StringIO(record))
        submit(engine)
        self.assertEqual(engine.now(), later)

    def test_recording_a_replay_gives_the_same_lines(self):
        _, record = self.live_run()
        again = io.StringIO()
        DataEngine(again, replaying=True).replay(io.StringIO(record))
        self.assertEqual(again.getvalue(), record)

    def test_each_accepted_event_reads_the_source_once(self):
        source = Source()
        engine = DataEngine(live_time=source)
        submit(engine)
        with self.assertRaises(SchemaError):
            submit(engine, "candle")
        self.assertEqual(source.reads, 1)

    def test_between_deliveries_now_is_the_live_time_in_utc_and_never_goes_backwards(self):
        source = Source(START.astimezone(timezone(timedelta(hours=2))))
        record = io.StringIO()
        engine = DataEngine(record, source)
        self.assertEqual((engine.now(), engine.now().tzinfo), (START, timezone.utc))
        later = START + timedelta(hours=1)
        source.time = later
        self.assertEqual(engine.now(), later)
        source.time = START
        self.assertEqual(engine.now(), later)
        submit(engine)
        self.assertEqual(json.loads(record.getvalue())["recorded"], later.isoformat())
        source.time = START + timedelta(hours=2)
        self.assertEqual(engine.now(), START + timedelta(hours=2))

    def test_live_after_a_replay_does_not_go_back_behind_the_recording(self):
        _, record = self.live_run()
        engine = DataEngine(live_time=Source(EPOCH))
        engine.replay(io.StringIO(record))
        submit(engine)
        self.assertEqual(engine.now(), START + timedelta(seconds=2))

    def test_the_default_source_is_the_present_time(self):
        before = datetime.now(timezone.utc)
        now = DataEngine().now()
        self.assertTrue(before <= now <= datetime.now(timezone.utc))

    def test_the_kernel_start_publishes_the_clock(self):
        found = []

        class Reader(Plugin):
            name = "reader"

            def start(self, context):
                found.append(context.read("data", "clock"))

            def stop(self):
                pass

        engine = DataEngine()
        kernel = Kernel(Registry())
        kernel.add(engine)
        kernel.add(Reader())
        kernel.start()
        kernel.stop()
        self.assertIsInstance(found[0], Clock)
        self.assertIs(found[0], engine)


def system_time_reads(source):
    """The lines of `source` that import `time` or take `now`, `utcnow` or `today` from `datetime`."""
    tree = ast.parse(source)
    names, found = set(), []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [node.lineno for alias in node.names if alias.name == "time"]
            names.update(alias.asname or alias.name for alias in node.names if alias.name == "datetime")
        elif isinstance(node, ast.ImportFrom):
            if node.module == "time":
                found.append(node.lineno)
            elif node.module == "datetime":
                names.update(a.asname or a.name for a in node.names if a.name in ("datetime", "date"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in ("now", "utcnow", "today"):
            owner = node.value
            while isinstance(owner, ast.Attribute):
                owner = owner.value
            if isinstance(owner, ast.Name) and owner.id in names:
                found.append(node.lineno)
    return found


class SystemTimeTests(unittest.TestCase):
    def test_the_search_finds_a_direct_read(self):
        for source in (
            "import time",
            "from time import monotonic",
            "import datetime\ndatetime.datetime.now()",
            "from datetime import date as d\nd.today()",
            "from datetime import datetime\nnow = datetime.utcnow",
        ):
            with self.subTest(source):
                self.assertEqual(len(system_time_reads(source)), 1)
        self.assertEqual(system_time_reads("clock.now()"), [])

    def test_only_the_default_live_source_reads_the_system_time(self):
        found = []
        for folder in ("core", "kernel", "registry", "execution", "portfolio", "adapters", "plugins", "data"):
            for path in (DATA.parent / folder).rglob("*.py"):
                source = path.read_text(encoding="utf-8")
                for number in system_time_reads(source):
                    line = source.split("\n")[number - 1].strip()
                    found.append((path.relative_to(DATA.parent).as_posix(), line))
        self.assertEqual(found, [("data/engine.py", "return datetime.now(timezone.utc)")])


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
