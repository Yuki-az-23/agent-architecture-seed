"""The interfaces of the core contract. See the package docstring for the rules."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import Enum
from types import MappingProxyType


class Kind(Enum):
    """The two kinds of part that can be registered, each under a name.

    Callers can rely on there being no other kind.
    """

    ADAPTER = "adapter"
    PLUGIN = "plugin"


class Context(ABC):
    """What a module receives in `start`: its access to the shared state.

    A context belongs to one module. The implementer must store what that
    module publishes under the module's own name, so each value has one writer.
    """

    @abstractmethod
    def publish(self, key: str, value: object) -> None:
        """Set `key` under the receiving module's own name, replacing its earlier value."""

    @abstractmethod
    def read(self, module: str, key: str) -> object:
        """Return what the module named `module` published as `key`.

        Raise `KeyError` when it has published no such value.
        """


class Module(ABC):
    """A part of the program that can be started and stopped.

    An implementer must provide `name`, `start` and `stop`. A class that lacks
    one of them can't be instantiated.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """The name the module's shared state is published under. It must never change."""

    @abstractmethod
    def start(self, context: Context) -> None:
        """Begin work. Use `context` for all shared state, and raise if starting fails."""

    @abstractmethod
    def stop(self) -> None:
        """End work and release everything `start` acquired."""


class Adapter(Module):
    """A module that is the boundary to an outside provider.

    An implementer must keep everything specific to the provider inside the
    adapter: it translates raw provider data into canonical fields and submits
    those to an `EventSink`. Callers can rely on the `Module` methods only.
    """


class Plugin(Module):
    """A module that extends the project's own logic.

    An implementer must not talk to an outside provider, which is an adapter's
    job. Callers can rely on the `Module` methods only.
    """


@dataclass(frozen=True)
class Event:
    """Something that happened, in the project's canonical form.

    Only the data engine creates events for delivery. Receivers can rely on an
    event never changing, and on a replayed event being equal to the recorded
    one, `sequence` included. `data` is a read-only copy of the mapping passed
    in. The copy is shallow, so its values must be immutable themselves, such
    as a tuple instead of a list.
    """

    type: str
    """Which canonical event this is. It decides the fields in `data`."""

    source: str
    """The name of the module that submitted it."""

    time: datetime
    """When it happened, with a time zone. It need not increase.

    The provider tells it, or for an order request or a decision its submitter.
    """

    sequence: int
    """Its place in the one order of all events: one more than the event before it."""

    data: Mapping[str, object] = field(hash=False)
    """The canonical fields. Never raw provider data."""

    def __post_init__(self) -> None:
        object.__setattr__(self, "data", MappingProxyType(dict(self.data)))


class EventSink(ABC):
    """Where modules submit canonical fields. The data engine implements it.

    Adapters submit what a provider tells them. Any module may submit a request
    to place an order, which is the only way to place one. The execution engine
    alone also submits its decisions about orders. Modules other than adapters
    submit nothing else.

    Raw provider data ends before this interface: a caller must already have
    translated the provider's names, units and formats into canonical ones.
    """

    @abstractmethod
    def submit(self, type: str, source: str, time: datetime, data: Mapping[str, object]) -> None:
        """Turn the fields, which mean the same as in `Event`, into the next event.

        The implementer must check the fields against the schema of `type`,
        and refuse values in `data` that are not immutable. It raises
        `ValueError` for invalid fields, which then use up no sequence number
        and reach no subscriber. Otherwise it gives the event the next
        sequence number, records it with its cause when a recording is kept,
        and then delivers it as `EventStream` describes. When recording fails
        it raises that error, and the event is not delivered either.

        A caller can rely on every subscriber having received the event when
        this returns. The exception is a call made by a subscriber while it
        receives an event: the new event is recorded at once but delivered
        after the current one has reached every subscriber, so this may return
        before the delivery.

        During a replay the implementer must check the fields as always and
        then drop them, because only the recording says what happened. It
        does not tell the caller, which must not depend on the mode.
        """


