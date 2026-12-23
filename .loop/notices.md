# Notices

## M5.1: Decide how orders and adapters behave in a replay

A person is needed, because this changes the architecture, and no research paper settles it.

When replaying a past run, where should orders come from?
A: Record each order request as an event. For: orders from people and plugins both come back, in order. Against: a slow provider connection delays everyone else.
B: Let plugins decide again. For: tests changed logic. Against: people's orders are lost, and results may not match.
C: Keep requests in a second file. For: events stay unchanged. Against: two files must stay in step.
I would take A: it replays what actually happened. No research found compares these, so this is engineering judgment.
What was found:
- arXiv:2611.06924 Replay Is a Family of Assertions: Fork-Safety in Event-Sourced Agent Runtimes: says nothing direct about it
- arXiv:2602.23193 ESAA: Event Sourcing for Autonomous Agents in LLM-Based Software Engineering: says nothing direct about it
- arXiv:1805.06267 Efficient and Deterministic Record & Replay for Actor Languages: says nothing direct about it
- arXiv:1503.03653 Adaptive Logging for Distributed In-memory Databases: says nothing direct about it
- doi:10.1109/ICDE.2014.6816685 Rethinking main memory OLTP recovery: says nothing direct about it
- The validator's view: No abstract compares recording order requests as events with deciding again or keeping a separate command file: the closest, arXiv:2611.06924, says committed results must be served from the record without re-execution, which fits the no-real-adapter rule but not the question of where orders come from, and the others are analogies from agent, actor and database systems, one of them without an abstract.

To go ahead, give your decision: python3 -m agent_loop answer M5.1 "your words"
To let it try again as it is: python3 -m agent_loop retry M5.1
To leave it out: python3 -m agent_loop drop M5.1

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
