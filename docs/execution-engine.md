# Execution engine

The execution engine in `execution/` takes requests to place an order from events, checks their risk, hands approved orders to an adapter, and follows each order through its result events.

## Contract

The interfaces live in `core/`:

- An `OrderRequest` is what to trade: `id`, `symbol`, `side`, `quantity` and `limit_price` (`None` allows any price). It can't be changed.
- An `OrderSink` is where the engine hands over orders: `send(order)`. An adapter that can trade publishes it as `orders`.
- A request to place an order is an `order_requested` event, and there is no other way to place one. Results come back only as events too. Both are submitted to the `EventSink` (see [data-engine.md](data-engine.md)).

`ExecutionEngine` is a module named `execution`. Start-up code calls its `place` and `order` methods.

## States and moves

These are the only allowed moves of an order, declared in `execution/order.py`:

| State | Move | New state |
| --- | --- | --- |
| created | approve | approved |
| created | reject | rejected |
| approved | send | sent |
| approved | reject | rejected |
| sent | accept | accepted |
| sent | fill | partially filled or filled |
| sent | reject | rejected |
| accepted | fill | partially filled or filled |
| accepted | reject | rejected |
| partially filled | fill | partially filled or filled |
| partially filled | reject | rejected |

A fill leads to partially filled while quantity remains, and to filled when none does. Its quantity must be positive and at most what remains. Filled and rejected are final. A provider may skip the acceptance.

A rejection after a partial fill ends the order as rejected, and the earlier fills stay valid. So read `filled`, not the state, to learn how much was traded.

## Path of a request

1. `place(adapter, request)` checks its input and submits an `order_requested` event, with the present time of the `clock`. A plugin can also submit the event to the `sink` itself, under its own name.
2. When the event is delivered, the engine creates the order and runs the risk checks. So requests are handled in the order of their events.
3. A refused order is rejected. Otherwise it is approved.
4. The engine reads `orders` of the module named `adapter`. When there is none, the order is rejected as not sent.
5. The order is marked sent, and then `send` is called, all before the next event is delivered.
6. The adapter submits each result as an event, and the engine applies it to the order. One submitted during `send` is delivered after the request's event has reached every subscriber.
7. `order(id)` returns the present `OrderStatus`: `id`, `quantity`, `state`, `filled`, `remaining` and `rejection_reason`.

`place` returns after the request and the results submitted during `send` have been handled. Only when a subscriber calls it during a delivery does it return earlier, before the order exists, because the new event waits for its turn.

## Risk checks

A check is a callable that takes the `OrderRequest` and returns `None` to approve it, or the reason to refuse it. The engine gets the checks in its constructor and runs them in that order until one refuses. With no checks, every order is approved. A check that raises also refuses the order. A check may depend only on the request, fixed settings, the `Clock` and state built from events, so that a replay repeats its answer. `execution/` provides `max_quantity(limit)` and `allowed_symbols(symbols)`.

## Result events

| Type | Effect on the order |
| --- | --- |
| `order_accepted` | accept |
| `order_filled` | fill by `quantity`; a `fill_id` already counted for this order changes nothing |
| `order_rejected` | reject with `reason` |

A result for an unknown order, or one that the order's state does not allow, is logged as a warning and changes nothing. A rejection made by the engine itself, such as by a risk check, is not an event. Only `order(id)` tells it.

`ExampleAdapter` takes orders when its constructor gets a provider: a callable that takes a raw order and returns the raw replies. Its `send` calls the provider and submits the replies before it returns. `adapters/example.py` describes the raw formats.

A fill carries no fee. The provider bills fees in its account statements, and `ExampleAdapter.fetch_statement()` submits each as an `order_fee` event (see [data-engine.md](data-engine.md)). The engine ignores it.

## Order of modules

Add the modules to the kernel in this order:

1. The data engine.
2. The execution engine, which subscribes when it starts. Subscribers added after it see each result already applied to the order.
3. The other subscribers.
4. The adapters.

Call `place` after `Kernel.start()` has returned.

```python
from decimal import Decimal

from adapters import ExampleAdapter
from core import Kind, OrderRequest, Side
from data import DataEngine
from execution import ExecutionEngine, OrderState, allowed_symbols, max_quantity
from kernel import Kernel
from registry import Registry


def provider(order):  # the invented provider: accepts and fills every order
    reply = {"ref": order["ref"], "ems": 1767323045006}
    yield {**reply, "st": "ACK"}
    yield {**reply, "st": "DONE", "xid": "f1", "tkr": order["tkr"], "dir": order["dir"],
           "px": "10.25", "vol": order["vol"], "ccy": "USD"}


registry = Registry()
registry.register(Kind.ADAPTER, "example", lambda: ExampleAdapter([], provider))

execution = ExecutionEngine([max_quantity(Decimal("100")), allowed_symbols({"ABC"})])
kernel = Kernel(registry)
kernel.add(DataEngine())
kernel.add(execution)
kernel.add_registered(Kind.ADAPTER, "example")
kernel.start()

execution.place("example", OrderRequest("order-1", "ABC", Side.BUY, Decimal("10")))
assert execution.order("order-1").state is OrderState.FILLED
kernel.stop()
```

## Errors

- `place` raises `ValueError`, and submits nothing, when the order id was used before, the side is not a `Side`, the quantity is not positive and finite, or a field does not fit the event schema. It raises `RuntimeError` when the engine is not started. A later problem with the order does not raise.
- An `order_requested` event with a used id, an unknown side or a quantity that is not positive is logged as a warning and changes nothing. The same goes for one that arrives after the engine has stopped.
- `order` raises `KeyError` for an unknown id.
- When `send` raises, the outcome is unknown. The engine logs the error, the order stays open and still takes results, and it is never sent again automatically.
- A reply that `ExampleAdapter` can't translate makes `send` raise `AdapterError`. Nothing is submitted for that reply, and the replies after it are not read. Results before it are still delivered.

## Replay

Orders and the counted fills are kept in memory only. Replaying a recording into a new engine with the same risk checks rebuilds them, because it holds the requests and their results. [data-engine.md](data-engine.md) has the steps. Stand-ins that send nothing replace the adapters. Without its stand-in, an order that was sent live is rejected as not sent.

What modules submit during a replay is dropped. So `place` creates no order then, and a subscriber that places an order again does not double it: the recorded request creates it.

## Milestone M3 summary

M3 delivers order execution: `OrderRequest` and `OrderSink` in `core/`; the result events in `data/`; the order state machine, the engine and the risk checks in `execution/`; and order handling in the example adapter. The tests are `test/test_execution.py` and `test/test_adapters_orders.py`, with the contract and schema parts in `test/test_core.py` and `test/test_data.py`. There are no adapters for real providers yet.
