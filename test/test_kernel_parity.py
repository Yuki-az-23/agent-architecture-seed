"""Runtime parity: one start-up definition runs live, and then in replay from the recording of that run."""

import io
import json
import logging
import re
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from functools import partial
from pathlib import Path

from adapters import ExampleAdapter, StandIn
from core import Kind, Module, OrderRequest, Plugin, Side
from data import DataEngine
from execution import ExecutionEngine, OrderState, max_quantity
from kernel.runtime import Mode, Runtime
from portfolio import Difference, Portfolio
from registry import Registry

ROOT = Path(__file__).resolve().parents[1]
EMS = 1767323045006
TRADES = [{"tkr": "ABC", "px": price, "vol": "1", "ems": EMS} for price in ("20", "21", "22", "23")]
# The plugin orders one of these quantities on each trade.
QUANTITIES = {"plugin-1": D(10), "plugin-2": D(11), "plugin-3": D(500), "plugin-4": D(12)}


class World:
    """Everything outside the program. `calls` lists each time the program reached it."""

    def __init__(self):
        self.calls = []

    def time(self):
        self.calls.append("time")
        return datetime(2026, 1, 2, tzinfo=timezone.utc) + timedelta(seconds=len(self.calls))

    def provider(self, order):
        self.calls.append(f"order {order['ref']}")
        if order["ref"] == "plugin-4":
            raise ConnectionError("lost")  # so the outcome of the hand-over is unknown
        reply = {"ref": order["ref"], "ems": EMS}
        fill = {**reply, "tkr": order["tkr"], "dir": order["dir"], "ccy": "USD"}
        return {
            "start-up": [
                {**reply, "st": "ACK"},
                {**fill, "st": "PART", "xid": "f1", "px": "19", "vol": "2"},
                {**fill, "st": "PART", "xid": "f2", "px": "19.5", "vol": "3"},
            ],
            "plugin-1": [{**reply, "st": "ACK"}, {**fill, "st": "DONE", "xid": "f1", "px": "20", "vol": "10"}],
            "plugin-2": [{**reply, "st": "NO", "why": "market closed"}],
        }[order["ref"]]

    def statement(self):
        self.calls.append("statement")
        fee = {"ccy": "USD", "ems": EMS}
        return {
            "ems": EMS,
            "fees": [
                {**fee, "ref": "plugin-1", "xid": "f1", "fid": "c1", "amt": "0.5"},
                {**fee, "ref": "start-up", "xid": "f2", "fid": "c1", "amt": "-0.1"},
            ],
            "pos": [{"tkr": "ABC", "qty": "15"}],
            "bal": [{"ccy": "USD", "amt": "702"}],  # 1.1 less than the fills and fees give
            "exp": [{"tkr": "ABC", "amt": "345"}],
        }


class Buyer(Plugin):
    """Places an order on each trade, and keeps the times it saw."""

    name = "buyer"

    def start(self, context):
        self.sink = context.read("data", "sink")
        self.clock = context.read("data", "clock")
        self.times = []
        context.read("data", "stream").subscribe(self.receive)

    def stop(self):
        pass

    def receive(self, event):
        if event.type == "trade":
            self.times.append(self.clock.now())
            id = f"plugin-{len(self.times)}"
            self.sink.submit("order_requested", self.name, self.clock.now(), {
                "adapter": "example", "order_id": id, "symbol": "ABC", "side": "buy", "quantity": QUANTITIES[id],
            })


class Observer(Module):
    """Keeps every event, and what `look` gave after it. It must subscribe after the modules it looks at."""

    name = "observer"

    def __init__(self):
        self.events = []
        self.states = []
        self.look = None

    def start(self, context):
        self.clock = context.read("data", "clock")
        context.read("data", "stream").subscribe(self.receive)

    def stop(self):
        pass

    def receive(self, event):
        self.events.append(event)
        self.states.append((self.clock.now(), *self.look()))


def start_up(mode, world, record):
    """The one start-up definition. It only passes `mode` on."""
    registry, stand_ins = Registry(), Registry()
    registry.register(Kind.PLUGIN, "buyer", Buyer)
    registry.register(Kind.ADAPTER, "example", lambda: ExampleAdapter(TRADES, world.provider, world.statement))
    stand_ins.register(Kind.ADAPTER, "example", lambda: StandIn("example", takes_orders=True))

    def live(modules):
        modules["execution"].place("example", OrderRequest("start-up", "ABC", Side.BUY, D(10)))
        modules["example"].feed()
        modules["example"].fetch_statement()

    return Runtime(
        mode,
        registry=registry,
        stand_ins=stand_ins,
        data=partial(DataEngine, record, world.time),
        subscribers=[
            lambda: ExecutionEngine([max_quantity(D(100))]),
            lambda: Portfolio({"example": {"USD": D(1000)}}),
            Observer,
        ],
        plugins=["buyer"],
        adapters=["example"],
        live=live,
    )


def observe(modules):
    """Make the observer keep the orders, snapshot and report after each event."""
    execution, portfolio, observer = modules["execution"], modules["portfolio"], modules["observer"]

    def look():
        ids = {event.data["order_id"] for event in observer.events if event.type == "order_requested"}
        return {id: execution.order(id) for id in ids}, portfolio.snapshot("example"), portfolio.report("example")

    observer.look = look


def run(mode, world, recording=None):
    """Run the definition and return its modules by name and what it recorded."""
    record = io.StringIO()
    runtime = start_up(mode, world, record)
    observe(runtime.modules)
    runtime.run(recording)
    return runtime.modules, record.getvalue()


class ParityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        logging.disable(logging.CRITICAL)  # the scenario fails on purpose
        cls.addClassCleanup(logging.disable, logging.NOTSET)
        cls.world = World()
        cls.live, cls.recording = run(Mode.LIVE, cls.world)
        cls.live_calls = list(cls.world.calls)
        cls.replay, cls.recorded_again = run(Mode.REPLAY, cls.world, io.StringIO(cls.recording))

    def test_the_live_run_covers_the_scenario(self):
        orders, snapshot, report = self.live["observer"].look()
        self.assertEqual({id: (order.state, order.filled, order.rejection_reason) for id, order in orders.items()}, {
            "start-up": (OrderState.PARTIALLY_FILLED, D(5), None),
            "plugin-1": (OrderState.FILLED, D(10), None),
            "plugin-2": (OrderState.REJECTED, D(0), "market closed"),
            "plugin-3": (OrderState.REJECTED, D(0), "refused by a risk check: quantity 500 is above the maximum 100"),
            "plugin-4": (OrderState.SENT, D(0), None),
        })
        self.assertEqual((snapshot.positions["ABC"].quantity, snapshot.cash["USD"], snapshot.fees["USD"]),
                         (D(15), D("703.1"), D("0.4")))
        self.assertEqual(report.differences, (Difference("balance", "USD", D("703.1"), D(702)),))

    def test_both_modes_give_equal_events_and_fills(self):
        live, replay = self.live["observer"].events, self.replay["observer"].events
        self.assertEqual(replay, live)
        live_fills, replay_fills = ([event for event in events if event.type == "order_filled"]
                                    for events in (live, replay))
        self.assertEqual(len(live_fills), 3)
        self.assertEqual(replay_fills, live_fills)
        self.assertEqual(self.recorded_again, self.recording)

    def test_the_equal_recordings_hold_the_decisions_and_causes(self):
        lines = [json.loads(line) for line in self.recorded_again.splitlines()]
        found = {}  # by order: what caused its request, and the decision that the request caused
        for line in lines:
            if line["type"] == "order_requested":
                cause = line["cause"] and lines[line["cause"] - 1]["type"]
                found[line["data"]["order_id"]] = cause, [
                    other["type"] for other in lines
                    if other["cause"] == line["sequence"] and other["source"] == "execution"
                ]
        self.assertEqual(found, {
            "start-up": (None, ["order_approved"]),
            "plugin-1": ("trade", ["order_approved"]),
            "plugin-2": ("trade", ["order_approved"]),
            "plugin-3": ("trade", ["order_refused"]),
            "plugin-4": ("trade", ["order_approved"]),
        })

    def test_both_modes_give_equal_times_orders_snapshots_and_reports_after_every_event(self):
        live, replay = self.live["observer"], self.replay["observer"]
        self.assertEqual(len(live.states), len(live.events))
        self.assertEqual(replay.states, live.states)
        self.assertEqual(replay.look(), live.look())

    def test_the_replay_reaches_neither_the_provider_nor_the_source_of_live_time(self):
        self.assertEqual([call for call in self.live_calls if call != "time"],
                         ["order start-up", "order plugin-1", "order plugin-2", "order plugin-4", "statement"])
        self.assertIn("time", self.live_calls)
        self.assertEqual(self.world.calls, self.live_calls)

    def test_the_plugin_saw_the_same_changing_times(self):
        times = self.live["buyer"].times
        self.assertEqual(len(set(times)), len(TRADES))
        self.assertEqual(self.replay["buyer"].times, times)

    def test_an_order_to_an_adapter_that_takes_none_is_rejected_the_same_way(self):
        def reject(mode, record=None, recording=None):
            registry, stand_ins = Registry(), Registry()
            registry.register(Kind.ADAPTER, "example", lambda: ExampleAdapter([]))
            stand_ins.register(Kind.ADAPTER, "example", lambda: StandIn("example"))
            request = OrderRequest("order-1", "ABC", Side.BUY, D(1))
            runtime = Runtime(
                mode,
                registry=registry,
                stand_ins=stand_ins,
                data=partial(DataEngine, record),
                subscribers=[lambda: ExecutionEngine([])],
                plugins=[],
                adapters=["example"],
                live=lambda modules: modules["execution"].place("example", request),
            )
            runtime.run(recording)
            return runtime.modules["execution"].order("order-1")

        record = io.StringIO()
        live = reject(Mode.LIVE, record)
        self.assertIs(live.state, OrderState.REJECTED)
        self.assertEqual(live.rejection_reason, "not sent: no adapter named 'example' takes orders")
        self.assertEqual(reject(Mode.REPLAY, recording=io.StringIO(record.getvalue())), live)


class OnePlaceTest(unittest.TestCase):
    def test_only_the_start_up_file_refers_to_the_mode(self):
        found = set()
        for folder in ("core", "registry", "data", "execution", "portfolio", "journal", "adapters", "plugins", "kernel"):
            files = list((ROOT / folder).rglob("*.py"))
            self.assertTrue(files, folder)
            # Without an import of the kernel, a module can't reach the mode under another name either.
            pattern = r"\bMode\b" if folder == "kernel" else r"\bMode\b|^\s*(from|import)\s+kernel\b"
            for path in files:
                if re.search(pattern, path.read_text(encoding="utf-8"), re.MULTILINE):
                    found.add(path.relative_to(ROOT).as_posix())
        self.assertEqual(found, {"kernel/runtime.py"})

    def test_the_example_in_the_documentation_runs(self):
        doc = (ROOT / "docs" / "runtime-parity.md").read_text(encoding="utf-8")
        blocks = re.findall(r"```python\n(.*?)```", doc, re.DOTALL)
        self.assertEqual(len(blocks), 1)
        exec(compile(blocks[0], "docs/runtime-parity.md", "exec"), {})


if __name__ == "__main__":
    unittest.main()
