import ast
import sys
import unittest
from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path

from core import Event
from portfolio import Portfolio

PORTFOLIO = Path(__file__).resolve().parents[1] / "portfolio"


class Stream:
    """A stand-in for the data engine, which lets a test send what the schema refuses."""

    def __init__(self, portfolio):
        self.events = []
        portfolio.start(self)

    def read(self, module, key):
        assert (module, key) == ("data", "stream")
        return self

    def subscribe(self, receive):
        self.receive = receive

    def send(self, type, source="a", **data):
        event = Event(type, source, datetime(2026, 1, 1, tzinfo=timezone.utc), len(self.events) + 1, data)
        self.events.append(event)
        self.receive(event)

    def fill(self, id, side, quantity, price, source="a", symbol="X", currency="USD", order="o"):
        self.send("order_filled", source, order_id=order, fill_id=id, symbol=symbol, side=side,
                  price=D(price), quantity=D(quantity), currency=currency)

    def fee(self, fill, amount, id="f", source="a", currency="USD", order="o"):
        self.send("order_fee", source, order_id=order, fill_id=fill, fee_id=id, amount=D(amount), currency=currency)

    def trade(self, price, source="a", symbol="X"):
        self.send("trade", source, symbol=symbol, price=D(price), quantity=D(1))


class PortfolioTest(unittest.TestCase):
    def setUp(self):
        self.portfolio = Portfolio({"a": {"USD": D(1000)}})
        self.stream = Stream(self.portfolio)

    def check(self, quantity, cost, cash, realized, unrealized, fees="0"):
        """Compare the account of `a` in USD, and the identity between its figures."""
        now = self.portfolio.snapshot("a")
        position = now.positions["X"]
        paid = now.fees.get("USD", D(0))
        self.assertEqual(
            (position.quantity, position.cost, now.cash["USD"], now.realized["USD"], position.unrealized, paid),
            tuple(map(D, (quantity, cost, cash, realized, unrealized, fees))),
        )
        self.assertEqual(
            now.cash["USD"] - 1000 + position.exposure,
            now.realized["USD"] + position.unrealized - paid,
        )

    def test_adding_partial_and_full_close(self):
        self.stream.fill("1", "buy", "10", "100")
        self.stream.fill("2", "buy", "30", "120")  # cost 1000 + 3600, average 115
        self.stream.trade("130")
        self.check("40", "4600", "-3600", "0", "600")
        self.stream.fill("3", "sell", "10", "135")  # 10 * (135 - 115)
        self.check("30", "3450", "-2250", "200", "450")
        self.stream.fill("4", "sell", "30", "110")  # 30 * (110 - 115)
        self.check("0", "0", "1050", "50", "0")

    def test_short_position(self):
        self.stream.fill("1", "sell", "10", "50")
        self.stream.fill("2", "sell", "10", "60")  # sold 20 for 1100, average 55
        self.stream.trade("52")
        self.check("-20", "-1100", "2100", "0", "60")
        self.stream.fill("3", "buy", "5", "45")  # 5 * (55 - 45)
        self.check("-15", "-825", "1875", "50", "45")

    def test_crossing_zero_both_ways(self):
        self.stream.fill("1", "buy", "10", "100")
        self.stream.fill("2", "sell", "15", "110")  # closes 10 for +100, opens -5 at 110
        self.stream.trade("108")
        self.check("-5", "-550", "1650", "100", "10")
        self.stream.fill("3", "buy", "8", "120")  # closes 5 for -50, opens 3 at 120
        self.check("3", "360", "690", "50", "-36")

    def test_late_fee_and_rebate(self):
        self.stream.fill("1", "buy", "10", "100")
        self.stream.fill("2", "sell", "4", "110")
        self.stream.trade("105")
        self.check("6", "600", "440", "40", "30")
        self.stream.fee("1", "2.5")
        self.stream.fee("1", "-0.5", id="rebate")
        self.check("6", "600", "438", "40", "30", fees="2")

    def test_fee_in_another_currency(self):
        self.stream.fill("1", "buy", "2", "100")
        self.stream.fee("1", "3", currency="EUR")
        now = self.portfolio.snapshot("a")
        self.assertEqual(dict(now.cash), {"USD": D(800), "EUR": D(-3)})
        self.assertEqual(dict(now.fees), {"EUR": D(3)})
        self.assertEqual(dict(now.realized), {"USD": D(0)})

    def test_rounded_cost_keeps_the_totals_in_agreement(self):
        self.stream.fill("1", "buy", "3", "100")
        self.stream.fill("2", "buy", "4", "101")  # average 704 / 7 has no exact value
        self.stream.trade("100")
        for number in range(3, 9):
            self.stream.fill(str(number), "sell", "1", "100")
            now = self.portfolio.snapshot("a")
            self.assertEqual(
                now.cash["USD"] - 1000 + now.positions["X"].exposure,
                now.realized["USD"] + now.positions["X"].unrealized,
            )
        self.stream.fill("9", "sell", "1", "100")
        self.check("0", "0", "996", "-4", "0")

    def test_a_share_of_the_cost_is_rounded_far_below_a_cent(self):
        self.stream.fill("1", "buy", "3", "100")
        self.stream.fill("2", "buy", "4", "101")
        self.stream.fill("3", "sell", "1", "100")
        cost = self.portfolio.snapshot("a").positions["X"].cost
        self.assertLess(abs(cost - D(704) * 6 / 7), D("1e-20"))

    def test_repeats_count_once(self):
        self.stream.fill("1", "buy", "1", "100")
        self.stream.fee("1", "1")
        before = self.portfolio.snapshot("a")
        self.stream.fill("1", "buy", "1", "100")
        self.stream.fee("1", "1")
        self.assertEqual(self.portfolio.snapshot("a"), before)
        self.stream.fill("1", "buy", "1", "100", order="p")  # another order's fill 1
        self.stream.fee("1", "1", order="p")
        self.assertEqual(self.portfolio.snapshot("a").cash["USD"], D(798))

    def test_bad_events_change_nothing_and_do_not_stop_later_ones(self):
        self.stream.fill("1", "buy", "1", "100")
        before = self.portfolio.snapshot("a")
        long = "1." + "1" * 60  # its square has too many digits to keep
        bad = [
            lambda: self.stream.fill("2", "hold", "1", "100"),
            lambda: self.stream.fill("2", "buy", "0", "100"),
            lambda: self.stream.fill("2", "sell", "-1", "100"),
            lambda: self.stream.fill("2", "buy", "1", "100", currency="EUR"),
            lambda: self.stream.fill("2", "buy", long, long),
            lambda: self.stream.fee("2", "1"),
            lambda: self.stream.send("order_filled", order_id="o", fill_id="2"),
        ]
        for send in bad:
            with self.assertLogs("portfolio.engine", "WARNING"):
                send()
            self.assertEqual(self.portfolio.snapshot("a"), before)
        self.stream.fill("2", "buy", "1", "100")
        self.stream.fee("2", "1")
        self.assertEqual(self.portfolio.snapshot("a").cash["USD"], D(799))

    def test_cash_keeps_more_digits_than_the_default_context(self):
        self.stream.fill("1", "buy", "1", "0.00000000000000000000000000000001")
        self.assertEqual(self.portfolio.snapshot("a").cash["USD"], D("999.99999999999999999999999999999999"))

    def test_sources_are_separate(self):
        self.stream.fill("1", "buy", "1", "100")
        self.stream.trade("200", source="b")
        before = self.portfolio.snapshot("a")
        self.assertIsNone(before.positions["X"].price)
        with self.assertLogs("portfolio.engine", "WARNING"):
            self.stream.fee("1", "1", source="b")
        self.stream.fill("1", "sell", "2", "100", source="b", currency="EUR")
        self.assertEqual(self.portfolio.snapshot("a"), before)
        other = self.portfolio.snapshot("b")
        self.assertEqual((other.positions["X"].quantity, dict(other.cash)), (D(-2), {"EUR": D(200)}))

    def test_net_and_gross_exposure_and_unknown_without_price(self):
        self.stream.fill("1", "buy", "2", "10")
        self.stream.fill("2", "sell", "3", "20", symbol="Y")
        self.stream.trade("11")
        now = self.portfolio.snapshot("a")
        self.assertIsNone(now.positions["Y"].exposure)
        self.assertIsNone(now.positions["Y"].unrealized)
        self.assertEqual((now.net["USD"], now.gross["USD"]), (None, None))
        self.stream.trade("21", symbol="Y")
        now = self.portfolio.snapshot("a")
        self.assertEqual((now.positions["X"].exposure, now.positions["Y"].exposure), (D(22), D(-63)))
        self.assertEqual((now.net["USD"], now.gross["USD"]), (D(-41), D(85)))

    def test_only_fills_and_fees_change_state_and_it_rebuilds(self):
        self.stream.send("order_accepted", order_id="o")
        self.stream.send("order_rejected", order_id="o", reason="no")
        self.stream.trade("10")
        now = self.portfolio.snapshot("a")
        self.assertEqual((dict(now.positions), dict(now.cash)), ({}, {"USD": D(1000)}))
        self.stream.fill("1", "buy", "3", "10")
        self.stream.fill("2", "sell", "1", "12")
        self.stream.fee("1", "1", currency="EUR")
        rebuilt = Portfolio({"a": {"USD": D(1000)}})
        stream = Stream(rebuilt)
        for event in self.stream.events:
            stream.receive(event)
        self.assertEqual(rebuilt.snapshot("a"), self.portfolio.snapshot("a"))

    def test_snapshot_does_not_change(self):
        self.stream.fill("1", "buy", "1", "10")
        before = self.portfolio.snapshot("a")
        with self.assertRaises(TypeError):
            before.cash["USD"] = D(0)
        self.stream.fill("2", "buy", "1", "10")
        self.assertEqual((before.positions["X"].quantity, before.cash["USD"]), (D(1), D(990)))

    def test_imports_only_the_standard_library_and_core(self):
        for path in PORTFOLIO.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                else:
                    names = [node.module] if isinstance(node, ast.ImportFrom) else []
                for name in names:
                    self.assertIn(name.split(".")[0], sys.stdlib_module_names | {"core", "portfolio"}, path.name)


if __name__ == "__main__":
    unittest.main()
