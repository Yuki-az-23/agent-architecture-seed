# Notices

## M5.2: Decide how modules read the time in both modes

A person is needed, because this changes the architecture, and no research paper settles it.

When old events are replayed, what time should modules see?
A: the time our program recorded when it accepted each event. For: time-based decisions repeat. Against: one more recorded field; time stands still during handling.
B: the provider's time on the event. For: nothing new to store. Against: it can go backwards and hides arrival delays.
C: today's computer time. For: simplest. Against: replays behave differently.
I would take A. The evidence is indirect: two recent preprints, neither testing this exact choice.
What was found:
- arXiv:1705.05937 Engineering Record And Replay For Deployability: Extended Technical Report: says nothing direct about it
- arXiv:1407.6062 SMaRtLight: A Practical Fault-Tolerant SDN Controller: says nothing direct about it
- arXiv:1603.07351 Non-determinism in Byzantine Fault-Tolerant Replication: says nothing direct about it
- arXiv:2301.02444 High-Performance Deterministic Concurrency using Lingua Franca: says nothing direct about it
- arXiv:1905.12133 One SQL to Rule Them All: says nothing direct about it
- The validator's view: None of the abstracts states a finding about what a clock should show during a replay: they cover low-overhead record and replay, SDN fault tolerance, non-determinism in Byzantine replication, deterministic reactor performance and event-time semantics in SQL, so applying any of them to recorded acceptance time versus event time or present time needs an added step, and a person should decide.
- arXiv:2608.14601 OneBarrier: What a Network Must Provide for Transparent Fault Tolerance to Be Free: says nothing direct about it
- arXiv:2607.04958 Look-Ahead-Freedom as Temporal Non-Interference: A Verifiable Correctness Property for Backtesting and Agentic Trading Pipelines: says nothing direct about it
- The validator's view: Neither abstract states a finding about what a clock should show in a replay: OneBarrier lists virtual time as one of several parts of a determinism shim for crash recovery, without comparing clock designs or recording a time per event, and the look-ahead paper separates availability from reference time for bias checking, so applying either to option A over B or C takes an added inference.

To go ahead, give your decision: python3 -m agent_loop answer M5.2 "your words"
To let it try again as it is: python3 -m agent_loop retry M5.2
To leave it out: python3 -m agent_loop drop M5.2
