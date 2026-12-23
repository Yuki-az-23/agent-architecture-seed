"""The audit query: why an order was sent or not, and what came of it. See `docs/journal.md`.

It reads the lines that the data engine writes (see `data.engine`), and imports
no other subsystem. It follows the recorded causes and order ids and nothing else.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType

from journal.chain import Head, read

_REQUEST = "order_requested"
_DECISIONS = ("order_approved", "order_refused", "order_not_sent")
_RESULTS = ("order_accepted", "order_filled", "order_fee", "order_rejected")


class UnknownOrderError(LookupError):
    """The journal holds no request for this order id."""


@dataclass(frozen=True)
class Record:
    """One recorded event. The values in `data` are text, as they were written."""

    sequence: int
    type: str
    source: str
    time: datetime  # when it happened
    recorded: datetime  # when the data engine accepted it
    cause: int | None  # the sequence of the event that led to it
    data: Mapping[str, str] = field(hash=False)


@dataclass(frozen=True)
class Explanation:
    """The records that explain one order, in recorded order. `str` gives a text for a person."""

    order_id: str
    records: tuple[Record, ...]
    incomplete: int | None  # as `Journal.incomplete`: the last write was cut short

    def __str__(self) -> str:
        lines = [f"Order {self.order_id!r}:"]
        for record in self.records:
            cause = "" if record.cause is None else f" (caused by {record.cause})"
            # `repr` keeps a line end in a value from looking like another record.
            data = ", ".join(f"{name}={value!r}" for name, value in record.data.items())
            lines.append(
                f"{record.sequence}. {record.recorded.isoformat()} {record.type} from {record.source!r}{cause}: {data}"
            )
        if self.incomplete is not None:
            lines.append(f"Warning: journal record {self.incomplete} is incomplete and was left out.")
        return "\n".join(lines)


def explain(path: str | os.PathLike[str], order_id: str, expected: Head | None = None) -> Explanation:
    """Explain the order `order_id` from the journal at `path`, which is only read.

    `path` and `expected` are those of `read`, which raises `JournalError` for a
    journal that fails its check. An id without a request raises `UnknownOrderError`.
    """
    journal = read(path, expected)
    records = {record.sequence: record for record in map(_record, journal)}

    def of_order(*types: str) -> list[Record]:
        return [r for r in records.values() if r.type in types and r.data.get("order_id") == order_id]

    requests, decisions = of_order(_REQUEST), of_order(*_DECISIONS)
    if not requests:
        raise UnknownOrderError(f"the journal holds no request for order {order_id!r}")
    # A decision's cause is the request that created the order. Another request
    # with this id changed nothing. Without a decision, the first one counts.
    request = records[decisions[0].cause] if decisions else requests[0]
    chain = [request]
    while chain[-1].cause is not None:
        chain.append(records[chain[-1].cause])
    results = [r for r in of_order(*_RESULTS) if r.sequence > request.sequence]
    found = {r.sequence: r for r in (*chain, *decisions[:1], *results)}
    return Explanation(order_id, tuple(found[number] for number in sorted(found)), journal.incomplete)


def _record(line: str) -> Record:
    event = json.loads(line)
    return Record(
        event["sequence"],
        event["type"],
        event["source"],
        datetime.fromisoformat(event["time"]),
        datetime.fromisoformat(event["recorded"]),
        event["cause"],
        MappingProxyType(event["data"]),
    )
