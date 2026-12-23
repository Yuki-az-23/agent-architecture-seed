# Runtime parity

The program runs live or replays a recording. The same modules run the same code in both modes, so a replay gives the same events, orders, fills, portfolio and reconciliation reports. The start-up part in `kernel/runtime.py` is the only place that knows the mode.

## Contract

- `Mode` is `Mode.LIVE` or `Mode.REPLAY`. No other module may ask for it.
- `Runtime(mode, ...)` creates every module and adds it to a new `Kernel`. Its `modules` holds them by name, and its `kernel` is that kernel (see [kernel.md](kernel.md)).
- `run(recording)` starts the kernel, delivers all events and stops the kernel, also after an error. A runtime runs once.

`Runtime` takes these keyword arguments:

| Argument | Meaning |
| --- | --- |
| `registry` | The `Registry` with the plugins and the real adapters. |
| `stand_ins` | A second `Registry`, with a stand-in under the name of each adapter. |
| `data` | Creates the data engine. It is called with `replaying=True` or `replaying=False`, so `DataEngine` itself or a `functools.partial` of it fits. |
| `subscribers` | A factory for each module that subscribes, the execution engine first. |
| `plugins` | The registered names of the plugins. |
| `adapters` | The registered names of the adapters. |
| `live` | A function that gets `modules` and makes the events happen: it feeds the adapters, places orders and fetches statements. A live run ends when it returns. |

The modules start in this order: the data engine, the subscribers, the plugins, the adapters.

## What differs

| | Live | Replay |
| --- | --- | --- |
| Adapters | the real ones from `registry` | the ones from `stand_ins` |
| Events | from the adapters and other modules, while `live` runs | from the recording, through `DataEngine.replay`; `live` is not called |
| `clock` during a delivery | the recorded time of the event | the same |
| `clock` between deliveries | the present time | the recorded time of the last event |
| What a module submits | becomes an event | is checked and dropped, because the recording holds it |

The last three rows are the work of the data engine (see [data-engine.md](data-engine.md)).

`StandIn(name, takes_orders)` in `adapters/` replaces a real adapter. It sends nothing and submits nothing. Set `takes_orders=True` exactly when the real adapter takes orders. Then the same orders find an adapter as live. What became of an order comes from the recorded decision and results.

## How to start each mode

Write one function that takes the mode and returns the `Runtime`, with one registration line for each part.

- Live: call `run()`. Give the data engine a `record` to keep the events.
- Replay: call `run(recording)` with the recording of a live run. Without one, `run` raises `ValueError`. If the data engine gets a `record` here too, it must not be the file being replayed.

```python
import io
from decimal import Decimal
from functools import partial

from adapters import ExampleAdapter, StandIn
from core import Kind, OrderRequest, Side
from data import DataEngine
from execution import ExecutionEngine, OrderState, max_quantity
from kernel.runtime import Mode, Runtime
from portfolio import Portfolio
from registry import Registry


def provider(order):  # the invented provider: fills every order
    yield {"ref": order["ref"], "ems": 1767323045006, "st": "DONE", "xid": "f1",
           "tkr": order["tkr"], "dir": order["dir"], "px": "20", "vol": order["vol"], "ccy": "USD"}


def live(modules):  # makes the events happen, only when live
    modules["example"].feed()
    modules["execution"].place("example", OrderRequest("order-1", "ABC", Side.BUY, Decimal("10")))


def start_up(mode, record=None):
    trades = [{"tkr": "ABC", "px": "21", "vol": "1", "ems": 1767323045000}]
    registry = Registry()
    registry.register(Kind.ADAPTER, "example", lambda: ExampleAdapter(trades, provider))
    stand_ins = Registry()
    stand_ins.register(Kind.ADAPTER, "example", lambda: StandIn("example", takes_orders=True))
    return Runtime(
        mode,
        registry=registry,
        stand_ins=stand_ins,
        data=partial(DataEngine, record),
        subscribers=[
            lambda: ExecutionEngine([max_quantity(Decimal("100"))]),
            lambda: Portfolio({"example": {"USD": Decimal("1000")}}),
        ],
        plugins=[],
        adapters=["example"],
        live=live,
    )


record = io.StringIO()
first = start_up(Mode.LIVE, record)
first.run()

second = start_up(Mode.REPLAY)
second.run(io.StringIO(record.getvalue()))

order = second.modules["execution"].order("order-1")
assert order.state is OrderState.FILLED
assert order == first.modules["execution"].order("order-1")
snapshot = second.modules["portfolio"].snapshot("example")
assert snapshot.cash["USD"] == Decimal("800")
assert snapshot == first.modules["portfolio"].snapshot("example")
```

## Limits

- A replay repeats the live run only with the same settings, such as the opening balances. The recording does not hold them. Changed risk checks do not change the orders, because the recorded decisions count.
- A stand-in with the wrong module name or the wrong `takes_orders` is not noticed. The orders still end as they did live, but the engine then hands over other orders than live.
- A module that reads the system time, or decides by a `clock` time it read between deliveries, can differ (see the package docstring of `core/`).
- A subscriber that decides differently in a replay places no other orders, because its submissions are dropped. So a replay can't try out a new strategy.
- Log messages can differ. A hand-over that raised live is logged only there, while its order stays open in both modes.

## Milestone M5 summary

M5 delivers runtime parity: the rules for requests, stand-ins and the `Clock` in `core/`; the recorded time and the clock for both modes in `data/`; orders rebuilt from recorded requests in `execution/`; `StandIn` in `adapters/`; and `Mode` and `Runtime` in `kernel/runtime.py`. `test/test_kernel_parity.py` runs one scenario live and in replay and compares the results after every event. The other tests are `test/test_kernel_runtime.py` and `test/test_adapters_stand_in.py`, with the clock and the requests in `test/test_data.py` and `test/test_execution.py`. There are no adapters for real providers yet.
