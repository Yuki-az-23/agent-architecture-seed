"""The start-up part: the only place where the mode, live or replay, is chosen.

See `docs/runtime-parity.md` for how to use it, and the package docstring of
`core` for the rules on the mode.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from enum import Enum
from typing import TextIO

from core import Kind, Module
from kernel import Kernel
from registry import Registry

__all__ = ["Mode", "Runtime"]


class Mode(Enum):
    """Whether the program trades with its providers or repeats a recording."""

    LIVE = "live"
    REPLAY = "replay"


class Runtime:
    """One run of the program: its `kernel`, and its `modules` by name."""

    def __init__(
        self,
        mode: Mode,
        *,
        registry: Registry,
        stand_ins: Registry,
        data: Callable[..., Module],
        subscribers: Iterable[Callable[[], Module]],
        plugins: Iterable[str],
        adapters: Iterable[str],
        live: Callable[[Mapping[str, Module]], None],
    ) -> None:
        """Create every module and add it to the kernel: data engine, subscribers, plugins, adapters.

        `registry` holds the plugins and the real adapters, and `stand_ins` a
        stand-in under the name of each adapter. `plugins` and `adapters` are
        the registered names to create. `data` creates the data engine. It is
        called with the keyword `replaying`, and its result must have a
        `replay` method. `live` receives `modules` and makes the adapters
        submit their events; it is called only when live.
        """
        self._replaying = Mode(mode) is Mode.REPLAY  # an unknown mode raises, so it can't run live by mistake
        self._live = live
        self._data = data(replaying=self._replaying)
        self.kernel = Kernel(registry)
        self.modules: dict[str, Module] = {}
        self._add(self._data)
        for create in subscribers:
            self._add(create())
        for name in plugins:
            self._add(registry.create(Kind.PLUGIN, name))
        for name in adapters:
            self._add((stand_ins if self._replaying else registry).create(Kind.ADAPTER, name))

    def run(self, recording: TextIO | None = None) -> None:
        """Start the kernel, deliver all events, and stop the kernel, also after an error.

        The events come from `recording` in a replay, which needs one. When
        live they come from the adapters, and `recording` is not used.
        """
        if self._replaying and recording is None:
            raise ValueError("a replay needs a recording")
        self.kernel.start()
        try:
            if self._replaying:
                self._data.replay(recording)
            else:
                self._live(self.modules)
        finally:
            self.kernel.stop()

    def _add(self, module: Module) -> None:
        self.kernel.add(module)
        self.modules[module.name] = module
