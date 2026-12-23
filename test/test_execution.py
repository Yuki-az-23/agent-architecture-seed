import ast
import io
import json
import sys
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from core import Adapter, OrderRequest, OrderSink, Side
from data import DataEngine
from execution import ExecutionEngine, Order, OrderError, OrderState, allowed_symbols, max_quantity
from kernel import Kernel
from registry import Registry

EXECUTION = Path(__file__).resolve().parents[1] / "execution"

S = OrderState

MOVES = {
    "approve": lambda order: order.approve(),
    "send": lambda order: order.send(),
    "accept": lambda order: order.accept(),
    "fill": lambda order: order.fill(Decimal("4")),
    "reject": lambda order: order.reject("no funds"),
}

# The moves that bring a new order of 10 into each state.
PATHS = {
    S.CREATED: [],
    S.APPROVED: ["approve"],
    S.SENT: ["approve", "send"],
    S.ACCEPTED: ["approve", "send", "accept"],
    S.PARTIALLY_FILLED: ["approve", "send", "fill"],
    S.FILLED: ["approve", "send", "fill", "fill rest"],
    S.REJECTED: ["approve", "send", "fill", "reject"],
}

# Written out again instead of imported, so that a changed table fails here.
ALLOWED = {
    (S.CREATED, "approve"): S.APPROVED,
    (S.CREATED, "reject"): S.REJECTED,
    (S.APPROVED, "send"): S.SENT,
    (S.APPROVED, "reject"): S.REJECTED,
    (S.SENT, "accept"): S.ACCEPTED,
    (S.SENT, "fill"): S.PARTIALLY_FILLED,
    (S.SENT, "reject"): S.REJECTED,
    (S.ACCEPTED, "fill"): S.PARTIALLY_FILLED,
    (S.ACCEPTED, "reject"): S.REJECTED,
    (S.PARTIALLY_FILLED, "fill"): S.PARTIALLY_FILLED,
    (S.PARTIALLY_FILLED, "reject"): S.REJECTED,
}


def order_in(state):
    order = Order("order-7", Decimal("10"))
    for move in PATHS[state]:
        if move == "fill rest":
            order.fill(order.remaining)
        else:
            MOVES[move](order)
    return order


def snapshot(order):
    return order.id, order.quantity, order.state, order.filled, order.remaining, order.rejection_reason


