"""The adapter for an invented provider, as an example. It needs no network.

A raw message is one trade: `tkr` is the symbol, `px` the price and `vol` the
quantity, each a `str`, and `ems` is the time in whole milliseconds since the
Unix epoch, an `int`. Other fields are ignored.

The provider takes a raw order as a `dict`: `ref` is the order's id, `tkr` the
symbol, `dir` is `B` to buy or `S` to sell, `vol` the quantity and `lim` the
limit price, each a `str`. `lim` is left out when any price is allowed.

It answers with raw replies. Each has `ref`, a `str`, `st`, a `str` that says
what happened, and `ems`. Which other fields it has depends on `st`:

- `ACK`, accepted: none.
- `PART` or `DONE`, partly or completely filled: `xid` is the id of the fill,
  and `tkr`, `dir`, `px` and `vol` describe this fill alone. Each is a `str`.
- `NO`, rejected: `why` is the reason, a `str`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from core import Adapter, Context, EventSink, OrderRequest, OrderSink, Side

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_DIRECTIONS = {Side.BUY: "B", Side.SELL: "S"}
_SIDES = {direction: side.value for side, direction in _DIRECTIONS.items()}

Provider = Callable[[dict[str, str]], Iterable[object]]
"""The invented provider: it takes a raw order and gives its raw replies."""


class AdapterError(ValueError):
    """The adapter `adapter` refused a raw message."""

    def __init__(self, adapter: str, problem: str) -> None:
        super().__init__(f"adapter {adapter!r} refused a message: {problem}")
        self.adapter = adapter


class ExampleAdapter(Adapter, OrderSink):
    """The module `example`. It must start after the data engine."""

    name = "example"

    def __init__(self, messages: Iterable[object], provider: Provider | None = None) -> None:
        """Feed the trades in `messages`. Take orders only when there is a `provider`."""
        self._messages = iter(messages)
        self._provider = provider
        self._sink: EventSink | None = None

    def start(self, context: Context) -> None:
        self._sink = context.read("data", "sink")
        if self._provider is not None:
            context.publish("orders", self)

    def stop(self) -> None:
        self._sink = None

    def feed(self) -> None:
        """Submit the messages not yet fed. Call it after the kernel has started.

        The first message that can't be translated raises `AdapterError` and
        is used up, so another call goes on with the message after it.
        """
        if self._sink is None:
            raise RuntimeError(f"adapter {self.name!r} can't feed while it is not started")
        for message in self._messages:
            time, data = self._translate(message)
            self._sink.submit("trade", self.name, time, data)

    def send(self, order: OrderRequest) -> None:
        """Give `order` to the provider and submit each of its replies as an event.

        A reply that can't be translated raises `AdapterError`. Nothing is
        submitted for it, and the replies after it are not read.
        """
        if self._sink is None or self._provider is None:
            raise RuntimeError(f"adapter {self.name!r} takes orders only while started with a provider")
        raw = {"ref": order.id, "tkr": order.symbol, "dir": _DIRECTIONS[order.side], "vol": str(order.quantity)}
        if order.limit_price is not None:
            raw["lim"] = str(order.limit_price)
        for reply in self._provider(raw):
            event_type, time, data = self._translate_reply(reply)
            self._sink.submit(event_type, self.name, time, data)

    def _translate(self, message: object) -> tuple[datetime, dict[str, object]]:
        """Return the time and the canonical fields of a trade, or raise `AdapterError`."""
        self._check(message, ("tkr", str), ("px", str), ("vol", str), ("ems", int))
        data = {
            "symbol": message["tkr"],
            "price": self._number(message, "px"),
            "quantity": self._number(message, "vol"),
        }
        return self._time(message), data

    def _translate_reply(self, reply: object) -> tuple[str, datetime, dict[str, object]]:
        """Return the type, time and canonical fields of a reply, or raise `AdapterError`."""
        self._check(reply, ("ref", str), ("st", str), ("ems", int))
        status = reply["st"]
        data: dict[str, object] = {"order_id": reply["ref"]}
        if status == "ACK":
            event_type = "order_accepted"
        elif status == "NO":
            self._check(reply, ("why", str))
            event_type = "order_rejected"
            data["reason"] = reply["why"]
        elif status in ("PART", "DONE"):
            self._check(reply, ("xid", str), ("tkr", str), ("dir", str), ("px", str), ("vol", str))
            if reply["dir"] not in _SIDES:
                raise AdapterError(self.name, f"field 'dir' is unknown: {reply['dir']!r}")
            event_type = "order_filled"
            data.update(
                fill_id=reply["xid"],
                symbol=reply["tkr"],
                side=_SIDES[reply["dir"]],
                price=self._number(reply, "px"),
                quantity=self._number(reply, "vol"),
            )
        else:
            raise AdapterError(self.name, f"field 'st' is unknown: {status!r}")
        return event_type, self._time(reply), data

    def _check(self, message: object, *fields: tuple[str, type]) -> None:
        """Raise `AdapterError` unless `message` is a mapping with these fields and types."""
        if not isinstance(message, Mapping):
            raise AdapterError(self.name, "it is not a mapping")
        for field, kind in fields:
            if field not in message:
                raise AdapterError(self.name, f"field {field!r} is missing")
            if type(message[field]) is not kind:
                raise AdapterError(self.name, f"field {field!r} must be {kind.__name__}")

    def _number(self, message: Mapping[str, object], field: str) -> Decimal:
        try:
            number = Decimal(message[field])
        except InvalidOperation:
            number = None
        if number is None or not number.is_finite():
            raise AdapterError(self.name, f"field {field!r} is not a finite number: {message[field]!r}")
        return number

    def _time(self, message: Mapping[str, object]) -> datetime:
        try:
            return _EPOCH + timedelta(milliseconds=message["ems"])
        except OverflowError:
            raise AdapterError(self.name, f"field 'ems' is out of range: {message['ems']}") from None
