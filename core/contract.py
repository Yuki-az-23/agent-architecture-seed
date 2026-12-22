"""The interfaces of the core contract. See the package docstring for the rules."""

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import Enum


class Kind(Enum):
    """The two kinds of part that can be registered, each under a name.

    Callers can rely on there being no other kind.
    """

    ADAPTER = "adapter"
    PLUGIN = "plugin"


class Context(ABC):
    """What a module receives in `start`: its access to the shared state.

    A context belongs to one module. The implementer must store what that
    module publishes under the module's own name, so each value has one writer.
    """

    @abstractmethod
    def publish(self, key: str, value: object) -> None:
        """Set `key` under the receiving module's own name, replacing its earlier value."""

    @abstractmethod
    def read(self, module: str, key: str) -> object:
        """Return what the module named `module` published as `key`.

        Raise `KeyError` when it has published no such value.
        """


class Module(ABC):
    """A part of the program that can be started and stopped.

    An implementer must provide `name`, `start` and `stop`. A class that lacks
    one of them can't be instantiated.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """The name the module's shared state is published under. It must never change."""

    @abstractmethod
    def start(self, context: Context) -> None:
        """Begin work. Use `context` for all shared state, and raise if starting fails."""

    @abstractmethod
    def stop(self) -> None:
        """End work and release everything `start` acquired."""


class Adapter(Module):
    """A module that is the boundary to an outside provider.

    An implementer must keep everything specific to the provider inside the
    adapter. Callers can rely on the `Module` methods only.
    """


class Plugin(Module):
    """A module that extends the project's own logic.

    An implementer must not talk to an outside provider, which is an adapter's
    job. Callers can rely on the `Module` methods only.
    """
