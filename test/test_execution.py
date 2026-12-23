import ast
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


class EngineTests(unittest.TestCase):
    def run_engine(self, *checks):
        engine, adapter = ExecutionEngine(checks), FakeAdapter()
        kernel = Kernel(Registry())
        for module in (DataEngine(), engine, adapter):
            kernel.add(module)
        kernel.start()
        self.addCleanup(kernel.stop)
        return engine, adapter

    def sent_order(self):
        engine, adapter = self.run_engine()
        engine.place("fake", request())
        engine.handle_next()
        self.assert_order(engine, "a", S.SENT)
        return engine, adapter

    def assert_order(self, engine, id, state, filled="0", reason=None):
        order = engine.order(id)
        self.assertEqual((order.state, order.filled, order.rejection_reason), (state, Decimal(filled), reason))

    def test_commands_are_handled_one_per_call_in_the_order_they_were_queued(self):
        engine, adapter = self.run_engine()
        requests = [request(id) for id in "cab"]
        for each in requests:
            engine.place("fake", each)
        self.assertEqual(adapter.sent, [])
        for count in (1, 2, 3):
            self.assertTrue(engine.handle_next())
            self.assertEqual(adapter.sent, requests[:count])
        self.assertFalse(engine.handle_next())
        self.assertEqual(adapter.sent, requests)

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
                engine.place("fake", request())
                if check is broken:
                    with self.assertLogs("execution.engine", "ERROR"):
                        engine.handle_next()
                else:
                    engine.handle_next()
                self.assertIs(engine.order("a").state, S.REJECTED)
                self.assertIn(reason, engine.order("a").rejection_reason)
                self.assertEqual(adapter.sent, [])

    def test_an_order_within_the_limits_is_sent(self):
        engine, adapter = self.run_engine(max_quantity(Decimal("10")), allowed_symbols({"ABC"}))
        engine.place("fake", request())
        engine.handle_next()
        self.assertEqual(adapter.sent, [request()])
        self.assert_order(engine, "a", S.SENT)

    def test_a_duplicate_id_or_invalid_quantity_is_refused_and_not_queued(self):
        engine, adapter = self.run_engine()
        engine.place("fake", request())
        with self.assertRaisesRegex(ValueError, "'a' was used before"):
            engine.place("fake", request(quantity="5"))
        engine.handle_next()
        with self.assertRaisesRegex(ValueError, "'a' was used before"):
            engine.place("fake", request(quantity="5"))
        with self.assertRaisesRegex(ValueError, "'b'"):
            engine.place("fake", request("b", "0"))
        self.assertFalse(engine.handle_next())
        self.assertEqual(adapter.sent, [request()])
        self.assertEqual(engine.order("a").quantity, Decimal("10"))

    def test_a_name_that_takes_no_orders_rejects_the_order(self):
        engine, _ = self.run_engine()
        for id, name in (("a", "missing"), ("b", "data")):
            engine.place(name, request(id))
            engine.handle_next()
            self.assertIs(engine.order(id).state, S.REJECTED)
            self.assertIn(repr(name), engine.order(id).rejection_reason)

    def test_a_command_stays_queued_while_the_engine_is_not_started(self):
        engine = ExecutionEngine([])
        engine.place("fake", request())
        with self.assertRaisesRegex(RuntimeError, "not started"):
            engine.handle_next()
        self.assert_order(engine, "a", S.CREATED)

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
            engine.handle_next()
        self.assert_order(engine, "a", S.FILLED, "10")
        self.assert_order(engine, "b", S.REJECTED, reason="no funds")

    def test_a_repeated_fill_id_counts_once_per_order(self):
        engine, adapter = self.sent_order()
        engine.place("fake", request("b"))
        engine.handle_next()
        adapter.fill("a", "1", "4")
        adapter.fill("a", "1", "4")
        self.assert_order(engine, "a", S.PARTIALLY_FILLED, "4")
        self.assert_order(engine, "b", S.SENT)
        adapter.fill("b", "1", "10")
        self.assert_order(engine, "b", S.FILLED, "10")
        adapter.fill("a", "2", "6")
        self.assert_order(engine, "a", S.FILLED, "10")

    def test_results_that_do_not_fit_are_logged_and_change_nothing(self):
        engine, adapter = self.sent_order()
        adapter.accept("a")
        engine.place("fake", request("queued"))
        cases = {
            "unknown order": lambda: adapter.fill("x", "1", "4"),
            "second acceptance": lambda: adapter.accept("a"),
            "fill above the quantity": lambda: adapter.fill("a", "1", "11"),
            "rejection of an unsent order": lambda: adapter.reject("queued"),
        }
        for case, report in cases.items():
            with self.subTest(case):
                before = engine.order("a"), engine.order("queued")
                with self.assertLogs(level="WARNING") as logs:
                    report()
                # The data engine would log a subscriber that raises.
                self.assertEqual([log.name for log in logs.records], ["execution.engine"])
                self.assertEqual((engine.order("a"), engine.order("queued")), before)
                with self.assertRaises(KeyError):
                    engine.order("x")
        adapter.fill("a", "1", "10")  # the refused fill did not use up its id
        self.assert_order(engine, "a", S.FILLED, "10")
        engine.handle_next()
        self.assert_order(engine, "queued", S.SENT)

    def test_an_error_during_the_hand_over_leaves_the_order_open_and_is_not_retried(self):
        # A `KeyError` here must not be taken for a name that takes no orders.
        for error in (ConnectionError("lost"), KeyError("lost")):
            with self.subTest(error=error):
                engine, adapter = self.run_engine()

                def during_send(order):
                    if order.id == "a":
                        raise error

                adapter.during_send = during_send
                engine.place("fake", request("a"))
                engine.place("fake", request("b"))
                with self.assertLogs("execution.engine", "ERROR"):
                    self.assertTrue(engine.handle_next())
                self.assert_order(engine, "a", S.SENT)
                self.assertTrue(engine.handle_next())
                self.assertFalse(engine.handle_next())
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
