"""The contract every module, adapter and plugin follows.

Registration is explicit: the program's start-up code creates a registry
object, registers a factory for each adapter and plugin by kind (`Kind`) and
name, one line each, and hands the registry to the kernel. Importing a file
registers nothing, and nothing is discovered by scanning. So the parts and
their order stay visible, and each test can have its own registry.

Shared state has one writer per value: a module writes shared state only under
its own name, and can read what any module published (`Context`).

Events pass through the data engine. An adapter translates raw provider data
into canonical fields and submits them (`EventSink`). The data engine checks
and numbers them, and delivers each `Event` to all subscribers in one order
(`EventStream`). It publishes both interfaces in its `Context`, where other
modules read them, so it must start before them. A module that must not miss
an event must subscribe before the adapters start.

A request to place an order is itself an event, whether a person or a plugin
makes it. A module submits it to the `EventSink`, with the name of the adapter
and every field of the `OrderRequest`, so it is numbered and recorded like all
other events. There is no other path to an adapter. The execution engine handles
the request at the moment its event is delivered: it runs the risk checks,
submits its decision and, when that approves, hands the order to the adapter
before the next event is delivered. A request with an order id that was used
before changes nothing. No request may be submitted before every module has
started, because its adapter could still be missing.

A decision about an order is an event of its own too. The execution engine
submits it to the `EventSink`, and there is no other path to the record. Each
request that creates an order gets one decision: approved, refused by the risk
checks, or not sent because no adapter of that name takes orders. It names the
order's id and, unless it approves, the reason. Its event type is not one that
adapters use, so it can't be mistaken for a provider's answer. A request that
creates no order, because its id was used before or a field is invalid, gets no
decision. A hand-over that raises adds none: the order keeps its approval and
stays open.

The decision is recorded before the order is handed over. When recording it
fails, the order is not handed over, then or later, and stays undecided. So an
order without a recorded approval was never sent, and one with an approval may
have been.

Only delivered events change an order, live and in a replay: the request creates
it undecided, the decision makes it sent or rejected, and the results do the
rest. What the execution engine works out while it handles the request does not
change the order until the decision is delivered.

The data engine records the cause of every event beside it: the number of the
event during whose delivery it was submitted, or explicitly none when it was
submitted between deliveries, as by start-up code. No module names a cause, and
receivers don't see it, so nothing can depend on it. The cause of a decision is
thus its request, and the cause of a request is the event that its submitter was
receiving. A result can arrive at any time, so the order's id links it to the
order, not its cause.

An adapter that can trade publishes an `OrderSink` as `orders` in its `Context`
when it starts. The execution engine reads it by the adapter's name when it
decides about an order, not when it starts, because the adapters start later. Results
return only as events: the adapter submits every acceptance, fill, rejection and
fee to the `EventSink`. When the hand-over raises, the outcome is unknown: the
order stays open and is never sent again automatically, so nothing is ordered
twice by accident.

The program runs live or replays a recording. In a replay the orders,
decisions and results come from the recording alone, each at its old place among
the events. The execution engine handles a recorded request as it did live, risk checks
included, so a check may depend only on the request, on fixed settings, on the
`Clock` and on state built from events. What a module submits during a replay is
dropped, because only the recording says what happened. So a plugin that requests
an order again does not place it twice, and one that now decides differently
changes nothing.

The decision that the execution engine submits again is dropped in the same way:
the recorded one counts, even if a check now answers differently. When the
recording ends after a request and before its decision, as after a crash, the
replay shows the order as undecided and not sent, because it never was. When it
ends after an approval, the order is open, because it may have reached the
provider.

No real adapter runs in a replay. A stand-in under the same name replaces each
one and never contacts a provider. It publishes an `OrderSink` exactly when the
real one did, so the same requests find an adapter. It takes each order without
raising, sends nothing and submits nothing, because the results come from the
recording. An order whose hand-over raised live stays open in the replay too,
until a recorded result says otherwise.

The mode, live or replay, is chosen once, by the start-up part in `kernel/`. It
picks the real adapters or their stand-ins, and whether events come from the
adapters or from a recording. It receives the parts as factories, so it imports
no subsystem. No other module may ask which mode is running or depend on it.

A module learns the present time only from the `Clock`, which the data engine
publishes as `clock` in its `Context`, beside `sink` and `stream`. No module may
read the system time directly: only the implementation of the `Clock` does. An
adapter may still use the times its provider tells. The data engine reads the
live clock once for each event it accepts and records that time beside the
event, apart from `Event.time`. While the event is delivered, the clock stands
still at that recorded time, live and in a replay, so a decision based on it
repeats exactly. Between deliveries the modes differ (`Clock.now`), so a module
may use a time it reads then only as the time of an event it submits.

Positions and balances come from the recorded fills and fees alone. A fill
carries the currency of its price, and a symbol at one provider always settles
in one currency. A fee is an event of its own, because a provider can bill it
later than the fill (`OrderSink.send`). Until a fee arrives, cash and profit are
without it, and an adapter must not guess a fee it does not know. Deposits,
withdrawals, funding and currency conversion are not covered.

A provider's own account figures only serve to check that state and never
change it. They reach other modules by one path: the adapter submits them to
the `EventSink`, so they are recorded and replayed like all other events, and
every comparison can be repeated. The `source` of the events, which is the
adapter's name, tells whose account it is. One snapshot of the account is a
group of events: one for each figure, then a closing event with the number of
figures. All carry the same snapshot id, which that source never uses again. A
snapshot is complete when its closing event arrives and that many of its figures
came before it. Otherwise it is incomplete, and a receiver must not compare it.

A complete snapshot lists every position and balance that is not zero, so an
absent one is zero, and a snapshot without figures is an empty account. Exposure
and profit and loss are listed only when the provider reports them, so an absent
one is unknown, not zero.

A receiver compares a complete snapshot with the fills and fees that arrived
before its closing event. So the adapter must submit every fill and fee that the
figures contain before the closing event, and every one that is newer than the
figures after it. It holds back a newer one that it learns of in between, even
as the result of an order, and submits it as soon as the snapshot is closed or
given up. The adapter must give a snapshot up, by never closing it, when it can't
list all the figures, has already submitted a newer fill or fee, or can't tell
whether the figures contain one. It can then start again with new figures and a
new snapshot id. The one exception is a fee that the provider has charged but
not yet told: the adapter does not guess it, and it shows as a difference.

This package holds only interfaces and the immutable values they pass on, and
names no provider.
"""

from core.contract import (
    Adapter,
    Clock,
    Context,
    Event,
    EventSink,
    EventStream,
    Kind,
    Module,
    OrderRequest,
    OrderSink,
    Plugin,
    Side,
)

__all__ = [
    "Adapter",
    "Clock",
    "Context",
    "Event",
    "EventSink",
    "EventStream",
    "Kind",
    "Module",
    "OrderRequest",
    "OrderSink",
    "Plugin",
    "Side",
]
