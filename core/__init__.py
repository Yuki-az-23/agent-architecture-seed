"""The contract every module, adapter and plugin follows.

Registration is explicit: the program's start-up code creates a registry
object, registers a factory for each adapter and plugin by kind (`Kind`) and
name, one line each, and hands the registry to the kernel. Importing a file
registers nothing, and nothing is discovered by scanning. So the parts and
their order stay visible, and each test can have its own registry.

Shared state has one writer per value: a module writes shared state only under
its own name, and can read what any module published (`Context`).

Events pass through the data engine. An adapter translates raw provider data
into canonical fields and submits them (`EventSink`). The data engine checks
and numbers them, and delivers each `Event` to all subscribers in one order
(`EventStream`). It publishes both interfaces in its `Context`, where other
modules read them, so it must start before them. A module that must not miss
an event must subscribe before the adapters start.

This package holds only interfaces and the `Event` they pass on, and names no
provider.
"""

from core.contract import Adapter, Context, Event, EventSink, EventStream, Kind, Module, Plugin

__all__ = ["Adapter", "Context", "Event", "EventSink", "EventStream", "Kind", "Module", "Plugin"]
