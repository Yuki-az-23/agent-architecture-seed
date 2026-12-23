"""The journal of a live run holds each order decision, and the cause of every event."""

import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from data import DataEngine
from execution import ExecutionEngine, max_quantity
from journal import JournalWriter, read
from kernel import Kernel
from registry import Registry
from test.test_execution import REQUEST, TIME, TRADE, FakeAdapter, request


class DecisionTests(unittest.TestCase):
    def test_every_decision_is_in_the_chain_with_its_order_and_its_cause(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "journal"
        with JournalWriter(path) as journal:
            data, execution, adapter = DataEngine(journal), ExecutionEngine([max_quantity(Decimal(10))]), FakeAdapter()

            def order_on_trade(event):  # as a plugin does
                if event.type == "trade":
                    data.submit("order_requested", "plugin", TIME, {**REQUEST, "order_id": "plugin"})

            adapter.during_send = lambda order: adapter.accept(order.id)
            kernel = Kernel(Registry())
            for module in (data, execution, adapter):
                kernel.add(module)
            kernel.start()
            self.addCleanup(kernel.stop)
            data.subscribe(order_on_trade)
            execution.place("fake", request("large", "11"))
            execution.place("missing", request("lost"))
            data.submit("trade", "fake", TIME, TRADE)

        lines = [json.loads(line) for line in read(path, journal.head)]
        self.assertEqual([(line["sequence"], line["cause"], line["type"], line["data"].get("order_id"),
                           line["data"].get("reason")) for line in lines], [
            (1, None, "order_requested", "large", None),
            (2, 1, "order_refused", "large", "refused by a risk check: quantity 11 is above the maximum 10"),
            (3, None, "order_requested", "lost", None),
            (4, 3, "order_not_sent", "lost", "not sent: no adapter named 'missing' takes orders"),
            (5, None, "trade", None, None),
            (6, 5, "order_requested", "plugin", None),
            (7, 6, "order_approved", "plugin", None),
            (8, 6, "order_accepted", "plugin", None),  # submitted during the hand-over
        ])
        for decision in (lines[1], lines[3], lines[6]):  # the clock stands still at the time of the request
            self.assertEqual(decision["time"], lines[decision["cause"] - 1]["recorded"])


if __name__ == "__main__":
    unittest.main()
