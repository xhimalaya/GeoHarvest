"""Parameterized single-neuron stateless FastAPI pod entrypoint (zero neuron rewrite)."""

from __future__ import annotations

import os
from typing import Any

from fastapi import FastAPI, HTTPException

import geoharvest_ai.neurons  # noqa: F401  # register all Phase 1-2 stateless neurons
from geoharvest_ai.contracts.schemas import NeuronInput, NeuronOutput
from geoharvest_ai.neurons.registry import create_neuron, list_neurons


def create_single_neuron_app(neuron_name: str) -> FastAPI:
    """Wrap any registered stateless ``BaseNeuron`` into an isolated FastAPI microservice pod."""
    available = list_neurons()
    if neuron_name not in available:
        raise KeyError(f"Unknown neuron {neuron_name!r}; registered neurons: {available}")

    prototype = create_neuron(neuron_name)
    app = FastAPI(
        title=f"GeoHarvest AI Neuron Pod — {prototype.name}",
        version=prototype.version,
        description=f"Stateless microservice wrapping Phase 1/2 neuron '{prototype.name}'.",
    )

    @app.get("/health")
    def neuron_health() -> dict[str, Any]:
        return {
            "status": "ok",
            "neuron_name": prototype.name,
            "version": prototype.version,
            "required_vars": list(prototype.required_vars),
            "stateless": True,
        }

    @app.post("/run", response_model=NeuronOutput)
    def run_neuron(payload: NeuronInput) -> NeuronOutput:
        try:
            # Fresh stateless instance per request guarantees zero cross-request state
            neuron = create_neuron(neuron_name)
            return neuron.run(payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    return app


def create_app_from_env() -> FastAPI:
    """Uvicorn ``--factory`` entrypoint reading ``NEURON_NAME`` (default: ``sensor_qc``)."""
    name = os.getenv("NEURON_NAME", "sensor_qc").strip() or "sensor_qc"
    return create_single_neuron_app(name)


__all__ = ["create_app_from_env", "create_single_neuron_app"]