class OrderTests(unittest.TestCase):
    def assert_refused(self, order, move, call):
        before = snapshot(order)
        with self.assertRaises(OrderError) as caught:
            call(order)
        self.assertEqual(snapshot(order), before)
        self.assertIn(f"can't {move} order 'order-7' while it is {order.state.value}:", str(caught.exception))

    def test_every_combination_of_state_and_move(self):
        for state in OrderState:
            for move, call in MOVES.items():
                with self.subTest(state=state, move=move):
                    order = order_in(state)
                    self.assertIs(order.state, state)
                    if (state, move) in ALLOWED:
                        call(order)
                        self.assertIs(order.state, ALLOWED[state, move])
                    else:
                        self.assert_refused(order, move, call)

    def test_filled_and_rejected_orders_accept_no_further_move(self):
        for state in (S.FILLED, S.REJECTED):
            for move, call in MOVES.items():
                with self.subTest(state=state, move=move):
                    self.assert_refused(order_in(state), move, call)

    def test_an_exact_fill_completes_the_order_from_every_state_that_allows_fills(self):
        for state in (S.SENT, S.ACCEPTED, S.PARTIALLY_FILLED):
            with self.subTest(state=state):
                order = order_in(state)
                order.fill(order.remaining)
                self.assertIs(order.state, S.FILLED)
                self.assertEqual((order.filled, order.remaining), (Decimal("10"), Decimal("0")))

    def test_partial_fills_add_up_to_filled(self):
        order = Order("order-7", Decimal("0.3"))
        order.approve()
        order.send()
        for filled, remaining, state in (
            ("0.1", "0.2", S.PARTIALLY_FILLED),
            ("0.2", "0.1", S.PARTIALLY_FILLED),
            ("0.3", "0", S.FILLED),
        ):
            order.fill(Decimal("0.1"))
            self.assertEqual((order.filled, order.remaining), (Decimal(filled), Decimal(remaining)))
            self.assertIs(order.state, state)

    def test_an_invalid_fill_is_refused_and_changes_nothing(self):
        invalid = [Decimal(text) for text in ("0", "-1", "NaN", "sNaN", "Infinity", "-Infinity", "10.01")]
        for state in (S.SENT, S.ACCEPTED, S.PARTIALLY_FILLED):
            for quantity in [*invalid, 1.0]:
                with self.subTest(state=state, quantity=repr(quantity)):
                    self.assert_refused(order_in(state), "fill", lambda order: order.fill(quantity))

    def test_a_fill_above_the_remaining_but_below_the_total_quantity_is_refused(self):
        self.assert_refused(order_in(S.PARTIALLY_FILLED), "fill", lambda order: order.fill(Decimal("6.01")))

    def test_fills_are_never_rounded(self):
        total = Decimal("1E+30")
        order = Order("order-7", total)
        order.approve()
        order.send()
        order.fill(Decimal("1E-10"))
        self.assertLess(order.remaining, total)
        self.assert_refused(order, "fill", lambda order: order.fill(total))
        self.assert_refused(order, "fill", lambda order: order.fill(Decimal("1E-2000")))
        order.fill(order.remaining)
        self.assertIs(order.state, S.FILLED)
        self.assertEqual(order.filled, total)

    def test_a_rejection_keeps_its_reason_and_the_filled_quantity(self):
        order = order_in(S.PARTIALLY_FILLED)
        self.assertIsNone(order.rejection_reason)
        order.reject("market closed")
        self.assertIs(order.state, S.REJECTED)
        self.assertEqual(order.rejection_reason, "market closed")
        self.assertEqual((order.filled, order.remaining), (Decimal("4"), Decimal("6")))

    def test_an_order_needs_a_positive_finite_quantity(self):
        for quantity in (Decimal("0"), Decimal("-1"), Decimal("NaN"), Decimal("Infinity"), 1.0):
            with self.subTest(quantity=repr(quantity)), self.assertRaisesRegex(ValueError, "order-7"):
                Order("order-7", quantity)


class FakeAdapter(Adapter, OrderSink):
    """Keeps what it is sent. A test replaces `during_send` to act during the hand-over."""

    name = "fake"

    def __init__(self):
        self.sent = []
        self.during_send = lambda order: None

    def start(self, context):
        self._sink = context.read("data", "sink")
        context.publish("orders", self)

    def stop(self):
        pass

    def send(self, order):
        self.sent.append(order)
        self.during_send(order)

    def report(self, type, order_id, **data):
        self._sink.submit(type, self.name, datetime(2026, 1, 2, tzinfo=timezone.utc), {"order_id": order_id, **data})

    def accept(self, order_id):
        self.report("order_accepted", order_id)

    def fill(self, order_id, fill_id, quantity):
        self.report(
            "order_filled",
            order_id,
            fill_id=fill_id,
            symbol="ABC",
            side="buy",
            price=Decimal("1.5"),
            quantity=Decimal(quantity),
            currency="USD",
        )

    def reject(self, order_id):
        self.report("order_rejected", order_id, reason="no funds")


def request(id="a", quantity="10"):
    return OrderRequest(id, "ABC", Side.BUY, Decimal(quantity))


TIME = datetime(2026, 5, 1, 12, tzinfo=timezone.utc)
TRADE = {"symbol": "ABC", "price": Decimal("1"), "quantity": Decimal("1")}
REQUEST = {"adapter": "fake", "order_id": "a", "symbol": "ABC", "side": "buy", "quantity": Decimal("10")}


