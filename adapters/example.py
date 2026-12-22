"""The adapter for an invented provider, as an example. It needs no network.

A raw message is one trade: `tkr` is the symbol, `px` the price and `vol` the
quantity, each a `str`, and `ems` is the time in whole milliseconds since the
Unix epoch, an `int`. Other fields are ignored.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from core import Adapter, Context, EventSink

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class AdapterError(ValueError):
    """The adapter `adapter` refused a raw message."""

    def __init__(self, adapter: str, problem: str) -> None:
        super().__init__(f"adapter {adapter!r} refused a message: {problem}")
        self.adapter = adapter


class ExampleAdapter(Adapter):
    """The module `example`. It must start after the data engine."""

    name = "example"

    def __init__(self, messages: Iterable[object]) -> None:
        self._messages = iter(messages)
        self._sink: EventSink | None = None

    def start(self, context: Context) -> None:
        self._sink = context.read("data", "sink")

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

    def _translate(self, message: object) -> tuple[datetime, dict[str, object]]:
        """Return the time and the canonical fields of a trade, or raise `AdapterError`."""
        if not isinstance(message, Mapping):
            raise AdapterError(self.name, "it is not a mapping")
        for field, kind in (("tkr", str), ("px", str), ("vol", str), ("ems", int)):
            if field not in message:
                raise AdapterError(self.name, f"field {field!r} is missing")
            if type(message[field]) is not kind:
                raise AdapterError(self.name, f"field {field!r} must be {kind.__name__}")
        data: dict[str, object] = {"symbol": message["tkr"]}
        for field, canonical in (("px", "price"), ("vol", "quantity")):
            try:
                number = Decimal(message[field])
            except InvalidOperation:
                number = None
            if number is None or not number.is_finite():
                raise AdapterError(self.name, f"field {field!r} is not a finite number: {message[field]!r}")
            data[canonical] = number
        try:
            time = _EPOCH + timedelta(milliseconds=message["ems"])
        except OverflowError:
            raise AdapterError(self.name, f"field 'ems' is out of range: {message['ems']}") from None
        return time, data
