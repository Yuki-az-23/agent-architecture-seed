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
