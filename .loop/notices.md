# Notices

## M6.2: Decide how decisions and their causes are recorded

A person is needed, because this changes the architecture, and no research paper settles it.

How should the system record why an order was sent?
A: As events in the existing stream, saved before the order goes out, each noting which event caused it. For: one ordered record. Against: the rule on who may submit events must change.
B: In a separate journal. For: events stay unchanged. Against: two records to keep in order.
C: Record nothing new and recalculate later. For: smallest change. Against: changed code or settings give wrong answers, and not every decision is recorded.
I would take A, with decisions only explaining, never changing orders. Papers support recording before acting, but I found none comparing A with B directly.
What was found:
- arXiv:2609.38266 Janus: Evidence-Before-Effect Sagas and Offline-Verifiable Provenance for Agentic LLMs: says nothing direct about it
- arXiv:2601.17744 Faramesh: A Protocol-Agnostic Execution Control Plane for Autonomous Agent Systems: says nothing direct about it
- arXiv:2605.21997 The Log is the Agent: Event-Sourced Reactive Graphs for Auditable, Forkable Agentic Systems: says nothing direct about it
- arXiv:2611.06924 Replay Is a Family of Assertions: Fork-Safety in Event-Sourced Agent Runtimes: says nothing direct about it
- arXiv:1503.03653 Adaptive Logging for Distributed In-memory Databases: says nothing direct about it
- The validator's view: Janus and Faramesh describe recording verdicts before an effect and ActiveGraph describes lineage from a single event log, but no abstract states a finding on whether decisions and causes belong in the event stream (A), in a separate journal (B) or should be re-derived by replay (C), so choosing A takes an added step and a person should decide.

To go ahead, give your decision: python3 -m agent_loop answer M6.2 "your words"
To let it try again as it is: python3 -m agent_loop retry M6.2
To leave it out: python3 -m agent_loop drop M6.2
