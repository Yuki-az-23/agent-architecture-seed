"""Adapters for outside providers. Each keeps its provider's format to itself.

`StandIn` replaces any of them in a replay.
"""

from adapters.example import AdapterError, ExampleAdapter
from adapters.stand_in import StandIn

__all__ = ["AdapterError", "ExampleAdapter", "StandIn"]
