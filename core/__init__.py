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

Orders go straight to an adapter, and results return only as events. An
adapter that can trade publishes an `OrderSink` as `orders` in its `Context`.
The execution engine reads it by the adapter's name when it sends an order,
not when it starts, because the adapters start later. The adapter submits every
acceptance, fill, rejection and fee to the `EventSink`, so they are numbered,
recorded and replayed like all other events. A result can arrive before the
hand-over returns. When the hand-over raises, the outcome is unknown: the order
stays open and is never sent again automatically, so nothing is ordered twice
by accident.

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
