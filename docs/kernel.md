# Kernel

The kernel in `kernel/` starts and stops the project's modules and holds their shared state.

## Contract

The interfaces live in `core/`:

- A `Module` has a `name` that never changes, `start(context)` and `stop()`. An `Adapter` is a module that talks to an outside provider. A `Plugin` is a module that extends the project's own logic.
- A `Context` is a module's access to the shared state. The kernel gives each module its own when it starts it. `publish(key, value)` writes under the module's own name only. `read(module, key)` reads what any module published, and raises `KeyError` when there is no such value.

`core/` also defines how events pass between modules: `Event`, `EventSink` and `EventStream`. The kernel takes no part in that; see the docstrings in `core/`.

## Registration

The start-up code registers a factory for every adapter and plugin by hand in a `Registry`, one line each, and hands the registry to the kernel. Nothing is registered by an import or found by scanning.

Modules are then added to the kernel before the start:

- `add_registered(kind, name)` creates the module through the registry and adds it.
- `add(module)` adds a `Module` object directly.

The kernel refuses a second module with the same `Module.name` with `DuplicateModuleError`, because shared state is kept per module name. This also applies to an adapter and a plugin that share a name.

To run the whole program, live or from a recording, let `Runtime` in `kernel/runtime.py` build the kernel (see [runtime-parity.md](runtime-parity.md)).

## Example

```python
from core import Kind, Plugin
from kernel import Kernel
from registry import Registry


class Greeter(Plugin):
    name = "greeter"

    def start(self, context):
        context.publish("greeting", "hello")

    def stop(self):
        pass


registry = Registry()
registry.register(Kind.PLUGIN, "greeter", Greeter)

kernel = Kernel(registry)
kernel.add_registered(Kind.PLUGIN, "greeter")
kernel.start()
kernel.stop()
```

## Lifecycle

`Kernel.state` is one of four states: created, running, stopped or failed. These are the only allowed steps:

| State | Step | On success | On failure |
| --- | --- | --- | --- |
| created | add | created | created |
| created | start | running | failed |
| running | stop | stopped | failed |

Any other step raises `LifecycleError` with the current state and the refused step. A stopped or failed kernel can't be started again, so create a new one.

- `start()` starts the modules in the order they were added. The state becomes running once all have started.
- `stop()` stops them in reverse order.
- When a module fails to start, the kernel stops the modules that had already started, in reverse order, and raises `StartError`. It names the module in `module`, keeps the original exception as `__cause__`, and lists modules that then failed to stop in `stop_failures`. The kernel does not call `stop()` on the module that failed, so a module must release what it acquired before it raises from `start`.
- When modules fail to stop, the kernel still stops the others and then raises `StopError`, with every exception by module name in `failures`.

## Milestone M1 summary

M1 delivers the runtime shell: the module contract in `core/`, the registry for adapters and plugins in `registry/`, and the kernel in `kernel/`. A module can be registered, found by kind and name, started and stopped, and can share state with other modules. The tests are `test/test_core.py`, `test/test_registry.py` and `test/test_kernel.py`. M1 added no adapters or plugins. M2 added an example adapter for an invented provider in `adapters/` (see [data-engine.md](data-engine.md)). There are no adapters for real providers and no plugins yet.
