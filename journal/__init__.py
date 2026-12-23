"""The journal: an append-only, chained file of text records. See `docs/journal.md`."""

from journal.chain import Head, Journal, JournalError, JournalWriter, read

__all__ = ["Head", "Journal", "JournalError", "JournalWriter", "read"]
