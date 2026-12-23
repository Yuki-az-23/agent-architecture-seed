# Journal

`journal/` keeps the lines of a recording in an append-only, chained file, which shows later changes and rebuilds the state after a crash. The writer and the reader do not interpret the lines; the [audit query](#audit-query) does. The package imports no other subsystem.

## Use

The writer fits as `record` of `DataEngine`, and the reader as `recording` of `Runtime.run` (see [runtime-parity.md](runtime-parity.md)). Here `start_up` is the function described there:

```
with JournalWriter("run-1.journal") as journal:   # a new file for each run
    start_up(Mode.LIVE, journal).run()
    head = journal.head                           # keep this somewhere else

start_up(Mode.REPLAY).run(read("run-1.journal", expected=head))
```

- `JournalWriter(path)` creates the file. A file that exists raises `FileExistsError` and stays unchanged.
- `write(line)` appends one record, and returns after it is flushed and synced to disk. There is no method to change or remove a record.
- After a failed write every further write raises `RuntimeError`, because the file may end in half a record. The data engine writes before it delivers, so an event that can't be written is not delivered, and an order whose request or approval can't be written is not sent.
- `head` is `Head(count, hash)`: the number of records and the last hash.
- One writer writes one file. It does not lock: the data engine already calls it from one thread at a time.

## Format

One record is one line of ASCII JSON, ended by a line feed, with the keys in this order:

```
{"place": 1, "line": "<the original line>", "hash": "<64 hex digits>"}
```

`place` counts from 1. `line` is the written text, with its own line end escaped. `hash` is SHA-256 over the UTF-8 bytes of: the hash of the record before (64 zeros for the first), the place in decimal, a line feed, and the line.

## Reading

`read(path, expected=None)` checks the whole file before it returns, so nothing is replayed from a journal that fails. It holds the whole journal in memory.

- A changed, removed, inserted or swapped record raises `JournalError`, whose `place` is the first bad record. A record must match the written bytes exactly.
- With `expected`, the journal must hold at least `expected.count` records, and record number `expected.count` must have `expected.hash`. Otherwise `JournalError` names the first missing place, or `expected.count` when the hash differs.
- A last line without its line end is not reported as a change. The result gives its place as `incomplete` (else `None`) and leaves it out.

**Records cut off at the end are not detected without the expected head**: what is left is a valid chain. Keep the head outside the journal file, where whoever can change the file can't change it.

## Recovery

1. `journal = read(path, expected=head)`, with the latest head that was kept.
2. Look at `journal.incomplete`. A value means that the last write was cut short.
3. Replay with the settings of the live run: `start_up(Mode.REPLAY).run(journal)`.

The replay rebuilds the state after the last complete record. An event is recorded before it is delivered, so this can include an event that the live run had not yet handled. An order whose request is recorded and whose decision is not was never sent, and stays created. One whose approval is recorded and whose results are not stays open and is not sent again (see the package docstring of `core/`). It may or may not have reached the provider, so check there.

## Limits

- Someone who can rewrite the whole file and also the kept head is not detected. The hashes use no secret key.
- Records after the expected head are checked by the chain alone, so cutting some of them off is not detected.
- Continuing a live run in the same journal is not covered. The writer only creates new files.
- A write whose sync failed can leave a complete record. A replay then delivers an event that the live run did not.
- The file is not repaired. A crash that leaves other damage than a missing line end, such as a block of zeros followed by a line feed, is reported as a change.
- The journal holds only what is written to it. Settings such as risk checks and opening balances are not in it.

## Audit query

`explain(path, order_id, expected=None)` answers why an order was sent or not, and what came of it. It checks the journal as `read` does, only reads it, and runs no engine. It returns an `Explanation`, whose `records` are immutable `Record` values in recorded order, and whose text (`str`) is for a person. When its `incomplete` is set, as in `read`, the record that was cut short is missing from the answer.

The records are:

- The request that created the order, and the chain of causes before it, back to an event without a recorded cause. A request without one, as from start-up code, is itself the first event. No link is guessed.
- The decision, with its reason when the order was refused or not sent. An order without a recorded decision was never sent. The query then shows the first request with the id.
- Every acceptance, fill, fee and rejection that names the order's id and was recorded after the request, however late it arrived. A repeated report appears each time.

Other records are left out, including those of other orders with the same cause and a second request with the same id. The exception is the chain of causes: when a plugin ordered because of another order's fill, the chain holds that fill and what led to it. An id without a request raises `UnknownOrderError`.

A plugin orders on a trade here, and the query explains the order:

```python
import tempfile
from decimal import Decimal
from functools import partial
from pathlib import Path

from adapters import ExampleAdapter, StandIn
from core import Kind, Plugin
from data import DataEngine
from execution import ExecutionEngine, max_quantity
from journal import JournalWriter, explain
from kernel.runtime import Mode, Runtime
from registry import Registry


class Buyer(Plugin):
    name = "buyer"

    def start(self, context):
        self.sink, self.clock = context.read("data", "sink"), context.read("data", "clock")
        context.read("data", "stream").subscribe(self.receive)

    def stop(self):
        pass

    def receive(self, event):
        if event.type == "trade":
            self.sink.submit("order_requested", self.name, self.clock.now(), {
                "adapter": "example", "order_id": "order-1", "symbol": "ABC", "side": "buy", "quantity": Decimal("10"),
            })


def provider(order):  # the invented provider: fills every order
    yield {"ref": order["ref"], "ems": 1767323045006, "st": "ACK"}
    yield {"ref": order["ref"], "ems": 1767323045006, "st": "DONE", "xid": "f1",
           "tkr": order["tkr"], "dir": order["dir"], "px": "20", "vol": order["vol"], "ccy": "USD"}


def statement():  # it bills the fee of the fill later
    fee = {"ref": "order-1", "xid": "f1", "fid": "c1", "amt": "0.5", "ccy": "USD", "ems": 1767323045006}
    return {"ems": 1767323045006, "fees": [fee], "pos": [], "bal": [], "exp": []}


def live(modules):
    modules["example"].feed()
    modules["example"].fetch_statement()


trades = [{"tkr": "ABC", "px": "21", "vol": "1", "ems": 1767323045000}]
registry = Registry()
registry.register(Kind.PLUGIN, "buyer", Buyer)
registry.register(Kind.ADAPTER, "example", lambda: ExampleAdapter(trades, provider, statement))
stand_ins = Registry()
stand_ins.register(Kind.ADAPTER, "example", lambda: StandIn("example", takes_orders=True))

with tempfile.TemporaryDirectory() as folder:
    path = Path(folder) / "run-1.journal"
    with JournalWriter(path) as journal:
        Runtime(
            Mode.LIVE,
            registry=registry,
            stand_ins=stand_ins,
            data=partial(DataEngine, journal),
            subscribers=[lambda: ExecutionEngine([max_quantity(Decimal("100"))])],
            plugins=["buyer"],
            adapters=["example"],
            live=live,
        ).run()
        head = journal.head
    explanation = explain(path, "order-1", expected=head)

assert [record.type for record in explanation.records] == [
    "trade", "order_requested", "order_approved", "order_accepted", "order_filled", "order_fee",
]
assert explanation.records[1].cause == explanation.records[0].sequence
assert explanation.records[-1].data["amount"] == "0.5"
print(explanation)
```

## Milestone M6 summary

M6 delivers the journal and the audit trail: the chained writer and checking reader in `journal/`, from which a replay rebuilds the state after a crash; order decisions as recorded events, with the cause of every event, in `core/`, `data/` and `execution/`; and the audit query in `journal/query.py`. The tests are `test/test_journal.py`, `test/test_journal_recovery.py`, `test/test_journal_decisions.py` and `test/test_journal_query.py`. There are no adapters for real providers yet.
