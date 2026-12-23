"""The project's plugins. They extend its own logic through the contract in `core` and contact no provider."""

from plugins.limit_buyer import LimitBuyer

__all__ = ["LimitBuyer"]
