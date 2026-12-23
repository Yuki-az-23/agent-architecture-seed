"""The canonical event types. `SCHEMAS` is the one place that declares them.

Every event also has a `source` (non-empty `str`) and a `time` (`datetime`
with a time zone). Prices and quantities are `Decimal`, so they stay exact.
Field types must be immutable and must be handled by the recording in
`data.engine`, which knows `str` and `Decimal`.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from decimal import Decimal
from types import MappingProxyType

SCHEMAS: Mapping[str, Mapping[str, type]] = MappingProxyType({
    "trade": MappingProxyType({
        "symbol": str,
        "price": Decimal,
        "quantity": Decimal,
    }),
    "quote": MappingProxyType({
        "symbol": str,
        "bid_price": Decimal,
        "bid_quantity": Decimal,
        "ask_price": Decimal,
        "ask_quantity": Decimal,
    }),
    # A request to place an order: the adapter's name and the fields of a `core.OrderRequest`.
    "order_requested": MappingProxyType({
        "adapter": str,
        "order_id": str,
        "symbol": str,
        "side": str,  # the value of a `core.Side`
        "quantity": Decimal,
        "limit_price": Decimal,  # left out when any price is allowed
    }),
    # The execution engine's decision about an order: one for each request that creates an order.
    "order_approved": MappingProxyType({
        "order_id": str,
    }),
    "order_refused": MappingProxyType({
        "order_id": str,
        "reason": str,  # what the risk check said
    }),
    "order_not_sent": MappingProxyType({
        "order_id": str,
        "reason": str,  # that no adapter of the requested name takes orders
    }),
    # The results of an order. `order_id` is the `id` of its `core.OrderRequest`.
    "order_accepted": MappingProxyType({
        "order_id": str,
    }),
    "order_filled": MappingProxyType({
        "order_id": str,
        "fill_id": str,  # the same when the fill is reported again
        "symbol": str,
        "side": str,  # the value of a `core.Side`
        "price": Decimal,
        "quantity": Decimal,  # of this fill alone
        "currency": str,  # of the price
    }),
    # A fee of the fill that `order_id` and `fill_id` name.
    "order_fee": MappingProxyType({
        "order_id": str,
        "fill_id": str,
        "fee_id": str,  # the same when the fee is reported again
        "amount": Decimal,  # positive is paid, negative is a rebate
        "currency": str,
    }),
    "order_rejected": MappingProxyType({
        "order_id": str,
        "reason": str,
    }),
    # A provider's own account figures, only for comparison (see `core`). The
    # events of one snapshot share `snapshot_id`; `account_snapshot` closes it.
    "account_position": MappingProxyType({
        "snapshot_id": str,
        "symbol": str,
        "quantity": Decimal,  # negative when short
    }),
    "account_balance": MappingProxyType({
        "snapshot_id": str,
        "currency": str,
        "amount": Decimal,
    }),
    "account_exposure": MappingProxyType({
        "snapshot_id": str,
        "symbol": str,
        "amount": Decimal,  # in the symbol's currency, negative when short
    }),
    "account_pnl": MappingProxyType({
        "snapshot_id": str,
        "currency": str,
        "realized": Decimal,  # before fees
        "unrealized": Decimal,
    }),
    "account_snapshot": MappingProxyType({
        "snapshot_id": str,
        "figures": Decimal,  # how many figure events the snapshot has
    }),
})

# The (type, field) pairs that may be left out. Every other field is required.
OPTIONAL = frozenset({("order_requested", "limit_price")})


class SchemaError(ValueError):
    """An event was refused. `event_type` and `field` say what was wrong."""

    def __init__(self, event_type: object, field: object, problem: str) -> None:
        super().__init__(f"event type {event_type!r}, field {field!r}: {problem}")
        self.event_type = event_type
        self.field = field


def validate(
    event_type: str, source: str, time: datetime, data: Mapping[str, object]
) -> tuple[datetime, dict[str, object]]:
    """Return the time and a copy of the fields, or raise `SchemaError`.

    The time comes back with its UTC offset as a fixed time zone, which is what
    a recording can keep, so that live and replayed times compare equal.
    """
    if not isinstance(event_type, str) or event_type not in SCHEMAS:
        raise SchemaError(event_type, "type", "unknown event type")
    if type(source) is not str or not source:
        raise SchemaError(event_type, "source", "must be a non-empty str")
    if type(time) is not datetime:
        raise SchemaError(event_type, "time", "must be a datetime")
    offset = time.utcoffset()
    if offset is None:
        raise SchemaError(event_type, "time", "has no time zone")
    if not isinstance(data, Mapping):
        raise SchemaError(event_type, "data", "must be a mapping")
    fields, data = SCHEMAS[event_type], dict(data)
    for name in fields:
        if name not in data and (event_type, name) not in OPTIONAL:
            raise SchemaError(event_type, name, "is missing")
    for name, value in data.items():
        if name not in fields:
            raise SchemaError(event_type, name, "is not expected")
        # The exact type: a subclass could be mutable or not survive a replay.
        if type(value) is not fields[name]:
            raise SchemaError(event_type, name, f"must be {fields[name].__name__}, not {type(value).__name__}")
        if type(value) is Decimal and not value.is_finite():
            raise SchemaError(event_type, name, "is not a finite number")
    return time.replace(tzinfo=timezone(offset), fold=0), data
