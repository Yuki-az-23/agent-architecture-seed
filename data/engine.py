"""The data engine: checks, numbers, records, delivers and replays events.

It is also the `Clock`. Each recorded line holds, as `recorded`, the time at
which the engine accepted the event, and the clock shows it during the delivery.
As `cause` it holds the number of the event during whose delivery this one was
submitted, or null when that was between deliveries. No receiver sees the cause.

Delivery, in addition to what `core.EventStream` promises:

- A subscriber that raises an `Exception` is logged and stays subscribed. The
  event still reaches the others, and `submit` does not raise.
- An event submitted by a subscriber is checked, numbered and recorded at once,
  and delivered after the current event has reached every subscriber.
- Other threads calling `submit` wait until the delivery in progress ends.

A recording has one JSON object per line, in sequence order. `replay` delivers
it with the recorded numbers, times and causes. The recording already holds what
subscribers submitted in the first run, so during a replay their submissions
are checked and then dropped. A subscriber therefore can't add new events to a
replay. An engine made with `replaying=True` is in a replay from the start, also
before `replay` is called: it drops every submission and never reads the source
of live time.
"""

from __future__ import annotations

import json
import logging
import threading
from collections import deque
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import TextIO

from core import Clock, Context, Event, EventSink, EventStream, Module
from data.schema import SCHEMAS, validate

_KEYS = {"sequence", "type", "source", "time", "recorded", "cause", "data"}
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _system_time() -> datetime:
    return datetime.now(timezone.utc)


class RecordingError(ValueError):
    """A recording was refused at line `line`, counted from 1."""

    def __init__(self, line: int, problem: str) -> None:
        super().__init__(f"recording line {line}: {problem}")
        self.line = line


class DataEngine(Module, EventSink, EventStream, Clock):
    """The module `data`. It publishes itself as `sink`, `stream` and `clock`."""

    name = "data"

    def __init__(
        self,
        record: TextIO | None = None,
        live_time: Callable[[], datetime] = _system_time,
        replaying: bool = False,
    ) -> None:
        """Write each accepted event to `record`, which the caller opens and closes.

        `live_time` returns the present time, with a time zone. Set `replaying`
        when the events will come from `replay`.
        """
        self._record = record
        self._live_time = live_time
        self._replay_only = replaying
        self._latest = _EPOCH  # the latest time given or recorded
        self._current: datetime | None = None  # of the event being delivered
        self._cause: int | None = None  # the number of the event being delivered
        self._replayed = _EPOCH  # of the last event delivered from a recording
        self._from_recording = replaying
        self._subscribers: list[Callable[[Event], None]] = []
        self._pending: deque[tuple[Event, datetime]] = deque()
        self._next = 1
        self._delivering = False
        self._replaying = False
        self._lock = threading.RLock()

    def start(self, context: Context) -> None:
        context.publish("sink", self)
        context.publish("stream", self)
        context.publish("clock", self)

    def stop(self) -> None:
        pass

    def now(self) -> datetime:
        # No lock for these two: another thread must not wait for a delivery or a replay.
        current = self._current
        if current is not None:
            return current
        if self._from_recording:
            return self._replayed
        with self._lock:
            if self._pending:  # left by an interrupted delivery
                return self._pending[0][1]
            return self._read_live_time()

    def subscribe(self, receive: Callable[[Event], None]) -> None:
        self._subscribers.append(receive)

    def submit(self, type: str, source: str, time: datetime, data: Mapping[str, object]) -> None:
        time, data = validate(type, source, time, data)
        with self._lock:
            if not (self._replaying or self._replay_only):
                event = Event(type, source, time, self._next, data)
                recorded = self._read_live_time()
                self._from_recording = False
                self._accept(event, recorded, self._cause)

    def replay(self, recording: TextIO) -> None:
        """Deliver the events of `recording`, one line at a time.

        It must continue this engine's sequence, so a whole recording needs a
        new engine. A bad line raises `RecordingError`; the events on the lines
        before it have been delivered by then. Open a file with
        `errors="replace"`, so that undecodable bytes are reported by line too.
        """
        with self._lock:
            if self._delivering or self._replaying:
                raise RuntimeError("can't replay during a delivery or another replay")
            self._replaying = self._from_recording = True
            try:
                for number, line in enumerate(recording, start=1):
                    try:
                        event, recorded, cause = _decode(line)
                        if event.sequence != self._next:
                            raise ValueError(f"sequence gap: expected {self._next}, found {event.sequence}")
                        if recorded < self._replayed:
                            raise ValueError(f"damaged: recorded time {recorded.isoformat()} is earlier than the one before")
                    except ValueError as error:
                        raise RecordingError(number, str(error)) from error
                    self._latest = max(self._latest, recorded)
                    self._accept(event, recorded, cause)
            finally:
                self._replaying = False

    def _read_live_time(self) -> datetime:
        self._latest = max(self._latest, self._live_time().astimezone(timezone.utc))
        return self._latest

    def _accept(self, event: Event, recorded: datetime, cause: int | None) -> None:
        # Record first: when writing fails, the number stays unused.
        if self._record is not None:
            self._record.write(_encode(event, recorded, cause))
        self._next += 1
        self._pending.append((event, recorded))
        if self._delivering:
            return
        self._delivering = True
        try:
            while self._pending:
                current, self._current = self._pending.popleft()
                self._cause = current.sequence
                if self._replaying:
                    self._replayed = self._current
                for receive in tuple(self._subscribers):
                    try:
                        receive(current)
                    except Exception:
                        logging.getLogger(__name__).exception(
                            "subscriber %r failed on event %d", receive, current.sequence
                        )
        finally:
            self._delivering = False
            self._current = self._cause = None


def _encode(event: Event, recorded: datetime, cause: int | None) -> str:
    return json.dumps({
        "sequence": event.sequence,
        "type": event.type,
        "source": event.source,
        "time": event.time.isoformat(),
        "recorded": recorded.isoformat(),
        "cause": cause,
        "data": {name: str(value) for name, value in event.data.items()},
    }) + "\n"


def _decode(line: str) -> tuple[Event, datetime, int | None]:
    """Turn a line back into a checked event, its recorded time and its cause, or raise `ValueError`."""
    if not line.isascii():  # `_encode` writes ASCII only
        raise ValueError("damaged: not ASCII")
    record = json.loads(line)
    if not isinstance(record, dict) or set(record) != _KEYS:
        raise ValueError(f"damaged: expected an object with the keys {sorted(_KEYS)}")
    if type(record["sequence"]) is not int or not isinstance(record["time"], str):
        raise ValueError("damaged: wrong type of sequence or time")
    if not isinstance(record["recorded"], str):
        raise ValueError("damaged: wrong type of recorded time")
    recorded = datetime.fromisoformat(record["recorded"])
    if recorded.utcoffset() != timedelta(0):
        raise ValueError(f"damaged: recorded time {record['recorded']!r} is not in UTC")
    cause = record["cause"]
    if cause is not None and (type(cause) is not int or not 1 <= cause < record["sequence"]):
        raise ValueError(f"damaged: cause {cause!r} is not an earlier event")
    kind, data = record["type"], record["data"]
    if isinstance(kind, str) and kind in SCHEMAS and isinstance(data, dict):
        for name, value in data.items():
            if SCHEMAS[kind].get(name) is Decimal and isinstance(value, str):
                try:
                    data[name] = Decimal(value)
                except InvalidOperation:
                    pass  # left as str, which `validate` refuses by name
    time, data = validate(kind, record["source"], datetime.fromisoformat(record["time"]), data)
    return Event(kind, record["source"], time, record["sequence"], data), recorded, cause
