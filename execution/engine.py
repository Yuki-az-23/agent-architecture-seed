"""The execution engine: takes order requests from events, checks risk, and sends orders.

A request is handled while its event is delivered, live and in a replay, so a
replay rebuilds the orders. `place` only submits such an event. The results come
back as events too, as the package docstring of `core` describes.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from core import Clock, Context, Event, EventSink, EventStream, Module, OrderRequest, OrderSink, Side
from execution.order import Order, OrderError, OrderState
from execution.risk import RiskCheck

_log = logging.getLogger(__name__)

_REQUEST = "order_requested"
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
        """Submit the event that asks to send `request` to the adapter named `adapter`.

        Call it after every module has started. Raise `ValueError`, and submit
        nothing, when the order id was used before, the side is not a `Side`,
        the quantity is not positive and finite, or the data engine refuses a
        field. A later problem does not raise: `order` tells what became of the
        order, which exists once the event has been delivered.
        """
        if self._context is None:
            raise RuntimeError("the execution engine can't place orders while it is not started")
        if not isinstance(request.side, Side):
            raise ValueError(f"order {request.id!r}: the side must be a Side, not {request.side!r}")
        self._new_order(request)  # only as a check: the event creates the order
        data = {
            "adapter": adapter,
            "order_id": request.id,
            "symbol": request.symbol,
            "side": request.side.value,
            "quantity": request.quantity,
        }
        if request.limit_price is not None:
            data["limit_price"] = request.limit_price
        clock: Clock = self._context.read("data", "clock")
        sink: EventSink = self._context.read("data", "sink")
        sink.submit(_REQUEST, self.name, clock.now(), data)

    def order(self, id: str) -> OrderStatus:
        """Return the present status of an order. Raise `KeyError` for an unknown id."""
        order = self._orders[id]
        return OrderStatus(
            order.id, order.quantity, order.state, order.filled, order.remaining, order.rejection_reason
        )

    def _new_order(self, request: OrderRequest) -> Order:
        """Return a new order without keeping it. Raise `ValueError` for a used id or an invalid quantity."""
        if request.id in self._orders:
            raise ValueError(f"order id {request.id!r} was used before")
        return Order(request.id, request.quantity)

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
        if event.type == _REQUEST:
            self._handle_request(event)
        elif event.type in _RESULTS:
            self._apply_result(event)

    def _handle_request(self, event: Event) -> None:
        """Create the order, check its risk and send it. An invalid request is logged and changes nothing."""
        if self._context is None:
            _log.warning("ignored event %d, %s: the execution engine is stopped", event.sequence, event.type)
            return
        adapter, data = event.data["adapter"], event.data
        try:
            request = OrderRequest(
                data["order_id"], data["symbol"], Side(data["side"]), data["quantity"], data.get("limit_price")
            )
            order = self._new_order(request)
        except ValueError as error:
            _log.warning("ignored event %d, %s: %s", event.sequence, event.type, error)
            return
        self._orders[request.id] = order
        refusal = self._refusal(request)
        if refusal is not None:
            order.reject(refusal)
            return
        order.approve()
        try:
            sink: OrderSink = self._context.read(adapter, "orders")
        except KeyError:
            order.reject(f"not sent: no adapter named {adapter!r} takes orders")
            return
        order.send()
        try:
            sink.send(request)
        except Exception:
            # The provider may have the order, so it stays open and is not sent again.
            _log.exception("sending order %r to %r failed, so its outcome is unknown", request.id, adapter)

    def _apply_result(self, event: Event) -> None:
        """Apply a result to its order. One that doesn't fit is logged and changes nothing."""
        id = event.data["order_id"]
        order = self._orders.get(id)
        if order is None:
            _log.warning("ignored event %d, %s: order %r is unknown", event.sequence, event.type, id)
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
