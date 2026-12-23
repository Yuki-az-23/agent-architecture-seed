"""Reconciliation, alone and end to end with the real kernel, engines and the adapter from the registry."""

import io
import re
import unittest
from decimal import Decimal as D
from pathlib import Path

from adapters import ExampleAdapter
from core import Kind, OrderRequest, Side
from data import DataEngine
from execution import ExecutionEngine, max_quantity
from kernel import Kernel
from portfolio import Difference, Portfolio
from registry import Registry
from test.test_portfolio import Stream

LOG = "portfolio.engine"


class ReconciliationTest(unittest.TestCase):
    """Local account: 2 X bought at 10, price 12, so cash 80, exposure 24 and unrealized 4."""

    def setUp(self):
        self.portfolio = Portfolio({"a": {"USD": D(100)}})
        self.stream = Stream(self.portfolio)
        self.stream.fill("1", "buy", "2", "10")
        self.stream.trade("12")

    def figures(self, id="s", position="2", balance="80", exposure="24", realized="0", unrealized="4", source="a"):
        """Send the figures that are not `None` and return how many."""
        figures = []
        if position is not None:
            figures.append(("account_position", {"symbol": "X", "quantity": D(position)}))
        if balance is not None:
            figures.append(("account_balance", {"currency": "USD", "amount": D(balance)}))
        if exposure is not None:
            figures.append(("account_exposure", {"symbol": "X", "amount": D(exposure)}))
        if realized is not None:
            figures.append(("account_pnl", {"currency": "USD", "realized": D(realized), "unrealized": D(unrealized)}))
        for type, data in figures:
            self.stream.send(type, source, snapshot_id=id, **data)
        return len(figures)

    def close(self, count, id="s", source="a"):
        self.stream.send("account_snapshot", source, snapshot_id=id, figures=D(count))

    def test_agreement_gives_a_report_without_differences(self):
        with self.assertNoLogs(LOG, "WARNING"):
            self.close(self.figures())
        report = self.portfolio.report("a")
        self.assertEqual((report.source, report.snapshot_id, report.differences, report.not_compared),
                         ("a", "s", (), ()))
        self.assertEqual(report.sequence, self.stream.events[-1].sequence)
        self.assertIsNone(self.portfolio.report("b"))
        with self.assertRaises(AttributeError):
            report.differences = ()

    def test_each_differing_figure_has_one_entry_and_the_state_stays(self):
        before = self.portfolio.snapshot("a")
        balance = "80." + "0" * 40 + "1"  # no tolerance hides this
        count = self.figures(position="3", balance=balance, exposure="25", realized="1", unrealized="5")
        with self.assertLogs(LOG, "WARNING") as logs:
            self.close(count)
        self.assertEqual(self.portfolio.report("a").differences, (
            Difference("position", "X", D(2), D(3)),
            Difference("balance", "USD", D(80), D(balance)),
            Difference("exposure", "X", D(24), D(25)),
            Difference("realized", "USD", D(0), D(1)),
            Difference("unrealized", "USD", D(4), D(5)),
        ))
        self.assertEqual(len(logs.output), 5)
        self.assertEqual(self.portfolio.snapshot("a"), before)

    def test_a_figure_known_to_one_side_only_counts_as_zero_on_the_other(self):
        with self.assertLogs(LOG, "WARNING"):
            self.close(0)
        self.assertEqual(self.portfolio.report("a").differences, (
            Difference("position", "X", D(2), D(0)), Difference("balance", "USD", D(80), D(0)),
        ))
        with self.assertLogs(LOG, "WARNING"):
            self.stream.send("account_position", "a", snapshot_id="t", symbol="Y", quantity=D(-1))
            self.stream.send("account_balance", "a", snapshot_id="t", currency="EUR", amount=D(7))
            self.close(2 + self.figures("t"), "t")
        self.assertEqual(self.portfolio.report("a").differences, (
            Difference("position", "Y", D(0), D(-1)), Difference("balance", "EUR", D(0), D(7)),
        ))

    def test_figures_one_side_lacks_are_listed_as_not_compared(self):
        self.close(self.figures(exposure=None, realized=None))
        report = self.portfolio.report("a")
        self.assertEqual(report.differences, ())
        self.assertEqual(report.not_compared, (("exposure", "X"), ("realized", "USD"), ("unrealized", "USD")))
        self.stream.fill("1", "buy", "2", "10", source="b")  # no price, so no local value
        self.close(self.figures(source="b", balance="-20"), source="b")
        report = self.portfolio.report("b")
        self.assertEqual(report.differences, ())
        self.assertEqual(report.not_compared, (("exposure", "X"), ("unrealized", "USD")))

    def test_unrealized_profit_is_added_up_per_currency(self):
        self.stream.fill("2", "buy", "1", "10", symbol="Y", currency="EUR")
        self.stream.trade("17", symbol="Y")
        count = self.figures(exposure=None)
        self.stream.send("account_position", "a", snapshot_id="s", symbol="Y", quantity=D(1))
        self.stream.send("account_balance", "a", snapshot_id="s", currency="EUR", amount=D(-10))
        self.stream.send("account_pnl", "a", snapshot_id="s", currency="EUR", realized=D(0), unrealized=D(7))
        self.close(count + 3)
        self.assertEqual(self.portfolio.report("a").differences, ())

    def test_an_incomplete_snapshot_is_logged_and_not_compared(self):
        self.close(self.figures("good"), "good")
        good = self.portfolio.report("a")
        for id, extra in (("fewer", 1), ("more", -1)):
            with self.assertLogs(LOG, "WARNING"):
                self.close(self.figures(id, position="9") + extra, id)
        with self.assertLogs(LOG, "WARNING"):  # the right number, but one figure twice
            for _ in range(2):
                self.figures("twice", balance=None, exposure=None, realized=None)
            self.close(2, "twice")
        self.assertIs(self.portfolio.report("a"), good)

    def test_a_snapshot_never_closed_is_logged(self):
        self.figures("given up", position="9")
        with self.assertLogs(LOG, "WARNING") as logs:
            self.close(self.figures("next"), "next")
        self.assertIn("'given up' from 'a' is incomplete", logs.output[0])
        self.assertEqual(self.portfolio.report("a").differences, ())
        with self.assertLogs(LOG, "WARNING") as logs:
            self.portfolio.stop()
        self.assertIn("never closed", logs.output[0])


