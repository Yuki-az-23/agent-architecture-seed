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
  and `tkr`, `dir`, `px` and `vol` describe this fill alone. `ccy` is the
  currency of `px`. Each is a `str`.
- `NO`, rejected: `why` is the reason, a `str`.

A raw account statement is a `dict` with `ems` and these lists of `dict`s:

- `fees`, the fees billed since the last statement: `ref` and `xid` name the
  fill, `fid` is the id of the fee, `amt` the amount (negative for a rebate),
  `ccy` its currency and `ems` when it was billed.
- `pos`, every position that is not zero: `tkr` and `qty`, negative when short.
- `bal`, every balance that is not zero: `ccy` and `amt`.
- `exp`, exposure, which may be left out: `tkr` and `amt`.
- `pnl`, profit and loss, which may be left out: `ccy`, `real` and `unreal`.

`ems` is an `int` as above. The other fields of these entries are each a `str`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from core import Adapter, Context, EventSink, OrderRequest, OrderSink, Side

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_DIRECTIONS = {Side.BUY: "B", Side.SELL: "S"}
_SIDES = {direction: side.value for side, direction in _DIRECTIONS.items()}
# By the statement's list: the event type, then the canonical names of the raw
# text fields and of the raw number fields.
_FIGURES = {
    "pos": ("account_position", {"tkr": "symbol"}, {"qty": "quantity"}),
    "bal": ("account_balance", {"ccy": "currency"}, {"amt": "amount"}),
    "exp": ("account_exposure", {"tkr": "symbol"}, {"amt": "amount"}),
    "pnl": ("account_pnl", {"ccy": "currency"}, {"real": "realized", "unreal": "unrealized"}),
}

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

    def __init__(
        self,
        messages: Iterable[object],
        provider: Provider | None = None,
        statements: Callable[[], object] | None = None,
    ) -> None:
        """Feed the trades in `messages`. Take orders only when there is a `provider`.

        `statements` gives the provider's present raw account statement.
        """
        self._messages = iter(messages)
        self._provider = provider
        self._statements = statements
        # The results held back while a snapshot is being submitted, or `None`.
        self._held: list[tuple[str, datetime, dict[str, object]]] | None = None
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
        submitted for it, and the replies after it are not read. While a
        statement is being passed on, the events wait until it is done.
        """
        if self._sink is None or self._provider is None:
            raise RuntimeError(f"adapter {self.name!r} takes orders only while started with a provider")
        raw = {"ref": order.id, "tkr": order.symbol, "dir": _DIRECTIONS[order.side], "vol": str(order.quantity)}
        if order.limit_price is not None:
            raw["lim"] = str(order.limit_price)
        for reply in self._provider(raw):
            event = self._translate_reply(reply)
            if self._held is None:
                self._submit(*event)
            else:
                self._held.append(event)

    def fetch_statement(self) -> None:
        """Fetch one account statement and submit its fees, then its figures.

        Call it after the kernel has started. The whole statement is translated
        first, so one that can't be raises `AdapterError` and submits nothing,
        its fees included.
        """
        if self._sink is None or self._statements is None:
            raise RuntimeError(f"adapter {self.name!r} fetches only while started with a source of statements")
        events = self._translate_statement(self._statements())
        # A result that arrives from here on is newer than the figures (see `core`).
        self._held = []
        try:
            for event in events:
                self._submit(*event)
        finally:
            held, self._held = self._held, None
            for event in held:
                self._submit(*event)

    def _submit(self, event_type: str, time: datetime, data: dict[str, object]) -> None:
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
            self._check(reply, ("xid", str), ("tkr", str), ("dir", str), ("px", str), ("vol", str), ("ccy", str))
            if reply["dir"] not in _SIDES:
                raise AdapterError(self.name, f"field 'dir' is unknown: {reply['dir']!r}")
            event_type = "order_filled"
            data.update(
                fill_id=reply["xid"],
                symbol=reply["tkr"],
                side=_SIDES[reply["dir"]],
                price=self._number(reply, "px"),
                quantity=self._number(reply, "vol"),
                currency=reply["ccy"],
            )
        else:
            raise AdapterError(self.name, f"field 'st' is unknown: {status!r}")
        return event_type, self._time(reply), data

    def _translate_statement(self, statement: object) -> list[tuple[str, datetime, dict[str, object]]]:
        """Return the events of a statement in order, or raise `AdapterError`."""
        self._check(statement, ("ems", int), ("fees", list), ("pos", list), ("bal", list))
        time = self._time(statement)
        events = []
        for fee in statement["fees"]:
            data = self._entry(fee, {"ref": "order_id", "xid": "fill_id", "fid": "fee_id", "ccy": "currency"},
                               {"amt": "amount"})
            self._check(fee, ("ems", int))
            events.append(("order_fee", self._time(fee), data))
        snapshot, figures = uuid4().hex, []
        for name, (event_type, texts, numbers) in _FIGURES.items():
            if name not in statement:
                continue
            self._check(statement, (name, list))
            for entry in statement[name]:
                figures.append((event_type, time, {"snapshot_id": snapshot, **self._entry(entry, texts, numbers)}))
        closing = {"snapshot_id": snapshot, "figures": Decimal(len(figures))}
        return [*events, *figures, ("account_snapshot", time, closing)]

    def _entry(self, entry: object, texts: Mapping[str, str], numbers: Mapping[str, str]) -> dict[str, object]:
        """Return the canonical fields of one entry in a statement's list."""
        self._check(entry, *((field, str) for field in (*texts, *numbers)))
        data: dict[str, object] = {name: entry[field] for field, name in texts.items()}
        data.update((name, self._number(entry, field)) for field, name in numbers.items())
        return data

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
