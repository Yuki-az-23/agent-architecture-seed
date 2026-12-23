# Data engine

The data engine in `data/` turns what modules submit into events, and delivers them to all subscribers in one order. It can record them and replay the recording.

## Contract

The interfaces live in `core/`:

- An `Event` is something that happened, in canonical form. It can't be changed.
- An `EventSink` is where modules submit: `submit(type, source, time, data)`.
- An `EventStream` is where modules subscribe: `subscribe(receive)`.
- A `Clock` is where modules read the present time: `now()`.

`DataEngine` implements `EventSink`, `EventStream` and `Clock`. It is a module named `data`, and in `start` it publishes itself as `sink`, `stream` and `clock`. Adapters and subscribers reach it through `Context` and need no import from `data/`.

## Event schema

Every event has these attributes:

| Attribute | Meaning |
| --- | --- |
| `type` | Which canonical event it is. It decides the fields in `data`. |
| `source` | The name of the module that submitted it, a non-empty `str`. |
| `time` | When it happened, a `datetime` with a time zone. The provider tells it, or for an `order_requested` or a decision its submitter. It need not increase. |
| `sequence` | Its place in the one order. The engine sets it: the first is 1, and each is one more than the one before. |
| `data` | The canonical fields, read-only. |

`data.SCHEMAS`, declared in `data/schema.py`, lists the types:

| Type | Fields in `data` |
| --- | --- |
| `trade` | `symbol` (`str`), `price`, `quantity` (`Decimal`) |
| `quote` | `symbol` (`str`), `bid_price`, `bid_quantity`, `ask_price`, `ask_quantity` (`Decimal`) |
| `order_requested` | `adapter`, `order_id`, `symbol`, `side` (`str`), `quantity`, `limit_price` (`Decimal`) |
| `order_approved` | `order_id` (`str`) |
| `order_refused` | `order_id`, `reason` (`str`) |
| `order_not_sent` | `order_id`, `reason` (`str`) |
| `order_accepted` | `order_id` (`str`) |
| `order_filled` | `order_id`, `fill_id`, `symbol`, `side` (`str`), `price`, `quantity` (`Decimal`), `currency` (`str`) |
| `order_fee` | `order_id`, `fill_id`, `fee_id` (`str`), `amount` (`Decimal`), `currency` (`str`) |
| `order_rejected` | `order_id`, `reason` (`str`) |
| `account_position` | `snapshot_id`, `symbol` (`str`), `quantity` (`Decimal`) |
| `account_balance` | `snapshot_id`, `currency` (`str`), `amount` (`Decimal`) |
| `account_exposure` | `snapshot_id`, `symbol` (`str`), `amount` (`Decimal`) |
| `account_pnl` | `snapshot_id`, `currency` (`str`), `realized`, `unrealized` (`Decimal`) |
| `account_snapshot` | `snapshot_id` (`str`), `figures` (`Decimal`) |

All fields of a type are required, except that `limit_price` may be left out (`OPTIONAL` in `data/schema.py`). No others are allowed, each must have exactly the listed type, and a `Decimal` must be finite. The time zone of `time` is kept as its fixed UTC offset.

An `order_requested` asks the execution engine to place an order with the adapter named `adapter`, and any module may submit it (see [execution-engine.md](execution-engine.md)). Its other fields are those of the `OrderRequest`. Without a `limit_price`, any price is allowed.

`order_approved`, `order_refused` and `order_not_sent` are the decisions about an order. Only the execution engine submits them.

The other `order_` types are the results of an order, which an adapter submits. `order_id` is the `id` of the `OrderRequest`. In a fill, `side` is `buy` or `sell`, `quantity` is that of this fill alone, and `fill_id` stays the same when the fill is reported again. The schema checks only that `side` is a `str`. `currency` is that of the price. An `order_fee` names its fill by `order_id` and `fill_id`; a positive `amount` is paid, a negative one is a rebate.

The `account_` types are a provider's own figures, which only serve as a check. The events of one snapshot share `snapshot_id`, and `account_snapshot` closes it with the number of `figures` before it. The `core` package docstring says when a snapshot is complete and how to compare it.

## From adapter to subscriber

1. An adapter receives raw data in its provider's format.
2. It translates the data into canonical names, units and types, and calls `submit` with its own name as `source`.
3. The engine checks the fields, gives the event the next sequence number, and records it if it has a recording.
4. It calls each subscriber with the event, in the order they subscribed.

Delivery is synchronous, one event at a time, in sequence order. Each event reaches every subscriber before the next one is delivered, and `submit` returns after that. An event submitted by a subscriber is checked, numbered and recorded at once, but delivered after the current one, so that call returns earlier. Another thread that calls `submit` waits until the delivery in progress ends.

A subscriber receives only events whose delivery begins after it subscribed. It holds up the others while it runs, so it must return soon.

`adapters/` holds one example, `ExampleAdapter`, the module `example`. Its provider is invented and needs no network. The adapter takes the raw trades from an iterable given to its constructor. When a provider is also given, it takes orders and submits their results (see [execution-engine.md](execution-engine.md)). `adapters/example.py` describes the raw formats.

Given a source of raw account statements, `fetch_statement()` fetches one and submits its fees and then its figures. Call it like `feed()`, after `Kernel.start()` has returned, from the start-up code and not from a subscriber. Results of orders sent while it submits wait until the snapshot is closed.

## Order of modules

