"""The comparison of the local state with one complete snapshot of the provider's figures."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Context as DecimalContext
from decimal import Decimal, localcontext

_ZERO = Decimal(0)

# By event type: the field that names a figure, then each kind of figure and its field.
FIGURES = {
    "account_position": ("symbol", {"position": "quantity"}),
    "account_balance": ("currency", {"balance": "amount"}),
    "account_exposure": ("symbol", {"exposure": "amount"}),
    "account_pnl": ("currency", {"realized": "realized", "unrealized": "unrealized"}),
}


@dataclass(frozen=True)
class Difference:
    """A figure on which the two sides disagree.

    `kind` is `position`, `balance`, `exposure`, `realized` or `unrealized`, and
    `name` is the symbol of the first and third, and the currency of the others.
    """

    kind: str
    name: str
    local: Decimal
    provider: Decimal


@dataclass(frozen=True)
class Report:
    """What one complete snapshot of `source` showed. It never changes.

    `sequence` is that of the closing event. `not_compared` has the `(kind,
    name)` of each exposure and profit and loss figure that a side lacks.
    """

    source: str
    snapshot_id: str
    sequence: int
    differences: tuple[Difference, ...]
    not_compared: tuple[tuple[str, str], ...]


def compare(
    local, figures: Mapping[tuple[str, str], Decimal], exact: DecimalContext
) -> tuple[tuple[Difference, ...], tuple[tuple[str, str], ...]]:
    """Compare `local`, a `portfolio.Snapshot`, with the provider's `figures` by `(kind, name)`.

    `exact` is the decimal context for the sums.
    """

    def names(kind: str, known: Iterable[str]) -> list[str]:
        return sorted({*known, *(name for listed, name in figures if listed == kind)})

    differences: list[Difference] = []
    not_compared: list[tuple[str, str]] = []

    def check(kind: str, name: str, mine: Decimal | None, theirs: Decimal | None) -> None:
        if mine is None or theirs is None:
            not_compared.append((kind, name))
        elif mine != theirs:
            differences.append(Difference(kind, name, mine, theirs))

    for symbol in names("position", local.positions):
        position = local.positions.get(symbol)
        check("position", symbol, position.quantity if position else _ZERO, figures.get(("position", symbol), _ZERO))
    for currency in names("balance", local.cash):
        check("balance", currency, local.cash.get(currency, _ZERO), figures.get(("balance", currency), _ZERO))
    for symbol in names("exposure", local.positions):
        position = local.positions.get(symbol)
        check("exposure", symbol, position.exposure if position else _ZERO, figures.get(("exposure", symbol)))
    for currency in names("realized", local.realized):
        check("realized", currency, local.realized.get(currency, _ZERO), figures.get(("realized", currency)))
    for currency in names("unrealized", local.realized):
        values = [p.unrealized for p in local.positions.values() if p.currency == currency]
        with localcontext(exact):
            total = None if None in values else sum(values, _ZERO)
        check("unrealized", currency, total, figures.get(("unrealized", currency)))
    return tuple(differences), tuple(not_compared)
