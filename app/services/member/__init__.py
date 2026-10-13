"""Resolve public member services on demand, keeping submodule imports isolated."""

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.member.delete import delete_me
    from app.services.member.profile import get_me
    from app.services.member.upsert import get_or_create_social_member

__all__ = ["get_or_create_social_member", "get_me", "delete_me"]

_EXPORT_MODULES = {
    "get_or_create_social_member": "app.services.member.upsert",
    "get_me": "app.services.member.profile",
    "delete_me": "app.services.member.delete",
}


def __getattr__(name: str):
    module = _EXPORT_MODULES.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(import_module(module), name)


def __dir__():
    return sorted(set(globals()) | set(__all__))
