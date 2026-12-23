"""Contract tests for the plugins: created by a registry, run with the real engines, then replayed."""

import ast
import io
import sys
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from functools import partial
from pathlib import Path

from adapters import ExampleAdapter, StandIn
from core import Kind, Module
from data import DataEngine
from execution import ExecutionEngine, OrderState
from kernel.runtime import Mode, Runtime
from plugins import LimitBuyer
from registry import Registry

PLUGINS = Path(__file__).resolve().parents[1] / "plugins"
START = datetime(2026, 1, 2, tzinfo=timezone.utc)
EMS = 1767323045006


def trade(symbol, price):
    return {"tkr": symbol, "px": price, "vol": "1", "ems": EMS}


# Below the limit of 21, above it, another symbol, and exactly at it.
TRADES = [trade("ABC", "20"), trade("ABC", "21.01"), trade("XYZ", "20"), trade("ABC", "21")]


class Observer(Module):
    name = "observer"

    def __init__(self):
        self.events = []

    def start(self, context):
        context.read("data", "stream").subscribe(self.events.append)

    def stop(self):
        pass


def run(mode, sent, recording=None):
    """Run once. Return the modules, the recording made and the orders by id. `sent` gets each raw order."""

    def provider(order):
        sent.append(order)
        return [{"ref": order["ref"], "st": "DONE", "xid": "f1", "tkr": order["tkr"], "dir": order["dir"],
                 "px": "20", "vol": order["vol"], "ccy": "USD", "ems": EMS}]

    def live(modules):
        modules["example"].feed()
        # A matching trade, but from another source than the plugin's adapter.
        modules["data"].submit("trade", "other", START, {"symbol": "ABC", "price": D(20), "quantity": D(1)})

    registry, stand_ins = Registry(), Registry()
    registry.register(Kind.PLUGIN, "limit_buyer", lambda: LimitBuyer("example", "ABC", D(10), D(21)))
    registry.register(Kind.ADAPTER, "example", lambda: ExampleAdapter(TRADES, provider))
    stand_ins.register(Kind.ADAPTER, "example", lambda: StandIn("example", takes_orders=True))
    record = io.StringIO()
    times = (START + timedelta(seconds=number) for number in range(1000))
    runtime = Runtime(
        mode,
        registry=registry,
        stand_ins=stand_ins,
        data=partial(DataEngine, record, lambda: next(times)),
        subscribers=[lambda: ExecutionEngine([]), Observer],
        plugins=["limit_buyer"],
        adapters=["example"],
        live=live,
    )
    runtime.run(recording)
    modules = runtime.modules
    orders = {event.data["order_id"]: modules["execution"].order(event.data["order_id"])
              for event in modules["observer"].events if event.type == "order_requested"}
    return modules, record.getvalue(), orders


class LimitBuyerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sent = []
        cls.live, cls.recording, cls.orders = run(Mode.LIVE, cls.sent)

    def test_only_a_matching_trade_leads_to_a_filled_order(self):
        self.assertIsInstance(self.live["limit_buyer"], LimitBuyer)
        events = self.live["observer"].events
        trades = [event for event in events if event.type == "trade"]
        requests = [event for event in events if event.type == "order_requested"]
        self.assertEqual(len(trades), 5)
        self.assertEqual([(order.state, order.filled) for order in self.orders.values()],
                         [(OrderState.FILLED, D(10))] * 2)
        self.assertEqual([(order["tkr"], order["dir"], order["vol"]) for order in self.sent],
                         [("ABC", "B", "10")] * 2)
        self.assertEqual([order["ref"] for order in self.sent], list(self.orders))
        self.assertEqual([request.source for request in requests], ["limit_buyer"] * 2)
        # The data engine read the time source for the first trade first, and for the last matching one later.
        self.assertEqual(requests[0].time, START)
        self.assertGreater(requests[1].time, requests[0].time)

    def test_an_order_id_is_not_used_again_in_a_later_run(self):
        later = run(Mode.LIVE, [])[2]
        self.assertEqual(len(set(self.orders) | set(later)), 4)

    def test_a_replay_gives_the_same_events_and_orders_and_places_none(self):
        sent = []
        replay, recorded_again, orders = run(Mode.REPLAY, sent, io.StringIO(self.recording))
        self.assertEqual(replay["observer"].events, self.live["observer"].events)
        self.assertEqual(orders, self.orders)
        self.assertEqual(recorded_again, self.recording)
        self.assertEqual(sent, [])


class ImportTest(unittest.TestCase):
    def test_plugins_import_only_the_standard_library_core_and_plugins(self):
        allowed = sys.stdlib_module_names | {"core", "plugins"}
        paths = list(PLUGINS.rglob("*.py"))
        self.assertTrue(paths)
        for path in paths:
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
