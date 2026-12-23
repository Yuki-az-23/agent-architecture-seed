"""End to end: the adapter from the registry with the real kernel, data engine and execution engine."""

import re
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from adapters import AdapterError, ExampleAdapter
from core import Kind, OrderRequest, Plugin, Side
from data import DataEngine
from execution import ExecutionEngine, OrderState, max_quantity
from execution.order import _MOVES
from kernel import Kernel
from registry import Registry

EMS = 1767323045006
TIME = datetime(2026, 1, 2, 3, 4, 5, 6000, tzinfo=timezone.utc)
ORDER = OrderRequest("order-1", "ABC", Side.BUY, Decimal("10"), Decimal("10.50"))
ACK = {"ref": "order-1", "st": "ACK", "ems": EMS}
FILL = {**ACK, "st": "DONE", "xid": "f1", "tkr": "ABC", "dir": "B", "px": "10.25", "vol": "10", "ccy": "EUR"}
NO = {**ACK, "st": "NO", "why": "no funds"}


class Subscriber(Plugin):
    name = "subscriber"

    def __init__(self):
        self.received = []

    def start(self, context):
        context.read("data", "stream").subscribe(self.received.append)

    def stop(self):
        pass


class Run:
    """A running kernel whose provider answers every order with `replies`. With `None` there is no provider."""

    def __init__(self, test, replies):
        self.sent = []

        def provider(raw):
            self.sent.append(raw)
            return replies

        registry = Registry()
        registry.register(Kind.ADAPTER, "example", lambda: ExampleAdapter([], None if replies is None else provider))
        self.execution = ExecutionEngine([max_quantity(Decimal("100"))])
        self.subscriber = Subscriber()
        self.adapter = registry.create(Kind.ADAPTER, "example")
        kernel = Kernel(registry)
        for module in (DataEngine(), self.execution, self.subscriber, self.adapter):
            kernel.add(module)
        kernel.start()
        test.addCleanup(kernel.stop)

    def handle(self, order=ORDER):
        self.execution.place("example", order)
        self.execution.handle_next()
        return self.execution.order(order.id)

    def events(self):
        return [(event.type, event.source, event.time, dict(event.data)) for event in self.subscriber.received]


class OrderPathTests(unittest.TestCase):
    def test_a_queued_command_is_filled_in_one_fill(self):
        run = Run(self, [ACK, FILL])
        run.execution.place("example", ORDER)
        self.assertEqual(run.sent, [])
        run.execution.handle_next()
        status = run.execution.order("order-1")
        self.assertEqual((status.state, status.filled, status.remaining), (OrderState.FILLED, 10, 0))
        self.assertEqual(run.sent, [{"ref": "order-1", "tkr": "ABC", "dir": "B", "vol": "10", "lim": "10.50"}])
        fill = {"order_id": "order-1", "fill_id": "f1", "symbol": "ABC", "side": "buy",
                "price": Decimal("10.25"), "quantity": Decimal("10"), "currency": "EUR"}
        self.assertEqual(run.events(), [
            ("order_accepted", "example", TIME, {"order_id": "order-1"}),
            ("order_filled", "example", TIME, fill),
        ])

    def test_several_partial_fills_add_up_to_filled(self):
        part = {**FILL, "st": "PART", "dir": "S", "vol": "3"}
        run = Run(self, [ACK, part, {**part, "xid": "f2"}, {**part, "st": "DONE", "xid": "f3", "vol": "4"}])
        status = run.handle(OrderRequest("order-1", "ABC", Side.SELL, Decimal("10")))
        self.assertEqual((status.state, status.filled), (OrderState.FILLED, 10))
        self.assertEqual(run.sent, [{"ref": "order-1", "tkr": "ABC", "dir": "S", "vol": "10"}])
        fills = [data for event_type, _, _, data in run.events() if event_type == "order_filled"]
        self.assertEqual([(data["fill_id"], data["side"], data["quantity"]) for data in fills],
                         [("f1", "sell", 3), ("f2", "sell", 3), ("f3", "sell", 4)])

    def test_a_provider_rejection_ends_as_rejected_with_its_reason(self):
        status = Run(self, [NO]).handle()
        self.assertEqual((status.state, status.rejection_reason), (OrderState.REJECTED, "no funds"))

    def test_an_order_failing_its_risk_check_never_reaches_the_provider(self):
        run = Run(self, [ACK])
        status = run.handle(OrderRequest("order-1", "ABC", Side.BUY, Decimal("101")))
        self.assertEqual(status.state, OrderState.REJECTED)
        self.assertEqual((run.sent, run.events()), ([], []))

    def test_an_order_for_an_adapter_without_a_provider_ends_as_not_sent(self):
        status = Run(self, None).handle()
        self.assertEqual(status.state, OrderState.REJECTED)
        self.assertIn("not sent", status.rejection_reason)

    def test_a_stopped_adapter_gives_the_provider_no_order(self):
        run = Run(self, [ACK])
        run.adapter.stop()
        with self.assertRaisesRegex(RuntimeError, "only while started"):
            run.adapter.send(ORDER)
        self.assertEqual(run.sent, [])

    def test_a_reply_counts_for_the_order_it_names(self):
        run = Run(self, [{**ACK, "ref": "order-2"}])
        with self.assertLogs("execution.engine", "WARNING"):
            run.adapter.send(ORDER)
        self.assertEqual([data for _, _, _, data in run.events()], [{"order_id": "order-2"}])


class MalformedReplyTests(unittest.TestCase):
    def test_a_malformed_reply_is_refused_and_submits_no_event(self):
        cases = [(None, "not a mapping")]
        for good in (FILL, NO):
            cases += [({k: v for k, v in good.items() if k != field}, f"'{field}' is missing") for field in good]
        cases += [
            ({**ACK, "ref": 1}, "'ref' must be str"),
            ({**ACK, "ems": "0"}, "'ems' must be int"),
            ({**ACK, "ems": 10**20}, "'ems' is out of range"),
            ({**ACK, "st": "MAYBE"}, "'st' is unknown"),
            ({**NO, "why": None}, "'why' must be str"),
            ({**FILL, "dir": "X"}, "'dir' is unknown"),
            ({**FILL, "px": "ten"}, "'px' is not a finite number"),
            ({**FILL, "vol": "Infinity"}, "'vol' is not a finite number"),
        ]
        for reply, problem in cases:
            with self.subTest(problem=problem):
                run = Run(self, [reply, ACK])
                with self.assertRaisesRegex(AdapterError, f"adapter 'example' .*{problem}"):
                    run.adapter.send(ORDER)
                self.assertEqual(run.events(), [])

    def test_the_order_stays_open_when_a_later_reply_is_malformed(self):
        run = Run(self, [ACK, {}])
        with self.assertLogs("execution.engine", "ERROR"):
            status = run.handle()
        self.assertEqual(status.state, OrderState.ACCEPTED)
        self.assertEqual(len(run.sent), 1)


class DocTests(unittest.TestCase):
    def test_the_documented_moves_and_start_up_example_match_the_code(self):
        doc = (Path(__file__).resolve().parents[1] / "docs" / "execution-engine.md").read_text(encoding="utf-8")
        rows = re.findall(r"^\| ([a-z ]+) \| ([a-z]+) \| ([a-z ]+) \|$", doc, re.MULTILINE)
        moves = [(state.value, move, " or ".join(to.value for to in new)) for (state, move), new in _MOVES.items()]
        self.assertCountEqual(rows, moves)
        exec(re.search(r"```python\n(.*?)```", doc, re.DOTALL)[1], {})


if __name__ == "__main__":
    unittest.main()
