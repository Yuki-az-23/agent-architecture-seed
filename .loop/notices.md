# Notices

## M2.1: Define how events pass between modules in core/

A person is needed, because this changes the architecture, and no research paper settles it.

Where should raw provider data become our standard events, and how should they be delivered?
A (recommended): adapters translate; the data engine checks, numbers and delivers events one by one. For: provider formats stay out, simple order and replay. Against: a slow subscriber delays everyone.
B: the data engine translates. For: translation in one place. Against: provider formats leak into data/, conflicting with the current milestone rule.
C: queues or threads. For: slow subscribers are isolated. Against: order and replay need extra work.
I would take A. The papers touch only ordering and replay, not the boundary.
What was found:
- doi:10.1145/3312527 Online event processing: says nothing direct about it
- arXiv:2301.02444 High-Performance Deterministic Concurrency using Lingua Franca: says nothing direct about it
- arXiv:2103.00170 Data Management in Microservices: State of the Practice, Challenges, and Research Directions: says nothing direct about it
- arXiv:2104.01146 An Empirical Characterization of Event Sourced Systems and Their Schema Evolution -- Lessons from Industry: says nothing direct about it
- The validator's view: None of the four abstracts states a finding about where raw provider data should become canonical events or about synchronous, single-order delivery between in-process modules; the closest, on Lingua Franca, shows that deterministic concurrency can perform well, which weakens the case against threads but does not test this choice, so a person should decide.
- arXiv:1805.06267 Efficient and Deterministic Record & Replay for Actor Languages: says nothing direct about it
- arXiv:2105.00069 Unbiased Deterministic Total Ordering of Parallel Simulations with Simultaneous Events: says nothing direct about it
- arXiv:2408.00440 An Empirical Study on Challenges of Event Management in Microservice Architectures: says nothing direct about it
- The validator's view: None of the abstracts tests where raw provider data should become canonical events or compares synchronous with queued delivery inside one process: they show only that actor programs can be replayed from traces at low overhead, that parallel simulations need a consistent total event order, and that microservice developers struggle with ordering and schemas, so applying any of them here takes an extra step and a person should decide.

To go ahead, give your decision: python3 -m agent_loop answer M2.1 "your words"
To let it try again as it is: python3 -m agent_loop retry M2.1
To leave it out: python3 -m agent_loop drop M2.1
