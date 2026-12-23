"""Fees and account figures: from the example provider's raw statement to a subscriber."""

import io
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

from adapters import AdapterError, ExampleAdapter
from core import Kind, OrderRequest, Side
from data import DataEngine
from kernel import Kernel
from registry import Registry

EMS = 1767323045006
TIME = datetime(2026, 1, 2, 3, 4, 5, 6000, tzinfo=timezone.utc)
LATER = TIME + timedelta(seconds=1)
ORDER = OrderRequest("order-1", "ABC", Side.BUY, D("10"))
FILL = {"ref": "order-1", "st": "DONE", "ems": EMS, "xid": "f1", "tkr": "ABC", "dir": "B",
        "px": "10.25", "vol": "10", "ccy": "EUR"}
FEE = {"ref": "order-1", "xid": "f1", "fid": "c1", "amt": "0.50", "ccy": "USD", "ems": EMS}
STATEMENT = {
    "ems": EMS + 1000,
    "fees": [FEE, {**FEE, "fid": "c2", "amt": "-0.10"}],
    "pos": [{"tkr": "ABC", "qty": "10"}],
    "bal": [{"ccy": "EUR", "amt": "-102.50"}, {"ccy": "USD", "amt": "-0.40"}],
    "exp": [{"tkr": "ABC", "amt": "103"}],
    "pnl": [{"ccy": "EUR", "real": "0", "unreal": "0.50"}],
}


def started(test, statement, record=None):
    """A running kernel whose provider fills every order and gives `statement`."""
    registry = Registry()
    registry.register(Kind.ADAPTER, "example",
                      lambda: ExampleAdapter([], lambda raw: [FILL], lambda: statement))
    engine, received = DataEngine(record), []
    adapter = registry.create(Kind.ADAPTER, "example")
    kernel = Kernel(registry)
    kernel.add(engine)
    kernel.add(adapter)
    kernel.start()
    test.addCleanup(kernel.stop)
    engine.subscribe(received.append)
    return engine, adapter, received


class StatementTests(unittest.TestCase):
    def test_a_fill_its_later_fees_and_the_figures_arrive_and_replay(self):
        record = io.StringIO()
        _, adapter, received = started(self, STATEMENT, record)
        adapter.send(ORDER)
        self.assertEqual([(e.type, e.data["currency"]) for e in received], [("order_filled", "EUR")])
        adapter.fetch_statement()

        snapshot = received[-1].data["snapshot_id"]
        fee = {"order_id": "order-1", "fill_id": "f1", "currency": "USD"}
        expected = [
            ("order_fee", TIME, {**fee, "fee_id": "c1", "amount": D("0.50")}),
            ("order_fee", TIME, {**fee, "fee_id": "c2", "amount": D("-0.10")}),
        ]
        expected += [(kind, LATER, {"snapshot_id": snapshot, **data}) for kind, data in [
            ("account_position", {"symbol": "ABC", "quantity": D("10")}),
            ("account_balance", {"currency": "EUR", "amount": D("-102.50")}),
            ("account_balance", {"currency": "USD", "amount": D("-0.40")}),
            ("account_exposure", {"symbol": "ABC", "amount": D("103")}),
            ("account_pnl", {"currency": "EUR", "realized": D("0"), "unrealized": D("0.50")}),
            ("account_snapshot", {"figures": D("5")}),
        ]]
        self.assertEqual([(e.type, e.time, dict(e.data)) for e in received[1:]], expected)
        self.assertEqual({e.source for e in received}, {"example"})

        engine, replayed = DataEngine(), []
        engine.subscribe(replayed.append)
        engine.replay(io.StringIO(record.getvalue()))
        self.assertEqual(replayed, received)

    def test_optional_figures_can_be_left_out_and_each_snapshot_has_a_new_id(self):
        _, adapter, received = started(self, {"ems": EMS, "fees": [], "pos": [], "bal": []})
        adapter.fetch_statement()
        adapter.fetch_statement()
        self.assertEqual([(e.type, e.data["figures"]) for e in received], [("account_snapshot", 0)] * 2)
        self.assertNotEqual(received[0].data["snapshot_id"], received[1].data["snapshot_id"])

    def test_a_result_of_an_order_sent_in_between_waits_for_the_closing_event(self):
        engine, adapter, received = started(self, STATEMENT)
        engine.subscribe(lambda event: event.type == "account_position" and adapter.send(ORDER))
        adapter.fetch_statement()
        self.assertEqual([e.type for e in received][-2:], ["account_snapshot", "order_filled"])
        self.assertEqual(len(received), 9)
        adapter.send(ORDER)  # nothing is held back afterwards
        self.assertEqual(len(received), 10)

    def test_a_malformed_statement_is_refused_and_nothing_from_it_arrives(self):
        cases = [(None, "not a mapping")]
        cases += [({k: v for k, v in STATEMENT.items() if k != name}, f"'{name}' is missing")
                  for name in ("ems", "fees", "pos", "bal")]
        for name in ("fees", "pos", "bal", "exp", "pnl"):
            good = STATEMENT[name][0]
            cases.append(({**STATEMENT, name: {}}, f"'{name}' must be list"))
            cases.append(({**STATEMENT, name: [good, None]}, "not a mapping"))
            cases += [({**STATEMENT, name: [good, {k: v for k, v in good.items() if k != field}]},
                       f"'{field}' is missing") for field in good]
        cases += [
            ({**STATEMENT, "fees": [FEE, {**FEE, "amt": "NaN"}]}, "'amt' is not a finite number"),
            ({**STATEMENT, "pnl": [{"ccy": "EUR", "real": "0", "unreal": "x"}]}, "'unreal' is not a finite number"),
            ({**STATEMENT, "pos": [{"tkr": "ABC", "qty": 10}]}, "'qty' must be str"),
        ]
        for statement, problem in cases:
            with self.subTest(problem=problem, statement=statement):
                _, adapter, received = started(self, statement)
                with self.assertRaisesRegex(AdapterError, f"adapter 'example' .*{problem}"):
                    adapter.fetch_statement()
                self.assertEqual(received, [])

    def test_a_statement_outside_a_run_or_without_a_source_is_refused(self):
        with self.assertRaisesRegex(RuntimeError, "only while started"):
            ExampleAdapter([], statements=lambda: STATEMENT).fetch_statement()
        registry = Registry()
        adapter = ExampleAdapter([])
        kernel = Kernel(registry)
        kernel.add(DataEngine())
        kernel.add(adapter)
        kernel.start()
        self.addCleanup(kernel.stop)
        with self.assertRaisesRegex(RuntimeError, "source of statements"):
            adapter.fetch_statement()


if __name__ == "__main__":
    unittest.main()