The kernel starts modules in the order they are added (see [kernel.md](kernel.md)). Add them in this order:

1. The data engine, because the others read `sink` and `stream` from it when they start.
2. The subscribers.
3. The adapters. One that submits from `start` would otherwise be missed by the subscribers added after it.

`ExampleAdapter` submits nothing in `start`. Call its `feed()` after `Kernel.start()` has returned, when every module has subscribed.

```python
import io

from adapters import ExampleAdapter
from core import Kind
from data import DataEngine
from kernel import Kernel
from registry import Registry

messages = []  # the provider's raw messages
registry = Registry()
registry.register(Kind.ADAPTER, "example", lambda: ExampleAdapter(messages))

record = io.StringIO()
adapter = registry.create(Kind.ADAPTER, "example")
kernel = Kernel(registry)
kernel.add(DataEngine(record))
# add the subscribers here
kernel.add(adapter)
kernel.start()
adapter.feed()
kernel.stop()
```

The adapter is created with `Registry.create` and added with `add`, not `add_registered`, because the start-up code needs the object to call `feed()`.

## Errors

- A raw trade that `ExampleAdapter` can't translate raises `AdapterError` from `feed()`. It names the adapter and the problem, and nothing is submitted for that message. Messages before it have been delivered. Calling `feed()` again goes on with the message after it.
- `feed()` raises `RuntimeError` when the adapter is not started.
- A raw statement that can't be translated makes `fetch_statement()` raise `AdapterError`, and nothing from it is submitted, its fees included. It raises `RuntimeError` when the adapter is not started or has no source of statements.
- An unknown type or invalid fields make `submit` raise `SchemaError`, a `ValueError` with `event_type` and `field`. The event uses up no sequence number and reaches no subscriber.
- When writing the recording fails, `submit` raises that error. The event is not delivered and its number stays unused.
- A subscriber that raises an `Exception` is logged and stays subscribed. The event still reaches the others, and `submit` does not raise.

## Recording and replay

`DataEngine(record)` writes every accepted event to `record`, a text stream that the caller opens and closes. Each line is one JSON object with `sequence`, `type`, `source`, `time`, `recorded`, `cause` and `data`, in sequence order. `recorded` is the time in UTC at which the engine accepted the event. `Decimal` values are written as strings, so they stay exact.

`cause` is the `sequence` of the event during whose delivery this one was submitted, or `null` when it was submitted between deliveries, as by start-up code. The engine finds it itself: `submit` waits while another thread's event is delivered, so a call during a delivery comes from a receiver of that event, or from an adapter that was handed an order. The cause of a request is thus the event its submitter was receiving, and the cause of a decision is its request. A result can arrive at any time, so its `order_id`, not its cause, links it to the order.

`recorded` and `cause` are not part of the `Event`, so no subscriber sees the cause.

`replay(recording)` delivers the recorded events in the same way as the first time, with their recorded numbers and times, so subscribers receive equal events. To replay a whole recording:

1. Create a new engine with `DataEngine(replaying=True)`, because the recording must continue the engine's sequence.
2. Start a kernel with the engine and the subscribers, without the real adapters. With an execution engine, add a stand-in under the name of each adapter that took orders: it publishes `orders`, and its `send` does nothing.
3. Call `replay` on the engine.

The recording already holds what subscribers submitted in the first run. During a replay their submissions are checked and then dropped, so a subscriber can't add new events to it. An engine made with `replaying=True` drops every submission, also before and after `replay`.

A replay that is itself recorded writes the same lines as the original recording, causes included.

A damaged line, a missing `cause` (as in recordings made before causes were kept), one that is not `null` or the number of an earlier event, a `recorded` time that is missing, malformed, not in UTC (a zoneless one included) or earlier than the one before, or a gap in the sequence raises `RecordingError`, with the line number in `line`. The events on earlier lines have been delivered by then. Open a recording file with `errors="replace"`, so that undecodable bytes are reported by line too. `replay` raises `RuntimeError` when called during a delivery or another replay.

## Clock

`now()` returns a time in UTC. Modules read it instead of the system time.

| When | `now()` |
| --- | --- |
| During a delivery | The `recorded` time of the event being delivered, also when a subscriber submitted further events meanwhile. |
| Between deliveries, live | The present time. |
| Live, after an interrupted delivery (for example by a `KeyboardInterrupt`) left events waiting | The `recorded` time of the first waiting event, without reading `live_time`. The next submission delivers the waiting events first. |
| Between deliveries, in a replay | The `recorded` time of the last event delivered; before the first one, the start of 1970. |

The present time comes from `live_time`, the second argument of `DataEngine`. It defaults to the system time in UTC, which is read nowhere else, and tests pass their own. The engine reads it once for each accepted event, and also for each `now()` between live deliveries. When it goes backwards, the engine keeps giving and recording the latest time until it has passed it.

An engine made with `replaying=True` is in a replay from the start and never reads `live_time`. An engine made without it counts as live until `replay` is called, so a module that reads `now()` before then gets the present time. Therefore always set `replaying=True` for a replay. Without it, the engine stays in replay after `replay` returns until it accepts a submitted event.

## Milestone M2 summary

M2 delivers the data engine: the event interfaces in `core/`; the schema, ordered delivery, recording and replay in `data/`; and an example adapter in `adapters/` that exercises the whole path. The tests are `test/test_core.py`, `test/test_data.py` and `test/test_adapters.py`. There are no adapters for real providers yet.
