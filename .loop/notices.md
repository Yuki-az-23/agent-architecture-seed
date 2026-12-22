# Notices

## M3.1: Define how orders reach adapters and results return

A person is needed, because this changes the architecture, and no research paper settles it.

How should orders reach an adapter, and what if sending raises an error?

A) The adapter offers a send function, found by its name. Acceptances, fills and rejections return only as recorded events, possibly before sending finishes. An error means "outcome unknown": don't assume failure or blindly resend.
For: safe after timeouts. Against: orders can stay unresolved.

B) Same, but an error guarantees no order was placed.
For: simpler retries. Against: adapters can't promise this after a lost reply.

C) Sending returns the result directly.
For: simple to call. Against: a second, unrecorded result path, breaking rebuilding from events.

I'd take A. No research found that settles this.
What was found:
- arXiv:2609.29095 Where Does Exactly-Once Live? Model, Harness, and Tool-Contract Effects on Duplicate Side Effects in LLM Agents: says nothing direct about it
- arXiv:2611.06924 Replay Is a Family of Assertions: Fork-Safety in Event-Sourced Agent Runtimes: says nothing direct about it
- The validator's view: Neither abstract tests handing orders to a named adapter through a published interface with results returning only as events: the first measures duplicate writes by LLM agents and only by inference bears on what an exception means or on carrying an own order id, and the second analyses replay and fork safety in agent runtimes, so a person should decide.

To go ahead, give your decision: python3 -m agent_loop answer M3.1 "your words"
To let it try again as it is: python3 -m agent_loop retry M3.1
To leave it out: python3 -m agent_loop drop M3.1
