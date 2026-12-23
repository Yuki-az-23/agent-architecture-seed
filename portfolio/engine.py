"""The portfolio: what the recorded fills and fees add up to, separately per source.

It reads these events, and ignores every other type:

- `order_filled`, with `currency`, the currency of the price, besides the fields
  it had before.
- `order_fee`: `order_id`, `fill_id`, `fee_id`, `amount` and `currency`, as
  `core.OrderSink.send` describes a fee.
- `trade`, only to value positions at the latest price from the same source.
- `account_position`, `account_balance`, `account_exposure`, `account_pnl` and
  `account_snapshot`, only to reconcile (`core` describes them). They never
  change the account.

Accounting is by average cost. A position keeps its total cost, not an average
price. A fill that reduces it takes out the same share of that cost and realizes
the difference to the fill's price. A fill that crosses zero closes the old
position and opens the rest at its own price. A short position has a negative
quantity and cost. Realized profit is before fees.

A share of a cost is rounded to `_COST_STEP`, and the rest stays in the
position, so the totals always agree. All other arithmetic is exact: an event
that can't be applied exactly is logged and changes nothing.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Context as DecimalContext
from decimal import Decimal, Inexact, InvalidOperation, Overflow, localcontext
from types import MappingProxyType

from core import Context, Event, EventStream, Module, Side
from portfolio.reconciliation import FIGURES, Report, compare

_log = logging.getLogger(__name__)

_EXACT = DecimalContext(prec=100, traps=[Inexact, InvalidOperation, Overflow])
_ROUNDING = DecimalContext(prec=100)
# A fixed step, so that the digits of a cost can't grow with every partial close.
_COST_STEP = Decimal("1e-30")
_ZERO = Decimal(0)


@dataclass(frozen=True)
class Position:
    """One symbol's position. `quantity` and `cost` are negative when short.

    `price`, `exposure` (quantity times price) and `unrealized` are `None` while
    there is no price. A closed position needs none: both results are zero.
    """

    currency: str
    quantity: Decimal
    cost: Decimal
    price: Decimal | None
    exposure: Decimal | None
    unrealized: Decimal | None


@dataclass(frozen=True)
class Snapshot:
    """One source's account at the time of the lookup. It never changes.

    `positions` is by symbol, the others by currency. `net` and `gross` are the
    sums of the exposures and of their sizes, `None` when one is unknown.
    """

    positions: Mapping[str, Position]
    cash: Mapping[str, Decimal]
    realized: Mapping[str, Decimal]
    fees: Mapping[str, Decimal]
    net: Mapping[str, Decimal | None]
    gross: Mapping[str, Decimal | None]


@dataclass
class _Account:
    cash: dict[str, Decimal]
    holdings: dict[str, tuple[str, Decimal, Decimal]] = field(default_factory=dict)  # currency, quantity, cost
    realized: dict[str, Decimal] = field(default_factory=dict)
    fees: dict[str, Decimal] = field(default_factory=dict)
    prices: dict[str, Decimal] = field(default_factory=dict)
    fills: set[tuple[str, str]] = field(default_factory=set)  # order id, fill id
    paid: set[tuple[str, str, str]] = field(default_factory=set)  # order id, fill id, fee id


class Portfolio(Module):
    """The module `portfolio`. It must start after the data engine and before the adapters."""

    name = "portfolio"

    def __init__(self, opening: Mapping[str, Mapping[str, Decimal]] | None = None) -> None:
        """Start each source in `opening` with its cash balances by currency."""
        self._opening = {source: dict(cash) for source, cash in (opening or {}).items()}
        self._accounts: dict[str, _Account] = {}
        # The figure events of each snapshot that is not closed, by (source, snapshot id).
        self._open: dict[tuple[str, str], list[Event]] = {}
        self._reports: dict[str, Report] = {}

    def start(self, context: Context) -> None:
        stream: EventStream = context.read("data", "stream")
        stream.subscribe(self._receive)

    def stop(self) -> None:
        for source, snapshot_id in self._open:
            _log.warning("snapshot %r from %r is incomplete: it was never closed", snapshot_id, source)

    def report(self, source: str) -> Report | None:
        """Return the report of the last complete snapshot of `source`, or `None` before one."""
        return self._reports.get(source)

    def snapshot(self, source: str) -> Snapshot:
        """Return the account of `source`. One without events has its opening balances."""
        account = self._accounts.get(source) or self._new_account(source)
        positions: dict[str, Position] = {}
        net: dict[str, Decimal | None] = {}
        gross: dict[str, Decimal | None] = {}
        with localcontext(_EXACT):
            for symbol, (currency, quantity, cost) in account.holdings.items():
                price = account.prices.get(symbol)
                if not quantity:
                    exposure = unrealized = _ZERO
                elif price is None:
                    exposure = unrealized = None
                else:
                    exposure = quantity * price
                    unrealized = exposure - cost
                positions[symbol] = Position(currency, quantity, cost, price, exposure, unrealized)
                size = None if exposure is None else abs(exposure)
                for totals, value in ((net, exposure), (gross, size)):
                    total = totals.get(currency, _ZERO)
                    totals[currency] = None if total is None or value is None else total + value
        return Snapshot(*(
            MappingProxyType(dict(values))
            for values in (positions, account.cash, account.realized, account.fees, net, gross)
        ))

    def _new_account(self, source: str) -> _Account:
        return _Account(dict(self._opening.get(source, {})))

    def _close(self, event: Event) -> None:
        """Reconcile the snapshot that `event` closes, when it is complete."""
        source, snapshot_id = event.source, event.data["snapshot_id"]
        events = self._open.pop((source, snapshot_id), [])
        # An adapter that gave a snapshot up never closes it. It is kept, because
        # snapshots may overlap, but it must not stay unnoticed.
        for other_source, other in self._open:
            if other_source == source:
                _log.warning("snapshot %r from %r is incomplete: %r was closed first", other, source, snapshot_id)
        figures: dict[tuple[str, str], Decimal] = {}
        names = set()
        for figure in events:
            key, kinds = FIGURES[figure.type]
            names.add((figure.type, figure.data[key]))
            figures.update(((kind, figure.data[key]), figure.data[value]) for kind, value in kinds.items())
        if not len(events) == len(names) == event.data["figures"]:
            _log.warning(
                "snapshot %r from %r is not compared: %s figures announced, %d received, %d distinct",
                snapshot_id, source, event.data["figures"], len(events), len(names),
            )
            return
        differences, not_compared = compare(self.snapshot(source), figures, _EXACT)
        self._reports[source] = Report(source, snapshot_id, event.sequence, differences, not_compared)
        for difference in differences:
            _log.warning(
                "snapshot %r from %r differs in %s %r: local %s, provider %s", snapshot_id, source,
                difference.kind, difference.name, difference.local, difference.provider,
            )

    def _receive(self, event: Event) -> None:
        if event.type in FIGURES:
            self._open.setdefault((event.source, event.data["snapshot_id"]), []).append(event)
            return
        if event.type == "account_snapshot":
            self._close(event)
            return
        apply = {"order_filled": self._fill, "order_fee": self._fee, "trade": self._trade}.get(event.type)
        if apply is None:
            return
        account = self._accounts.get(event.source) or self._new_account(event.source)
        try:
            with localcontext(_EXACT):
                problem = apply(account, event.data)
        except (KeyError, ArithmeticError) as error:  # a missing field, or digits would be lost
            problem = repr(error)
        if problem is None:
            self._accounts[event.source] = account
        else:
            _log.warning("ignored event %d, %s from %r: %s", event.sequence, event.type, event.source, problem)

    # Each of these returns why the event was refused, or `None`. It computes
    # everything before it changes the account, so a failure changes nothing.

    def _trade(self, account: _Account, data: Mapping[str, object]) -> str | None:
        account.prices[data["symbol"]] = data["price"]
        return None

    def _fill(self, account: _Account, data: Mapping[str, object]) -> str | None:
        key = (data["order_id"], data["fill_id"])
        if key in account.fills:
            return None
        symbol, currency, price, size = data["symbol"], data["currency"], data["price"], data["quantity"]
        if data["side"] not in (Side.BUY.value, Side.SELL.value):
            return f"unknown side {data['side']!r}"
        if size <= 0:
            return f"quantity {size} is not positive"
        held_currency, held, cost = account.holdings.get(symbol, (currency, _ZERO, _ZERO))
        if currency != held_currency:
            return f"{symbol!r} is in {held_currency!r}, not {currency!r}"

        change = size if data["side"] == Side.BUY.value else -size
        closed = _ZERO  # the part of the held quantity that this fill takes away
        if held * change < 0:
            closed = held if size >= abs(held) else -change
        if not closed:
            removed = _ZERO
        elif closed == held:
            removed = cost
        else:
            product = cost * closed
            with localcontext(_ROUNDING):
                removed = (product / held).quantize(_COST_STEP)
        opened = change + closed
        quantity = held + change
        new_cost = cost - removed + opened * price
        realized = account.realized.get(currency, _ZERO) + closed * price - removed
        cash = account.cash.get(currency, _ZERO) - change * price

        account.holdings[symbol] = (currency, quantity, new_cost)
        account.realized[currency] = realized
        account.cash[currency] = cash
        account.fills.add(key)
        return None

    def _fee(self, account: _Account, data: Mapping[str, object]) -> str | None:
        fill = (data["order_id"], data["fill_id"])
        key = (*fill, data["fee_id"])
        if key in account.paid:
            return None
        if fill not in account.fills:
            return f"no fill {fill}"
        currency, amount = data["currency"], data["amount"]
        total = account.fees.get(currency, _ZERO) + amount
        cash = account.cash.get(currency, _ZERO) - amount

        account.fees[currency] = total
        account.cash[currency] = cash
        account.paid.add(key)
        return None