class EventStream(ABC):
    """Where modules subscribe to events. The data engine implements it.

    The implementer must deliver events synchronously, one at a time, in the
    order of their sequence numbers. Each event reaches every subscriber, in
    the order they subscribed, before the next event is delivered. A replay
    must deliver the recorded events in this same way.
    """

    @abstractmethod
    def subscribe(self, receive: Callable[[Event], None]) -> None:
        """Call `receive` with each event whose delivery begins after this call.

        Earlier events are not repeated. `receive` holds up all other
        subscribers while it runs, so it must return soon, and it must handle
        its own errors instead of raising.
        """


class Clock(ABC):
    """Where modules read the present time, instead of reading the system time directly.

    The data engine publishes it as `clock` in its `Context`.
    """

    @abstractmethod
    def now(self) -> datetime:
        """Return the project's present time, in UTC and with that time zone set.

        While an event is delivered, this is the time recorded when the data
        engine accepted that event, live and in a replay. It is the same for
        every call until the delivery ends, and it is not `Event.time`.

        Between deliveries, when no accepted event waits for its delivery
        either, it is the computer's present time when live. In a replay it is
        still the recorded time of the last event delivered, and before the
        first one it is the start of 1970.

        It never goes backwards while the program runs, but it can repeat, even
        for different events. When the computer's clock is set back, the
        implementer must keep returning and recording the latest time it gave
        until the computer's clock has passed it.
        """


class Side(Enum):
    """Whether an order buys or sells."""

    BUY = "buy"
    SELL = "sell"


@dataclass(frozen=True)
class OrderRequest:
    """What the execution engine asks an adapter to trade. It never changes.

    What becomes of the order is not kept here. Only events tell it.
    """

    id: str
    """The project's own id for the order, never used for another. Every result names it."""

    symbol: str
    """What to trade, by the same canonical name as in events."""

    side: Side

    quantity: Decimal
    """How much to trade. The caller must make it positive and finite."""

    limit_price: Decimal | None = None
    """The worst price allowed, or `None` when any price is."""


class OrderSink(ABC):
    """Where the execution engine hands over orders. An adapter that can trade offers it.

    The adapter publishes it as `orders` in its `Context`, and the execution
    engine reads it by the adapter's name when it decides about an order. A
    `KeyError` from that read means that the order is not sent. In a replay the
    adapter's stand-in offers it (see the package docstring).
    """

    @abstractmethod
    def send(self, order: OrderRequest) -> None:
        """Hand `order` over, to be placed with the provider.

        The implementer must report every acceptance, fill, rejection and fee
        by submitting an event to the `EventSink`, and in no other way. Each
        event names the order's id. A fill also has its own fill id, which
        stays the same when the fill is reported again, so that a repeat can
        be recognised. It carries all that computing a position needs, and the
        currency of its price, but no fee.

        Each fee is an event of its own. It names its fill by the order's id
        and the fill id, and carries its amount and its currency, which can
        differ from the currency of the price. A positive amount is paid, a
        negative one is a rebate. A fee also has its own fee id, which no other
        fee of that fill has. It stays the same when the fee is reported again,
        so that the fee counts once. A fee can arrive at any time after its
        fill, and a fill can have several fees or none. The implementer must
        not guess a fee it does not know: it reports the fee once the provider
        has told it.

        Returning does not mean that the order was accepted. The caller calls
        this after submitting its approval without an error, and while the
        request's event is being delivered, so a result
        submitted meanwhile is delivered after that event has reached every
        subscriber. The implementer holds up all other subscribers, so it must
        return soon. It must not wait here for another thread that submits an
        event, because that thread waits for the delivery to end.

        An exception means that the outcome is unknown: the order may have
        been placed. The caller must keep it open, still take results for it,
        and never send it again automatically. An implementer that knows the
        order was not placed must report a rejection instead of raising.
        """
