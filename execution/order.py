"""The lifecycle of one order, independent of how orders and results travel.

A rejection after a partial fill ends the order as rejected, because nothing
more will be filled. The fills before it stay valid: `filled` keeps their
total and `remaining` the quantity that was never filled. So read `filled`,
not the state, to learn how much was traded.
"""

from __future__ import annotations

from decimal import Context, Decimal, Inexact
from enum import Enum


class OrderState(Enum):
    """Where an order is in its lifecycle. Filled and rejected are final."""

    CREATED = "created"  # no decision about it yet
    APPROVED = "approved"  # by the risk checks
    SENT = "sent"
    ACCEPTED = "accepted"  # by the provider
    PARTIALLY_FILLED = "partially filled"
    FILLED = "filled"
    REJECTED = "rejected"


_FILL = (OrderState.PARTIALLY_FILLED, OrderState.FILLED)

# Every allowed move: (state, move) -> the states it can lead to.
# A fill leads to the first while quantity remains, and to the second when none does.
_MOVES = {
    (OrderState.CREATED, "approve"): (OrderState.APPROVED,),
    (OrderState.CREATED, "reject"): (OrderState.REJECTED,),
    (OrderState.APPROVED, "send"): (OrderState.SENT,),
    (OrderState.APPROVED, "reject"): (OrderState.REJECTED,),
    (OrderState.SENT, "accept"): (OrderState.ACCEPTED,),
    (OrderState.SENT, "fill"): _FILL,  # a provider may skip the acceptance
    (OrderState.SENT, "reject"): (OrderState.REJECTED,),
    (OrderState.ACCEPTED, "fill"): _FILL,
    (OrderState.ACCEPTED, "reject"): (OrderState.REJECTED,),
    (OrderState.PARTIALLY_FILLED, "fill"): _FILL,
    (OrderState.PARTIALLY_FILLED, "reject"): (OrderState.REJECTED,),
}

# Raises instead of rounding, so that no filled quantity is lost. The default
# context would silently round to 28 digits.
_EXACT = Context(prec=1000, traps=[Inexact])


class OrderError(ValueError):
    """The order refused a move and is unchanged."""


class Order:
    """One order. Each method is a move, and raises `OrderError` when it is refused."""

    def __init__(self, id: str, quantity: Decimal) -> None:
        if not _is_positive(quantity):
            raise ValueError(f"order {id!r}: the quantity must be a positive, finite Decimal, not {quantity!r}")
        self._id = id
        self._quantity = quantity
        self._state = OrderState.CREATED
        self._filled = Decimal(0)
        self._remaining = quantity
        self._rejection_reason: str | None = None

    @property
    def id(self) -> str:
        return self._id

    @property
    def quantity(self) -> Decimal:
        return self._quantity

    @property
    def state(self) -> OrderState:
        return self._state

    @property
    def filled(self) -> Decimal:
        return self._filled

    @property
    def remaining(self) -> Decimal:
        return self._remaining

    @property
    def rejection_reason(self) -> str | None:
        """Why the order was rejected, or `None` when it was not."""
        return self._rejection_reason

    def approve(self) -> None:
        """Record that the risk checks passed."""
        (self._state,) = self._outcomes("approve")

    def send(self) -> None:
        """Record that the order goes to the provider."""
        (self._state,) = self._outcomes("send")

    def accept(self) -> None:
        """Record that the provider accepted the order."""
        (self._state,) = self._outcomes("accept")

    def fill(self, quantity: Decimal) -> None:
        """Add a fill of `quantity`, which must be positive and at most `remaining`."""
        partial, complete = self._outcomes("fill")
        if not _is_positive(quantity):
            raise self._refusal("fill", f"the quantity must be a positive, finite Decimal, not {quantity!r}")
        if quantity > self._remaining:
            raise self._refusal("fill", f"{quantity} is more than the remaining {self._remaining}")
        try:
            filled = _EXACT.add(self._filled, quantity)
            remaining = _EXACT.subtract(self._remaining, quantity)
        except Inexact:
            raise self._refusal("fill", f"{quantity} has too many digits to add up exactly") from None
        self._filled = filled
        self._remaining = remaining
        self._state = partial if remaining else complete

    def reject(self, reason: str) -> None:
        """End the order because of `reason`. Quantity already filled stays filled."""
        (self._state,) = self._outcomes("reject")
        self._rejection_reason = reason

    def _outcomes(self, move: str) -> tuple[OrderState, ...]:
        """Return the states `move` can lead to, or refuse it."""
        if (self._state, move) not in _MOVES:
            raise self._refusal(move, "the move is not allowed in this state")
        return _MOVES[self._state, move]

    def _refusal(self, move: str, problem: str) -> OrderError:
        return OrderError(f"can't {move} order {self._id!r} while it is {self._state.value}: {problem}")


def _is_positive(quantity: object) -> bool:
    return isinstance(quantity, Decimal) and quantity.is_finite() and quantity > 0