class EngineTests(unittest.TestCase):
    def run_engine(self, *checks, data=None):
        """Start a new engine and a fake adapter. `self.data` is the data engine they run with."""
        engine, adapter = ExecutionEngine(checks), FakeAdapter()
        self.data = data or DataEngine()
        kernel = Kernel(Registry())
        for module in (self.data, engine, adapter):
            kernel.add(module)
        kernel.start()
        self.addCleanup(kernel.stop)
        return engine, adapter

    def sent_order(self):
        engine, adapter = self.run_engine()
        engine.place("fake", request())
        self.assert_order(engine, "a", S.SENT)
        return engine, adapter

    def assert_order(self, engine, id, state, filled="0", reason=None):
        order = engine.order(id)
        self.assertEqual((order.state, order.filled, order.rejection_reason), (state, Decimal(filled), reason))

    def test_requests_are_handled_during_their_events_and_results_come_afterwards(self):
        engine, adapter = self.run_engine()
        log = []

        def during_send(order):
            log.append(("send", order.id, engine.order(order.id).state))
            adapter.accept(order.id)

        def receive(event):  # after the engine
            if event.type == "trade":
                for id in "cab":
                    engine.place("fake", request(id))
                    with self.assertRaises(KeyError):  # only the event creates the order
                        engine.order(id)
                self.assertEqual(adapter.sent, [])
            else:
                id = event.data["order_id"]
                log.append((event.type, id, engine.order(id).state))

        adapter.during_send = during_send
        self.data.subscribe(receive)
        with self.assertNoLogs(level="WARNING"):
            self.data.submit("trade", "fake", TIME, TRADE)
        expected = []
        for id in "cab":
            expected += [("send", id, S.CREATED), ("order_requested", id, S.CREATED)]
        for id in "cab":  # only the delivered decision changes the order
            expected += [("order_approved", id, S.SENT), ("order_accepted", id, S.ACCEPTED)]
        self.assertEqual(log, expected)

    def test_place_submits_every_field_with_the_time_of_the_clock(self):
        engine, adapter = self.run_engine(data=DataEngine(live_time=lambda: TIME))
        events = []
        self.data.subscribe(events.append)
        limited = OrderRequest("b", "XYZ", Side.SELL, Decimal("2"), Decimal("1.5"))
        engine.place("fake", request())
        engine.place("fake", limited)
        events = [event for event in events if event.type != "order_approved"]
        self.assertEqual([(event.type, event.source, event.time) for event in events],
                         [("order_requested", "execution", TIME)] * 2)
        self.assertEqual([dict(event.data) for event in events], [REQUEST, {
            "adapter": "fake", "order_id": "b", "symbol": "XYZ", "side": "sell",
            "quantity": Decimal("2"), "limit_price": Decimal("1.5"),
        }])
        self.assertEqual(adapter.sent, [request(), limited])

    def test_a_refused_or_raising_risk_check_rejects_the_order_before_the_hand_over(self):
        def broken(order):
            raise RuntimeError("no prices")

        cases = [
            (max_quantity(Decimal("9.99")), "quantity 10 is above the maximum 9.99"),
            (allowed_symbols({"XYZ"}), "symbol 'ABC' is not allowed"),
            (broken, "no prices"),
        ]
        for check, reason in cases:
            with self.subTest(reason=reason):
                # The check that approves comes first, so every check must be asked.
                engine, adapter = self.run_engine(lambda order: None, check)
                if check is broken:
                    with self.assertLogs("execution.engine", "ERROR"):
                        engine.place("fake", request())
                else:
                    engine.place("fake", request())
                self.assertIs(engine.order("a").state, S.REJECTED)
                self.assertIn(reason, engine.order("a").rejection_reason)
                self.assertEqual(adapter.sent, [])

    def test_an_order_within_the_limits_is_sent(self):
        engine, adapter = self.run_engine(max_quantity(Decimal("10")), allowed_symbols({"ABC"}))
        engine.place("fake", request())
        self.assertEqual(adapter.sent, [request()])
        self.assert_order(engine, "a", S.SENT)

    def test_place_refuses_invalid_input_and_submits_nothing(self):
        engine, adapter = self.sent_order()
        events = []
        self.data.subscribe(events.append)
        for invalid, problem in (
            (request(quantity="5"), "'a' was used before"),
            (request("b", "0"), "'b'"),
            (OrderRequest("b", "ABC", "buy", Decimal("1")), "'b': the side"),
            (OrderRequest("b", "ABC", Side.BUY, Decimal("1"), Decimal("NaN")), "limit_price"),
        ):
            with self.subTest(problem=problem), self.assertRaisesRegex(ValueError, problem):
                engine.place("fake", invalid)
        self.assertEqual((events, adapter.sent), ([], [request()]))
        self.assertEqual(engine.order("a").quantity, Decimal("10"))

    def test_an_invalid_request_event_changes_nothing_and_does_not_stop_later_ones(self):
        engine, adapter = self.sent_order()
        before = engine.order("a")
        events = []
        self.data.subscribe(events.append)
        for change in (
            {"quantity": Decimal("5")},  # the id is used
            {"order_id": "b", "side": "hold"},
            {"order_id": "b", "quantity": Decimal("0")},
            {"order_id": "b", "quantity": Decimal("-1")},
        ):
            with self.subTest(change=change):
                with self.assertLogs(level="WARNING") as logs:
                    self.data.submit("order_requested", "plugin", TIME, {**REQUEST, **change})
                # The data engine would log a subscriber that raises.
                self.assertEqual([log.name for log in logs.records], ["execution.engine"])
                self.assertEqual((engine.order("a"), adapter.sent), (before, [request()]))
                with self.assertRaises(KeyError):
                    engine.order("b")
        self.assertEqual({event.type for event in events}, {"order_requested"})  # no decision
        self.data.submit("order_requested", "plugin", TIME, {**REQUEST, "order_id": "b"})
        self.assertEqual(adapter.sent, [request(), request("b")])
        self.assert_order(engine, "b", S.SENT)

    def test_a_name_that_takes_no_orders_rejects_the_order(self):
        engine, _ = self.run_engine()
        for id, name in (("a", "missing"), ("b", "data")):
            engine.place(name, request(id))
            self.assertIs(engine.order(id).state, S.REJECTED)
            self.assertIn(repr(name), engine.order(id).rejection_reason)

    def test_the_approval_is_recorded_before_the_hand_over(self):
        record, at_send = io.StringIO(), []
        engine, adapter = self.run_engine(data=DataEngine(record))
        adapter.during_send = lambda order: at_send.append(json.loads(record.getvalue().splitlines()[-1]))
        engine.place("fake", request())
        self.assertEqual([(line["type"], line["data"]) for line in at_send], [("order_approved", {"order_id": "a"})])

    def test_an_order_whose_decision_can_not_be_recorded_is_never_sent_and_stays_undecided(self):
        class Full(io.StringIO):
            full = True

            def write(self, text):
                if self.full and "order_requested" not in text:
                    raise OSError("disk full")
                return super().write(text)

        for quantity, decision in (("10", "order_approved"), ("11", "order_refused")):
            with self.subTest(decision):
                record = Full()
                engine, adapter = self.run_engine(max_quantity(Decimal("10")), data=DataEngine(record))
                with self.assertLogs(level="ERROR") as logs:
                    engine.place("fake", request(quantity=quantity))
                # The data engine would log a subscriber that raises.
                self.assertEqual([log.name for log in logs.records], ["execution.engine"])
                self.assertIn(decision, logs.output[0])
                self.assert_order(engine, "a", S.CREATED)
                record.full = False
                engine.place("fake", request("b"))
                with self.assertLogs("execution.engine", "WARNING"):  # a result for an order that was never sent
                    adapter.reject("a")
                self.assertEqual(adapter.sent, [request("b")])
                self.assert_order(engine, "a", S.CREATED)

    def test_only_the_first_decision_about_an_order_counts(self):
        engine, _ = self.sent_order()
        with self.assertLogs("execution.engine", "WARNING"):
            self.data.submit("order_refused", "execution", TIME, {"order_id": "a", "reason": "late"})
        self.assert_order(engine, "a", S.SENT)

    def test_in_a_replay_the_recorded_decision_counts_when_a_check_now_answers_differently(self):
        strict = max_quantity(Decimal("1"))
        for live_checks, checks, state in (([], [strict], S.SENT), ([strict], [], S.REJECTED)):
            with self.subTest(state=state):
                record = io.StringIO()
                live, _ = self.run_engine(*live_checks, data=DataEngine(record))
                live.place("fake", request())
                self.assertIs(live.order("a").state, state)
                rebuilt, _ = self.run_engine(*checks, data=DataEngine(replaying=True))
                self.data.replay(io.StringIO(record.getvalue()))
                self.assertEqual(rebuilt.order("a"), live.order("a"))

    def test_an_engine_that_is_not_started_takes_no_orders(self):
        with self.assertRaisesRegex(RuntimeError, "not started"):
            ExecutionEngine([]).place("fake", request())
        engine, adapter = self.run_engine()
        engine.stop()
        with self.assertRaisesRegex(RuntimeError, "not started"):
            engine.place("fake", request())
        with self.assertLogs("execution.engine", "WARNING"):
            self.data.submit("order_requested", "plugin", TIME, REQUEST)
        self.assertEqual(adapter.sent, [])
        with self.assertRaises(KeyError):
            engine.order("a")

    def test_partial_fills_after_the_hand_over_fill_the_order(self):
        engine, adapter = self.sent_order()
        adapter.accept("a")
        self.assert_order(engine, "a", S.ACCEPTED)
        adapter.fill("a", "1", "4")
        self.assert_order(engine, "a", S.PARTIALLY_FILLED, "4")
        adapter.fill("a", "2", "6")
        self.assert_order(engine, "a", S.FILLED, "10")

    def test_a_provider_rejection_after_the_hand_over(self):
        engine, adapter = self.sent_order()
        adapter.reject("a")
        self.assert_order(engine, "a", S.REJECTED, reason="no funds")

    def test_results_that_arrive_during_the_hand_over(self):
        engine, adapter = self.run_engine()

        def during_send(order):
            if order.id == "b":
                return adapter.reject("b")
            adapter.accept("a")
            adapter.fill("a", "1", "4")
            adapter.fill("a", "2", "6")

        adapter.during_send = during_send
        for id in "ab":
            engine.place("fake", request(id))
        self.assert_order(engine, "a", S.FILLED, "10")
        self.assert_order(engine, "b", S.REJECTED, reason="no funds")

    def test_a_repeated_fill_id_counts_once_per_order(self):
        engine, adapter = self.sent_order()
        engine.place("fake", request("b"))
        adapter.fill("a", "1", "4")
        adapter.fill("a", "1", "4")
        self.assert_order(engine, "a", S.PARTIALLY_FILLED, "4")
        self.assert_order(engine, "b", S.SENT)
        adapter.fill("b", "1", "10")
        self.assert_order(engine, "b", S.FILLED, "10")
        adapter.fill("a", "2", "6")
        self.assert_order(engine, "a", S.FILLED, "10")

    def test_results_that_do_not_fit_are_logged_and_change_nothing(self):
        engine, adapter = self.run_engine(max_quantity(Decimal("10")))
        engine.place("fake", request())
        adapter.accept("a")
        engine.place("fake", request("unsent", "11"))
        self.assertEqual(adapter.sent, [request()])
        cases = {
            "unknown order": lambda: adapter.fill("x", "1", "4"),
            "second acceptance": lambda: adapter.accept("a"),
            "fill above the quantity": lambda: adapter.fill("a", "1", "11"),
            "rejection of an unsent order": lambda: adapter.reject("unsent"),
        }
        for case, report in cases.items():
            with self.subTest(case):
                before = engine.order("a"), engine.order("unsent")
                with self.assertLogs(level="WARNING") as logs:
                    report()
                # The data engine would log a subscriber that raises.
                self.assertEqual([log.name for log in logs.records], ["execution.engine"])
                self.assertEqual((engine.order("a"), engine.order("unsent")), before)
                with self.assertRaises(KeyError):
                    engine.order("x")
        adapter.fill("a", "1", "10")  # the refused fill did not use up its id
        self.assert_order(engine, "a", S.FILLED, "10")

    def test_an_error_during_the_hand_over_leaves_the_order_open_and_is_not_retried(self):
        # A `KeyError` here must not be taken for a name that takes no orders.
        for error in (ConnectionError("lost"), KeyError("lost")):
            with self.subTest(error=error):
                engine, adapter = self.run_engine()

                def during_send(order):
                    if order.id == "a":
                        raise error

                adapter.during_send = during_send
                with self.assertLogs("execution.engine", "ERROR"):
                    engine.place("fake", request("a"))
                self.assert_order(engine, "a", S.SENT)
                engine.place("fake", request("b"))
                self.assertEqual([order.id for order in adapter.sent], ["a", "b"])
                adapter.fill("a", "1", "10")
                self.assert_order(engine, "a", S.FILLED, "10")

    def test_a_looked_up_order_is_read_only(self):
        engine, adapter = self.sent_order()
        order = engine.order("a")
        with self.assertRaises(AttributeError):
            order.state = S.FILLED
        adapter.accept("a")
        self.assertIs(order.state, S.SENT)

    def test_a_replay_rebuilds_the_orders_with_an_adapter_that_submits_nothing(self):
        def during_send(order):
            if order.id == "rejected":
                return adapter.reject(order.id)
            adapter.accept(order.id)
            adapter.fill(order.id, "1", "4")
            if order.id == "filled":
                adapter.fill(order.id, "2", "6")

        record, check = io.StringIO(), max_quantity(Decimal("10"))
        live, adapter = self.run_engine(check, data=DataEngine(record))
        adapter.during_send = during_send
        for id in ("filled", "partly", "rejected"):
            live.place("fake", request(id))
        live.place("fake", request("refused", "11"))
        self.assert_order(live, "filled", S.FILLED, "10")
        self.assert_order(live, "partly", S.PARTIALLY_FILLED, "4")
        self.assert_order(live, "rejected", S.REJECTED, reason="no funds")
        self.assertIn("above the maximum", live.order("refused").rejection_reason)

        rebuilt, stand_in = self.run_engine(check, data=DataEngine(replaying=True))
        with self.assertNoLogs(level="WARNING"):
            self.data.replay(io.StringIO(record.getvalue()))
        for id in ("filled", "partly", "rejected", "refused"):
            self.assertEqual(rebuilt.order(id), live.order(id))
        self.assertEqual(stand_in.sent, adapter.sent)
        self.assertEqual([order.id for order in stand_in.sent], ["filled", "partly", "rejected"])

    def test_a_subscriber_that_places_an_order_creates_it_once_live_and_once_in_the_replay(self):
        def run(data, feed):
            engine, adapter = self.run_engine(data=data)
            placed, requested = [], []

            def receive(event):
                if event.type == "trade":
                    engine.place("fake", request())
                    placed.append(event.sequence)
                elif event.type == "order_requested":
                    requested.append(event)

            data.subscribe(receive)
            with self.assertNoLogs(level="WARNING"):  # a second request would be logged
                feed(data)
            self.assertEqual(placed, [1])
            self.assertEqual(adapter.sent, [request()])
            self.assert_order(engine, "a", S.SENT)
            return requested

        record = io.StringIO()
        live = run(DataEngine(record), lambda data: data.submit("trade", "fake", TIME, TRADE))
        replayed = run(DataEngine(replaying=True), lambda data: data.replay(io.StringIO(record.getvalue())))
        self.assertEqual([event.sequence for event in live], [2])
        self.assertEqual(replayed, live)


class ImportTests(unittest.TestCase):
    def test_execution_imports_neither_adapters_nor_data(self):
        allowed = sys.stdlib_module_names | {"core", "execution"}
        for path in EXECUTION.rglob("*.py"):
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
