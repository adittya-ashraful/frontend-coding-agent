"""Frontend Agent package with lazy exports."""

from __future__ import annotations

from typing import Any

__all__ = ["agent", "create_composite_backend", "create_frontend_agent", "resolve_model"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from src import agent as _agent_mod

        return getattr(_agent_mod, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
