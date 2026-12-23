# Execution engine

The execution engine in `execution/` queues place-order commands, checks their risk, hands approved orders to an adapter, and follows each order through its result events.

## Contract

The interfaces live in `core/`:

- An `OrderRequest` is what to trade: `id`, `symbol`, `side`, `quantity` and `limit_price` (`None` allows any price). It can't be changed.
- An `OrderSink` is where the engine hands over orders: `send(order)`. An adapter that can trade publishes it as `orders`.
- Results come back only as events submitted to the `EventSink` (see [data-engine.md](data-engine.md)).

`ExecutionEngine` is a module named `execution`. Start-up code calls its `place`, `handle_next` and `order` methods.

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

## Path of a command

1. `place(adapter, request)` queues the command. The order is created, and nothing is sent.
2. `handle_next()` takes the oldest command, in the caller's thread, and runs the risk checks. It returns `False` when the queue is empty.
3. A refused order is rejected. Otherwise it is approved.
4. The engine reads `orders` of the module named `adapter`. When there is none, the order is rejected as not sent.
5. The order is marked sent, and then `send` is called, because results can arrive during the call.
6. The adapter submits each result as an event, and the engine applies it to the order.
7. `order(id)` returns the present `OrderStatus`: `id`, `quantity`, `state`, `filled`, `remaining` and `rejection_reason`.

## Risk checks

A check is a callable that takes the `OrderRequest` and returns `None` to approve it, or the reason to refuse it. The engine gets the checks in its constructor and runs them in that order until one refuses. With no checks, every order is approved. A check that raises also refuses the order. `execution/` provides `max_quantity(limit)` and `allowed_symbols(symbols)`.

## Result events

| Type | Effect on the order |
| --- | --- |
| `order_accepted` | accept |
| `order_filled` | fill by `quantity`; a `fill_id` already counted for this order changes nothing |
| `order_rejected` | reject with `reason` |

A result for an unknown or not yet sent order, or one that the order's state does not allow, is logged as a warning and changes nothing. A rejection made by the engine itself, such as by a risk check, is not an event. Only `order(id)` tells it.

`ExampleAdapter` takes orders when its constructor gets a provider: a callable that takes a raw order and returns the raw replies. Its `send` calls the provider and submits the replies before it returns. `adapters/example.py` describes the raw formats.

A fill carries no fee. The provider bills fees in its account statements, and `ExampleAdapter.fetch_statement()` submits each as an `order_fee` event (see [data-engine.md](data-engine.md)). The engine ignores it.

## Order of modules

Add the modules to the kernel in this order:

1. The data engine.
2. The execution engine, which subscribes when it starts. Subscribers added after it see each result already applied to the order.
3. The other subscribers.
4. The adapters.

Call `place` and `handle_next` after `Kernel.start()` has returned.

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
while execution.handle_next():
    pass
assert execution.order("order-1").state is OrderState.FILLED
kernel.stop()
```

## Errors

- `place` raises `ValueError`, and queues nothing, when the order id was used before or the quantity is not positive and finite.
- `handle_next` raises `RuntimeError` when the engine is not started. A problem with the order does not raise.
- `order` raises `KeyError` for an unknown id.
- When `send` raises, the outcome is unknown. The engine logs the error, the order stays open and still takes results, and it is never sent again automatically.
- A reply that `ExampleAdapter` can't translate makes `send` raise `AdapterError`. Nothing is submitted for that reply, and the replies after it are not read. Results before it have been delivered.

Orders, the queue and the counted fills are kept in memory only. Replaying a recording does not rebuild them, because commands are not recorded.

## Milestone M3 summary

M3 delivers order execution: `OrderRequest` and `OrderSink` in `core/`; the result events in `data/`; the order state machine, command queue and risk checks in `execution/`; and order handling in the example adapter. The tests are `test/test_execution.py` and `test/test_adapters_orders.py`, with the contract and schema parts in `test/test_core.py` and `test/test_data.py`. There are no adapters for real providers yet.
