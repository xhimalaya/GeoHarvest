"""Abstract stateless base class for GeoHarvest AI parameter processors ('neurons')."""

from __future__ import annotations

import inspect
from abc import ABC, abstractmethod
from typing import ClassVar

from geoharvest_ai.contracts.schemas import NeuronInput, NeuronOutput


class BaseNeuron(ABC):
    """Stateless parameter processor consuming typed ``NeuronInput`` and emitting ``NeuronOutput``.

    Subclasses must define ``name``, ``version``, and ``required_vars`` and MUST NOT mutate
    instance attributes during ``run()``.
    """

    name: ClassVar[str]
    version: ClassVar[str]
    required_vars: ClassVar[tuple[str, ...]]

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        if inspect.isabstract(cls):
            return
        if not getattr(cls, "name", None) or not isinstance(cls.name, str):
            raise TypeError(f"{cls.__name__} must define a non-empty string 'name'")
        if not getattr(cls, "version", None) or not isinstance(cls.version, str):
            raise TypeError(f"{cls.__name__} must define a non-empty string 'version'")
        required = getattr(cls, "required_vars", None)
        if not isinstance(required, tuple) or not all(isinstance(v, str) and v for v in required):
            raise TypeError(f"{cls.__name__} must define 'required_vars' as a tuple of strings")

    @abstractmethod
    def run(self, inp: NeuronInput) -> NeuronOutput:
        """Execute deterministic, stateless processing for a single typed neuron request."""


__all__ = ["BaseNeuron"]