ORDERS = (
    OrderRequest("order-1", "ABC", Side.BUY, D(10)),
    OrderRequest("order-2", "ABC", Side.SELL, D(4)),
)
FEE = {"xid": "f", "fid": "c", "ccy": "USD", "ems": 1767323045900}
STATEMENT = {
    "ems": 1767323046000,
    "fees": [{**FEE, "ref": "order-1", "amt": "1.5"}, {**FEE, "ref": "order-2", "amt": "0.5"}],
    "pos": [{"tkr": "ABC", "qty": "6"}],
    "bal": [{"ccy": "USD", "amt": "906"}],  # 1000 - 10 * 20 + 4 * 27 - 2
    "exp": [{"tkr": "ABC", "amt": "150"}],
    "pnl": [{"ccy": "USD", "real": "28", "unreal": "99"}],  # unrealized is deliberately wrong: it is 30
}


def provider(raw):
    price = "20" if raw["dir"] == "B" else "27"
    return [{"ref": raw["ref"], "ems": 1767323045006, "st": "DONE", "xid": "f", "tkr": raw["tkr"],
             "dir": raw["dir"], "px": price, "vol": raw["vol"], "ccy": "USD"}]


def running(test, *modules):
    kernel = Kernel(Registry())
    for module in modules:
        kernel.add(module)
    kernel.start()
    test.addCleanup(kernel.stop)


class EndToEndTest(unittest.TestCase):
    def test_orders_fees_reconciliation_and_replay(self):
        registry = Registry()
        trade = {"tkr": "ABC", "px": "25", "vol": "1", "ems": 1767323045500}
        registry.register(Kind.ADAPTER, "example", lambda: ExampleAdapter([trade], provider, lambda: STATEMENT))
        record = io.StringIO()
        execution = ExecutionEngine([max_quantity(D(100))])
        portfolio = Portfolio({"example": {"USD": D(1000)}})
        adapter = registry.create(Kind.ADAPTER, "example")
        running(self, DataEngine(record), execution, portfolio, adapter)
        for order in ORDERS:
            execution.place("example", order)
        while execution.handle_next():
            pass
        adapter.feed()
        with self.assertLogs(LOG, "WARNING"):
            adapter.fetch_statement()

        local = portfolio.snapshot("example")
        self.assertEqual((local.positions["ABC"].quantity, local.cash["USD"], local.fees["USD"]),
                         (D(6), D(906), D(2)))
        report = portfolio.report("example")
        self.assertEqual(report.differences, (Difference("unrealized", "USD", D(30), D(99)),))
        self.assertEqual(report.not_compared, ())

        engine, rebuilt = DataEngine(), Portfolio({"example": {"USD": D(1000)}})
        running(self, engine, rebuilt)
        with self.assertLogs(LOG, "WARNING"):
            engine.replay(io.StringIO(record.getvalue()))
        self.assertEqual(rebuilt.snapshot("example"), local)
        self.assertEqual(rebuilt.report("example"), report)

    def test_the_start_up_example_in_the_docs_runs(self):
        doc = (Path(__file__).resolve().parents[1] / "docs" / "portfolio.md").read_text(encoding="utf-8")
        blocks = re.findall(r"```python\n(.*?)```", doc, re.DOTALL)
        self.assertEqual(len(blocks), 1)
        with self.assertLogs(LOG, "WARNING"):
            exec(compile(blocks[0], "docs/portfolio.md", "exec"), {})


if __name__ == "__main__":
    unittest.main()
