"""The registry that start-up code fills and hands to the kernel.

See the package docstring of `core` for the registration rules.
"""

from __future__ import annotations

from collections.abc import Callable

from core import Adapter, Kind, Plugin

__all__ = ["DuplicateNameError", "Registry", "UnknownNameError", "WrongKindError"]

_BASES = {Kind.ADAPTER: Adapter, Kind.PLUGIN: Plugin}


class DuplicateNameError(ValueError):
    """The name is already registered for this kind."""


class UnknownNameError(LookupError):
    """The name is not registered for this kind."""


class WrongKindError(TypeError):
    """A factory returned an object that is not of the kind it was registered for."""


class Registry:
    """Factories for adapters and plugins, by kind and name. Starts empty."""

    def __init__(self) -> None:
        self._factories: dict[Kind, dict[str, Callable[[], Adapter | Plugin]]] = {kind: {} for kind in Kind}

    def register(self, kind: Kind, name: str, factory: Callable[[], Adapter | Plugin]) -> None:
        """Store `factory`. Raise `DuplicateNameError` when `kind` already has `name`."""
        factories = self._factories[kind]
        if name in factories:
            raise DuplicateNameError(f"{kind.value} {name!r} is already registered")
        factories[name] = factory

    def create(self, kind: Kind, name: str) -> Adapter | Plugin:
        """Call the factory for `name` and return the new object.

        Raise `UnknownNameError` when `kind` has no such name, and
        `WrongKindError` when the factory returns an object of another type.
        """
        factories = self._factories[kind]
        if name not in factories:
            known = ", ".join(map(repr, factories)) or "none"
            raise UnknownNameError(f"unknown {kind.value} {name!r}; registered: {known}")
        part = factories[name]()
        if not isinstance(part, _BASES[kind]):
            raise WrongKindError(f"the factory for {kind.value} {name!r} returned type {type(part).__name__}")
        return part
