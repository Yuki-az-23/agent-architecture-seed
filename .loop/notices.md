# Notices

## M4.1: Decide how fills report fees and currency

A person is needed, because this changes the architecture, and no research paper settles it.

When a trade fills, how should we record its fee?
A: Fee in the same currency as the price. Simple: each fill shows its whole cost. But it can't record fees charged in another currency.
B: Fee with its own currency. Handles those fees, and balances per currency stay exact. But a single profit figure then needs exchange rates.
C: Fee sent separately, later. Suits late billing, but fills alone no longer give balances.
I'd take B, not the recommended A: some crypto venues charge the fee in the asset you receive (Alpaca documents this). I found no research paper that settles this.
What was found:
- arXiv:2109.10958 Who are the arbitrageurs? Empirical evidence from Bitcoin traders in the Mt. Gox exchange platform: says nothing direct about it
- arXiv:1407.1898 On Double-Entry Bookkeeping: The Mathematical Treatment: says nothing direct about it
- The validator's view: Neither abstract states a finding about how a fill should report its fee and currency: one studies the profitability of arbitrage on Mt. Gox after transaction costs, and the other generalizes double-entry bookkeeping to multi-dimensional vectors, so applying either to this choice needs an added step and a person should decide.

To go ahead, give your decision: python3 -m agent_loop answer M4.1 "your words"
To let it try again as it is: python3 -m agent_loop retry M4.1
To leave it out: python3 -m agent_loop drop M4.1

## M4.2: Decide how provider account figures arrive

A person is needed, because this changes the architecture, and no research paper settles it.

How should a provider's positions and balances reach the portfolio?
A: as recorded events, closed by a figure count. Replayable, but the receiver must assemble them.
B: the portfolio asks the adapter. Simple, but unrecorded, so replay can't reconcile.
C: one nested event. Arrives whole, but schema and recording must change.
I would take A. The evidence is only by analogy. Also note: requiring contained fills first doesn't cover a newer fill, missing from the figures, arriving before the snapshot closes. The contract should say how that is handled.
What was found:
- 2611.06924 Replay Is a Family of Assertions: Fork-Safety in Event-Sourced Agent Runtimes: could not be checked
- export.arxiv.org did not answer: The read operation timed out. Once it answers again, use `retry`, and the search starts over.
- arXiv:2010.12597 DBLog: A Watermark Based Change-Data-Capture Framework: says nothing direct about it
- arXiv:2609.08160 Generalized DBLog: A Verified Contract for Interleaving Copied Rows with a Change Log: says nothing direct about it
- doi:10.14778/3476311.3476389 Watermarks in stream processing systems: semantics and comparative analysis of Apache Flink and Google cloud dataflow: says nothing direct about it
- arXiv:2104.01146 An Empirical Characterization of Event Sourced Systems and Their Schema Evolution -- Lessons from Industry: says nothing direct about it
- The validator's view: None of the abstracts compares recorded snapshot events with a queried interface or a nested event for bringing external account figures into a system: the two DBLog papers cover database change capture, the watermark paper covers event-time completeness, and the event-sourcing study reports general challenges, so each needs an added step of analogy to reach this decision.

To go ahead, give your decision: python3 -m agent_loop answer M4.2 "your words"
To let it try again as it is: python3 -m agent_loop retry M4.2
To leave it out: python3 -m agent_loop drop M4.2
