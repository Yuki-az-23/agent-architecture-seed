"""The execution engine: queues place-order commands, checks risk, and sends orders.

`place` only queues a command. Each call of `handle_next` handles the oldest
one, in the caller's thread, so a run is repeatable. The results come back as
events, as the package docstring of `core` describes.
"""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from core import Context, Event, EventStream, Module, OrderRequest, OrderSink
from execution.order import Order, OrderError, OrderState
from execution.risk import RiskCheck

_log = logging.getLogger(__name__)

_RESULTS = ("order_accepted", "order_filled", "order_rejected")


@dataclass(frozen=True)
class OrderStatus:
    """What was known about an order when it was looked up. It never changes.

    The fields mean the same as in `Order`.
    """

    id: str
    quantity: Decimal
    state: OrderState
    filled: Decimal
    remaining: Decimal
    rejection_reason: str | None


class ExecutionEngine(Module):
    """The module `execution`. It must start after the data engine and before the adapters."""

    name = "execution"

    def __init__(self, checks: Iterable[RiskCheck]) -> None:
        """Send only orders that every one of `checks` approves. They run in this order."""
        self._checks = tuple(checks)
        self._queue: deque[tuple[str, OrderRequest]] = deque()
        self._orders: dict[str, Order] = {}
        self._fills: set[tuple[str, str]] = set()  # (order id, fill id): two providers may use the same fill id
        self._context: Context | None = None

    def start(self, context: Context) -> None:
        stream: EventStream = context.read("data", "stream")
        stream.subscribe(self._receive)
        self._context = context

    def stop(self) -> None:
        self._context = None

    def place(self, adapter: str, request: OrderRequest) -> None:
        """Queue the command to send `request` to the adapter named `adapter`.

        Raise `ValueError`, and queue nothing, when the order id was used
        before or the quantity is not positive and finite.
        """
        if request.id in self._orders:
            raise ValueError(f"order id {request.id!r} was used before")
        self._orders[request.id] = Order(request.id, request.quantity)
        self._queue.append((adapter, request))

    def handle_next(self) -> bool:
        """Handle the oldest queued command. Return `False` when there is none.

        A problem with the order does not raise: `order` tells what became of it.
        """
        if self._context is None:
            raise RuntimeError("the execution engine can't handle commands while it is not started")
        if not self._queue:
            return False
        adapter, request = self._queue.popleft()
        order = self._orders[request.id]
        refusal = self._refusal(request)
        if refusal is not None:
            order.reject(refusal)
            return True
        order.approve()
        try:
            sink: OrderSink = self._context.read(adapter, "orders")
        except KeyError:
            order.reject(f"not sent: no adapter named {adapter!r} takes orders")
            return True
        order.send()  # first, because results can arrive during the call below
        try:
            sink.send(request)
        except Exception:
            # The provider may have the order, so it stays open and is not sent again.
            _log.exception("sending order %r to %r failed, so its outcome is unknown", request.id, adapter)
        return True

    def order(self, id: str) -> OrderStatus:
        """Return the present status of an order. Raise `KeyError` for an unknown id."""
        order = self._orders[id]
        return OrderStatus(
            order.id, order.quantity, order.state, order.filled, order.remaining, order.rejection_reason
        )

    def _refusal(self, request: OrderRequest) -> str | None:
        """Return why the risk checks refuse the order, or `None` when all approve."""
        for check in self._checks:
            try:
                reason = check(request)
            except Exception as error:
                _log.exception("a risk check failed on order %r", request.id)
                return f"a risk check failed: {error!r}"
            if reason is not None:
                return f"refused by a risk check: {reason}"
        return None

    def _receive(self, event: Event) -> None:
        """Apply a result to its order. One that doesn't fit is logged and changes nothing."""
        if event.type not in _RESULTS:
            return
        id = event.data["order_id"]
        order = self._orders.get(id)
        # `Order` allows a rejection before sending, but only the engine may make it.
        if order is None or order.state in (OrderState.CREATED, OrderState.APPROVED):
            _log.warning("ignored event %d, %s: order %r was not sent", event.sequence, event.type, id)
            return
        try:
            if event.type == "order_accepted":
                order.accept()
            elif event.type == "order_rejected":
                order.reject(event.data["reason"])
            else:
                fill = (id, event.data["fill_id"])
                if fill not in self._fills:  # a provider may report a fill again
                    order.fill(event.data["quantity"])
                    self._fills.add(fill)
        except OrderError as error:
            _log.warning("ignored event %d, %s: %s", event.sequence, event.type, error)
