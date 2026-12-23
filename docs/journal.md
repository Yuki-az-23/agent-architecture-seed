# Journal

`journal/` keeps the lines of a recording in an append-only, chained file, which shows later changes and rebuilds the state after a crash. It does not interpret the lines and imports no other subsystem.

## Use

The writer fits as `record` of `DataEngine`, and the reader as `recording` of `Runtime.run` (see [runtime-parity.md](runtime-parity.md)). Here `start_up` is the function described there:

```
with JournalWriter("run-1.journal") as journal:   # a new file for each run
    start_up(Mode.LIVE, journal).run()
    head = journal.head                           # keep this somewhere else

start_up(Mode.REPLAY).run(read("run-1.journal", expected=head))
```

- `JournalWriter(path)` creates the file. A file that exists raises `FileExistsError` and stays unchanged.
- `write(line)` appends one record, and returns after it is flushed and synced to disk. There is no method to change or remove a record.
- After a failed write every further write raises `RuntimeError`, because the file may end in half a record. The data engine writes before it delivers, so an event that can't be written is not delivered, and an order whose request or approval can't be written is not sent.
- `head` is `Head(count, hash)`: the number of records and the last hash.
- One writer writes one file. It does not lock: the data engine already calls it from one thread at a time.

## Format

One record is one line of ASCII JSON, ended by a line feed, with the keys in this order:

```
{"place": 1, "line": "<the original line>", "hash": "<64 hex digits>"}
```

`place` counts from 1. `line` is the written text, with its own line end escaped. `hash` is SHA-256 over the UTF-8 bytes of: the hash of the record before (64 zeros for the first), the place in decimal, a line feed, and the line.

## Reading

`read(path, expected=None)` checks the whole file before it returns, so nothing is replayed from a journal that fails. It holds the whole journal in memory.

- A changed, removed, inserted or swapped record raises `JournalError`, whose `place` is the first bad record. A record must match the written bytes exactly.
- With `expected`, the journal must hold at least `expected.count` records, and record number `expected.count` must have `expected.hash`. Otherwise `JournalError` names the first missing place, or `expected.count` when the hash differs.
- A last line without its line end is not reported as a change. The result gives its place as `incomplete` (else `None`) and leaves it out.

**Records cut off at the end are not detected without the expected head**: what is left is a valid chain. Keep the head outside the journal file, where whoever can change the file can't change it.

## Recovery

1. `journal = read(path, expected=head)`, with the latest head that was kept.
2. Look at `journal.incomplete`. A value means that the last write was cut short.
3. Replay with the settings of the live run: `start_up(Mode.REPLAY).run(journal)`.

The replay rebuilds the state after the last complete record. An event is recorded before it is delivered, so this can include an event that the live run had not yet handled. An order whose request is recorded and whose decision is not was never sent, and stays created. One whose approval is recorded and whose results are not stays open and is not sent again (see the package docstring of `core/`). It may or may not have reached the provider, so check there.

## Limits

- Someone who can rewrite the whole file and also the kept head is not detected. The hashes use no secret key.
- Records after the expected head are checked by the chain alone, so cutting some of them off is not detected.
- Continuing a live run in the same journal is not covered. The writer only creates new files.
- A write whose sync failed can leave a complete record. A replay then delivers an event that the live run did not.
- The file is not repaired. A crash that leaves other damage than a missing line end, such as a block of zeros followed by a line feed, is reported as a change.
- The journal holds only what is written to it. Settings such as risk checks and opening balances are not in it.
