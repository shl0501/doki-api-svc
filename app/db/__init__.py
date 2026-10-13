"""Declarative models are independent of configured application sessions.

Session exports retain their public names and normal Settings validation, but
are resolved only when requested. Importing Base must not create an app engine.
"""

from importlib import import_module
from typing import TYPE_CHECKING

from app.db.base import Base

if TYPE_CHECKING:
    from app.db.session import AsyncSessionLocal, engine, get_db

__all__ = ["AsyncSessionLocal", "Base", "engine", "get_db"]


def __getattr__(name: str):
    if name in {"AsyncSessionLocal", "engine", "get_db"}:
        return getattr(import_module("app.db.session"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(__all__))
