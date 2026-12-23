"""The stand-in that replaces a real adapter in a replay. It never contacts a provider."""

from __future__ import annotations

from core import Adapter, Context, OrderRequest, OrderSink


class StandIn(Adapter, OrderSink):
    """An adapter named `name` that sends nothing and submits nothing."""

    def __init__(self, name: str, takes_orders: bool = False) -> None:
        """Set `takes_orders` exactly when the real adapter takes orders."""
        self._name = name
        self._takes_orders = takes_orders

    @property
    def name(self) -> str:
        return self._name

    def start(self, context: Context) -> None:
        if self._takes_orders:
            context.publish("orders", self)

    def stop(self) -> None:
        pass

    def send(self, order: OrderRequest) -> None:
        """Do nothing: the results of `order` come from the recording."""
