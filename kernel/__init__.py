"""The kernel: starts and stops the project's modules and holds their shared state.

See `docs/kernel.md` for the lifecycle, and the package docstring of `core`
for the rules on registration and shared state.
"""

from __future__ import annotations

from enum import Enum

from core import Context, Kind, Module
from registry import Registry

__all__ = ["DuplicateModuleError", "Kernel", "LifecycleError", "StartError", "State", "StopError"]


class State(Enum):
    """Where a kernel is in its lifecycle."""

    CREATED = "created"
    RUNNING = "running"
    STOPPED = "stopped"
    FAILED = "failed"


# Every allowed step: (state, step) -> (state on success, state on failure).
_MOVES = {
    (State.CREATED, "add"): (State.CREATED, State.CREATED),
    (State.CREATED, "start"): (State.RUNNING, State.FAILED),
    (State.RUNNING, "stop"): (State.STOPPED, State.FAILED),
}


class LifecycleError(RuntimeError):
    """The step is not allowed in the kernel's current state."""


class DuplicateModuleError(ValueError):
    """The kernel already has a module with this name."""


class StopError(RuntimeError):
    """Modules failed to stop. `failures` maps each one's name to its exception."""

    def __init__(self, failures: dict[str, Exception]) -> None:
        super().__init__(f"modules failed to stop: {_describe(failures)}")
        self.failures = failures


class StartError(RuntimeError):
    """The module `module` failed to start; `__cause__` is its exception.

    `stop_failures` maps the name of each module that then failed to stop to
    its exception.
    """

    def __init__(self, module: str, cause: Exception, stop_failures: dict[str, Exception]) -> None:
        message = f"module {module!r} failed to start: {cause!r}"
        if stop_failures:
            message += f"; modules that then failed to stop: {_describe(stop_failures)}"
        super().__init__(message)
        self.module = module
        self.stop_failures = stop_failures


def _describe(failures: dict[str, Exception]) -> str:
    return ", ".join(f"{name!r}: {error!r}" for name, error in failures.items())


class _ModuleContext(Context):
    """The shared state as one module sees it: write under its own name, read all."""

    def __init__(self, shared: dict[str, dict[str, object]], name: str) -> None:
        self._shared = shared
        self._name = name

    def publish(self, key: str, value: object) -> None:
        self._shared[self._name][key] = value

    def read(self, module: str, key: str) -> object:
        return self._shared[module][key]


class Kernel:
    """Runs modules once: add them, start, stop. A new run needs a new kernel."""

    def __init__(self, registry: Registry) -> None:
        self._registry = registry
        self._state = State.CREATED
        self._modules: dict[str, Module] = {}
        self._started: list[str] = []
        self._shared: dict[str, dict[str, object]] = {}

    @property
    def state(self) -> State:
        return self._state

    def add(self, module: Module) -> None:
        """Add `module`. Raise `DuplicateModuleError` when its name is taken."""
        self._outcomes("add")
        name = module.name
        if name in self._modules:
            raise DuplicateModuleError(f"the kernel already has a module named {name!r}")
        self._modules[name] = module
        self._shared[name] = {}

    def add_registered(self, kind: Kind, name: str) -> None:
        """Create the module registered as `kind` and `name`, and add it."""
        self._outcomes("add")
        self.add(self._registry.create(kind, name))

    def start(self) -> None:
        """Start the modules in the order they were added.

        When one fails, stop those already started and raise `StartError`.
        """
        succeeded, failed = self._outcomes("start")
        for name, module in self._modules.items():
            try:
                module.start(_ModuleContext(self._shared, name))
            except BaseException as error:  # an interrupt must not leave modules running either
                self._state = failed
                stop_failures = self._stop_started()
                if not isinstance(error, Exception):
                    raise
                raise StartError(name, error, stop_failures) from error
            self._started.append(name)
        self._state = succeeded

    def stop(self) -> None:
        """Stop the modules in reverse order.

        When some fail, still stop the others, then raise `StopError`.
        """
        succeeded, failed = self._outcomes("stop")
        failures = self._stop_started()
        self._state = failed if failures else succeeded
        if failures:
            raise StopError(failures)

    def _outcomes(self, step: str) -> tuple[State, State]:
        """Return the states `step` can lead to, or refuse it."""
        if (self._state, step) not in _MOVES:
            raise LifecycleError(f"can't {step} while the kernel is {self._state.value}")
        return _MOVES[self._state, step]

    def _stop_started(self) -> dict[str, Exception]:
        failures = {}
        while self._started:
            name = self._started.pop()
            try:
                self._modules[name].stop()
            except Exception as error:
                failures[name] = error
        return failures
