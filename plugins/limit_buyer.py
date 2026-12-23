"""An example plugin that buys when a trade is at or below a price limit."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from core import Context, Event, Plugin


class LimitBuyer(Plugin):
    """The module `limit_buyer`. It must start after the data engine.

    Each trade of `symbol` from `adapter` at `max_price` or less makes it
    request one order to buy `quantity` there, at any price.
    """

    name = "limit_buyer"

    def __init__(self, adapter: str, symbol: str, quantity: Decimal, max_price: Decimal) -> None:
        self._adapter = adapter
        self._symbol = symbol
        self._quantity = quantity
        self._max_price = max_price

    def start(self, context: Context) -> None:
        self._sink = context.read("data", "sink")
        self._clock = context.read("data", "clock")
        context.read("data", "stream").subscribe(self._receive)

    def stop(self) -> None:
        pass  # it acquires nothing

    def _receive(self, event: Event) -> None:
        if (event.type == "trade" and event.source == self._adapter
                and event.data["symbol"] == self._symbol and event.data["price"] <= self._max_price):
            self._sink.submit("order_requested", self.name, self._clock.now(), {
                "adapter": self._adapter,
                "order_id": f"{self.name}-{uuid4().hex}",  # random, so no later run repeats it
                "symbol": self._symbol,
                "side": "buy",
                "quantity": self._quantity,
            })
