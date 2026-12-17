"""Registry and discovery helpers for GeoHarvest AI competing scientific experts."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar, overload

from geoharvest_ai.experts.base import BaseExpert

ExpertT = TypeVar("ExpertT", bound=BaseExpert)


class ExpertRegistry:
    """In-memory class registry mapping canonical expert names to ``BaseExpert`` subclasses."""

    def __init__(self) -> None:
        self._experts: dict[str, type[BaseExpert]] = {}

    def register(
        self,
        expert_cls: type[ExpertT],
        *,
        name: str | None = None,
        override: bool = False,
    ) -> type[ExpertT]:
        """Register a ``BaseExpert`` subclass under its canonical name."""
        if not isinstance(expert_cls, type) or not issubclass(expert_cls, BaseExpert):
            raise TypeError(f"Expected a BaseExpert subclass, got {expert_cls!r}")
        key = name if name is not None else expert_cls.name
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Registered expert name must be a non-empty string")
        if key in self._experts and not override:
            raise ValueError(
                f"Expert {key!r} is already registered; pass override=True to replace it."
            )
        self._experts[key] = expert_cls
        return expert_cls

    def get(self, name: str) -> type[BaseExpert]:
        """Return the registered ``BaseExpert`` class for ``name`` or raise ``KeyError``."""
        if name not in self._experts:
            raise KeyError(f"Unknown expert {name!r}; available: {self.list()}")
        return self._experts[name]

    def list(self) -> list[str]:
        """Return a sorted list of all registered expert names."""
        return sorted(self._experts)

    def create(self, name: str, **kwargs: Any) -> BaseExpert:
        """Instantiate a registered expert by name."""
        expert_cls = self.get(name)
        return expert_cls(**kwargs)


_DEFAULT_REGISTRY = ExpertRegistry()


@overload
def register_expert(
    expert_cls: type[ExpertT],
    *,
    name: str | None = None,
    override: bool = False,
) -> type[ExpertT]: ...


@overload
def register_expert(
    expert_cls: None = None,
    *,
    name: str | None = None,
    override: bool = False,
) -> Callable[[type[ExpertT]], type[ExpertT]]: ...


def register_expert(
    expert_cls: type[ExpertT] | None = None,
    *,
    name: str | None = None,
    override: bool = False,
) -> type[ExpertT] | Callable[[type[ExpertT]], type[ExpertT]]:
    """Class decorator registering a ``BaseExpert`` subclass in the default registry."""

    def _decorator(cls: type[ExpertT]) -> type[ExpertT]:
        return _DEFAULT_REGISTRY.register(cls, name=name, override=override)

    if expert_cls is not None:
        return _decorator(expert_cls)
    return _decorator


def get_expert(name: str) -> type[BaseExpert]:
    """Retrieve a registered expert class by name from the default registry."""
    return _DEFAULT_REGISTRY.get(name)


def list_experts() -> list[str]:
    """Return all registered expert names from the default registry."""
    return _DEFAULT_REGISTRY.list()


def create_expert(name: str, **kwargs: Any) -> BaseExpert:
    """Instantiate a registered expert by name from the default registry."""
    return _DEFAULT_REGISTRY.create(name, **kwargs)


__all__ = [
    "ExpertRegistry",
    "create_expert",
    "get_expert",
    "list_experts",
    "register_expert",
]
