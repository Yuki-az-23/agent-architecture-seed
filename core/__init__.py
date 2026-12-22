"""The contract every module, adapter and plugin follows.

Registration is explicit: the program's start-up code creates a registry
object, registers a factory for each adapter and plugin by kind (`Kind`) and
name, one line each, and hands the registry to the kernel. Importing a file
registers nothing, and nothing is discovered by scanning. So the parts and
their order stay visible, and each test can have its own registry.

Shared state has one writer per value: a module writes shared state only under
its own name, and can read what any module published (`Context`).

This package holds interfaces only and names no provider.
"""

from core.contract import Adapter, Context, Kind, Module, Plugin

__all__ = ["Adapter", "Context", "Kind", "Module", "Plugin"]
