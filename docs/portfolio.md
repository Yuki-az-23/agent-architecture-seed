# Portfolio

The portfolio in `portfolio/` computes positions, balances, exposure and profit and loss from fills and fees, and reconciles them with the provider's own figures.

## Contract

`Portfolio` is a module named `portfolio`. It reads events only (see [data-engine.md](data-engine.md)), and each event `source`, which is the adapter's name, has its own account.

- `Portfolio(opening)` starts each source with the cash balances in `opening`, such as `{"example": {"USD": Decimal("1000")}}`.
- `snapshot(source)` returns an immutable `Snapshot`: `positions` by symbol, and `cash`, `realized`, `fees`, `net` and `gross` by currency.
- `report(source)` returns the immutable `Report` of the last complete provider snapshot, or `None`.

## Accounting rules

- Only `order_filled` and `order_fee` change the account. A `trade` only sets the price that values a position.
- A repeated fill (order id and fill id) or fee (order id, fill id and fee id) counts once.
- Accounting is by average cost. A position keeps its total cost. A fill that reduces it takes out the same share of the cost, and the difference to the fill's price is realized.
- A fill that crosses zero closes the old position and opens the rest at its own price. A short position has a negative quantity and cost.
- A fill changes cash by quantity times price, in the price's currency. A fee changes cash by its amount, in the fee's currency. A negative fee is a rebate.
- Realized profit is before fees. Fees are totalled per currency.
- A share of a cost is rounded to 1e-30, and the rest stays in the position. All other arithmetic is exact.

### Worked example

Start with 1000 USD.

| Event | Quantity | Cost | Cash | Realized | Fees |
| --- | --- | --- | --- | --- | --- |
| buy 10 at 20 | 10 | 200 | 800 | 0 | 0 |
| buy 30 at 24 | 40 | 920 | 80 | 0 | 0 |
| sell 10 at 27 | 30 | 690 | 350 | 40 | 0 |
| fee of 2 USD for the sale | 30 | 690 | 348 | 40 | 2 |

The average cost is 920 / 40 = 23, so the sale takes 230 out of the cost and realizes 270 - 230 = 40. At a latest price of 25 the exposure is 30 * 25 = 750 and the unrealized profit is 750 - 690 = 60. The change of cash plus the exposure equals realized plus unrealized profit minus fees: -652 + 750 = 40 + 60 - 2.

## Exposure

A position's exposure is its quantity times the latest trade price from the same source, negative when short. Unrealized profit is the exposure minus the cost. `net` is the sum of the exposures of a currency, and `gross` the sum of their sizes. Without a price, the exposure and unrealized profit of an open position and the `net` and `gross` of its currency are `None`. A closed position has zero for both.

## Reconciliation

The provider's figures arrive as events: `account_position`, `account_balance`, `account_exposure` and `account_pnl`, then `account_snapshot` with their number (the package docstring of `core/` has the rules). They are recorded, so a replay repeats every comparison. The portfolio collects the figures by source and snapshot id.

A snapshot is complete when the closing event's number of figures came before it, each for a different symbol or currency. Then it is compared with the local state of its source at that moment. Otherwise it is logged and not compared, and the earlier report stays.

A `Report` has `source`, `snapshot_id`, `sequence` (of the closing event), `differences` and `not_compared`. Each `Difference` has `kind`, `name`, `local` and `provider`.

| Kind | Name | A side without the figure |
| --- | --- | --- |
| `position` | symbol | counts as zero |
| `balance` | currency | counts as zero |
| `exposure` | symbol | is not compared |
| `realized` | currency | is not compared |
| `unrealized` | currency | is not compared |

The local exposure of a symbol never traded is zero, and so is the local profit of a currency without fills. A local value is unknown when a price is missing. `not_compared` lists the `(kind, name)` of each exposure and profit figure that was left out.

The comparison is exact, without a tolerance. Each difference is logged as a warning. Reconciliation only reports and never changes the account.

## Order of modules

Add the modules to the kernel in this order:

1. The data engine.
2. The execution engine.
3. The portfolio, which subscribes when it starts.
4. The adapters.

Feed, send orders and call `fetch_statement()` after `Kernel.start()` has returned.

```python
from decimal import Decimal

from adapters import ExampleAdapter
from core import Kind, OrderRequest, Side
from data import DataEngine
from execution import ExecutionEngine, max_quantity
from kernel import Kernel
from portfolio import Difference, Portfolio
from registry import Registry


def provider(order):  # the invented provider: fills every order
    yield {"ref": order["ref"], "ems": 1767323045006, "st": "DONE", "xid": "f1",
           "tkr": order["tkr"], "dir": order["dir"], "px": "20", "vol": order["vol"], "ccy": "USD"}


def statement():  # its account statement, which bills a fee of 2 USD
    return {
        "ems": 1767323046000,
        "fees": [{"ref": "order-1", "xid": "f1", "fid": "c1", "amt": "2", "ccy": "USD", "ems": 1767323045900}],
        "pos": [{"tkr": "ABC", "qty": "10"}],
        "bal": [{"ccy": "USD", "amt": "797"}],  # 1 less than the fills and fees give
    }


registry = Registry()
registry.register(Kind.ADAPTER, "example", lambda: ExampleAdapter([], provider, statement))

execution = ExecutionEngine([max_quantity(Decimal("100"))])
portfolio = Portfolio({"example": {"USD": Decimal("1000")}})
adapter = registry.create(Kind.ADAPTER, "example")
kernel = Kernel(registry)
for module in (DataEngine(), execution, portfolio, adapter):
    kernel.add(module)
kernel.start()

execution.place("example", OrderRequest("order-1", "ABC", Side.BUY, Decimal("10")))
while execution.handle_next():
    pass
adapter.fetch_statement()

assert portfolio.snapshot("example").cash["USD"] == Decimal("798")
assert portfolio.report("example").differences == (
    Difference("balance", "USD", Decimal("798"), Decimal("797")),
)
kernel.stop()
```

## Errors

- A fill or fee that can't be applied (an unknown side, a quantity that is not positive, another currency than the position's, a fee without its fill, or a result that is not exact) is logged as a warning and changes nothing.
- A snapshot with the wrong number of figures, or with two figures for the same symbol or currency, is logged as a warning and not compared.
- A snapshot that is never closed is logged when another one of its source is closed, and when the portfolio stops.

## Limits

These appear as differences:

- Deposits, withdrawals, funding and currency conversion are not covered, so they make balances differ.
- A fee that the provider has charged but not yet reported is missing from the local cash until it arrives.
- A provider that rounds or does its accounting differently, such as first in, first out, can differ in cost-based profit, however slightly.

Also, only the last report of each source is kept, and everything is in memory. Replaying a recording into a new kernel with the data engine and a portfolio with the same opening balances rebuilds the accounts and the last reports, without the adapter.

## Milestone M4 summary

M4 delivers the portfolio: the fill currency, the `order_fee` event and the account figure events in `core/` and `data/`; fees and account statements in the example adapter; and accounting, exposure and reconciliation in `portfolio/`. The tests are `test/test_portfolio.py`, `test/test_portfolio_reconciliation.py` and `test/test_adapters_statements.py`, with the contract and schema parts in `test/test_core.py` and `test/test_data.py`. There are no adapters for real providers yet.
