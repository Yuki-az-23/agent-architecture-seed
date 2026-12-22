# Lessons from earlier tasks

- M1.1 Define the module contract in core/: a person decided: A) The start-up code registers every adapter and plugin by hand, one line each, so it is always visible what runs and in which order. Each test gets its own registry.
- M2.1 Define how events pass between modules in core/: a person decided: A) Each adapter translates its provider's format into the project's standard events. The data engine checks them, numbers them and hands them on one by one, in one order for all receivers, so that a replay gives exactly the same events.
- M2.2 Build the data engine with schema, delivery and replay: The data engine drops events that subscribers submit during `replay`, because the recording already holds them; runtime parity work (M5) must allow for this when a new subscriber is meant to derive events from a replay.
