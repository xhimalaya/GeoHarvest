"""Registry and discovery helpers for stateless GeoHarvest AI neurons."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar, overload

from geoharvest_ai.neurons.base import BaseNeuron

NeuronT = TypeVar("NeuronT", bound=BaseNeuron)


class NeuronRegistry:
    """In-memory class registry mapping canonical neuron names to ``BaseNeuron`` subclasses."""

    def __init__(self) -> None:
        self._neurons: dict[str, type[BaseNeuron]] = {}

    def register(
        self,
        neuron_cls: type[NeuronT],
        *,
        name: str | None = None,
        override: bool = False,
    ) -> type[NeuronT]:
        """Register a ``BaseNeuron`` subclass under its canonical name."""
        if not isinstance(neuron_cls, type) or not issubclass(neuron_cls, BaseNeuron):
            raise TypeError(f"Expected a BaseNeuron subclass, got {neuron_cls!r}")
        key = name if name is not None else neuron_cls.name
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Registered neuron name must be a non-empty string")
        if key in self._neurons and not override:
            raise ValueError(
                f"Neuron {key!r} is already registered; pass override=True to replace it."
            )
        self._neurons[key] = neuron_cls
        return neuron_cls

    def get(self, name: str) -> type[BaseNeuron]:
        """Return the registered ``BaseNeuron`` class for ``name`` or raise ``KeyError``."""
        if name not in self._neurons:
            raise KeyError(f"Unknown neuron {name!r}; available: {self.list()}")
        return self._neurons[name]

    def list(self) -> list[str]:
        """Return a sorted list of all registered neuron names."""
        return sorted(self._neurons)

    def create(self, name: str, **kwargs: Any) -> BaseNeuron:
        """Instantiate a registered neuron statelessly by name."""
        neuron_cls = self.get(name)
        return neuron_cls(**kwargs)


_DEFAULT_REGISTRY = NeuronRegistry()


@overload
def register_neuron(
    neuron_cls: type[NeuronT],
    *,
    name: str | None = None,
    override: bool = False,
) -> type[NeuronT]: ...


@overload
def register_neuron(
    neuron_cls: None = None,
    *,
    name: str | None = None,
    override: bool = False,
) -> Callable[[type[NeuronT]], type[NeuronT]]: ...


def register_neuron(
    neuron_cls: type[NeuronT] | None = None,
    *,
    name: str | None = None,
    override: bool = False,
) -> type[NeuronT] | Callable[[type[NeuronT]], type[NeuronT]]:
    """Class decorator registering a ``BaseNeuron`` subclass in the default registry."""

    def _decorator(cls: type[NeuronT]) -> type[NeuronT]:
        return _DEFAULT_REGISTRY.register(cls, name=name, override=override)

    if neuron_cls is not None:
        return _decorator(neuron_cls)
    return _decorator


def get_neuron(name: str) -> type[BaseNeuron]:
    """Retrieve a registered neuron class by name from the default registry."""
    return _DEFAULT_REGISTRY.get(name)


def list_neurons() -> list[str]:
    """Return all registered neuron names from the default registry."""
    return _DEFAULT_REGISTRY.list()


def create_neuron(name: str, **kwargs: Any) -> BaseNeuron:
    """Instantiate a registered neuron by name from the default registry."""
    return _DEFAULT_REGISTRY.create(name, **kwargs)


__all__ = [
    "NeuronRegistry",
    "create_neuron",
    "get_neuron",
    "list_neurons",
    "register_neuron",
]
