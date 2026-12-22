"""Risk checks: simple limits an order must respect before it is sent.

A check takes the `OrderRequest` and returns `None` to approve it, or the
reason to refuse it. Any other callable of this form works as well.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from decimal import Decimal

from core import OrderRequest

RiskCheck = Callable[[OrderRequest], str | None]


def max_quantity(limit: Decimal) -> RiskCheck:
    """Refuse an order for more than `limit`."""

    def check(order: OrderRequest) -> str | None:
        return f"quantity {order.quantity} is above the maximum {limit}" if order.quantity > limit else None

    return check


def allowed_symbols(symbols: Collection[str]) -> RiskCheck:
    """Refuse an order for a symbol that is not in `symbols`."""

    def check(order: OrderRequest) -> str | None:
        return None if order.symbol in symbols else f"symbol {order.symbol!r} is not allowed"

    return check
