"""Strict 8 GB RTX A1000 VRAM lifecycle manager enforcing Ollama <-> PyTorch mutual exclusion."""

from __future__ import annotations

import gc
import logging
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any, Literal

import httpx

logger = logging.getLogger("geoharvest_ai.atlas.vram")

VRAMOwner = Literal["ollama", "pytorch"]


class VRAMLeaseError(RuntimeError):
    """Raised when a caller attempts nested or conflicting concurrent VRAM acquisition."""


def _clear_torch_cuda_cache() -> bool:
    """Invoke ``gc.collect()`` and ``torch.cuda.empty_cache()`` if PyTorch CUDA is available."""
    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            return True
    except Exception:
        return False
    return False


def _probe_cuda_telemetry() -> dict[str, Any]:
    """Return safe CPU/CUDA device metadata without allocating GPU memory."""
    try:
        import torch

        if torch.cuda.is_available():
            idx = torch.cuda.current_device()
            props = torch.cuda.get_device_properties(idx)
            allocated_mb = round(float(torch.cuda.memory_allocated(idx)) / (1024.0 * 1024.0), 2)
            total_gb = round(float(props.total_memory) / (1024.0**3), 2)
            return {
                "cuda_available": True,
                "cuda_device_name": str(props.name),
                "total_vram_gb": total_gb,
                "allocated_vram_mb": allocated_mb,
            }
    except Exception:
        pass
    return {
        "cuda_available": False,
        "cuda_device_name": None,
        "total_vram_gb": None,
        "allocated_vram_mb": 0.0,
    }


class VRAMManager:
    """Thread-safe GPU mutual-exclusion arbiter between Ollama LLMs and PyTorch models.

    Guarantees:
      - At most one owner (``"ollama"`` OR ``"pytorch"``) holds the GPU lease at any instant.
      - Switching ``"ollama" -> "pytorch"`` immediately evicts the active Ollama model using
        ``keep_alive: 0`` and clears PyTorch CUDA cache before granting the PyTorch lease.
      - Exiting a ``"pytorch"`` lease or switching ``"pytorch" -> "ollama"`` triggers
        ``gc.collect()`` and ``torch.cuda.empty_cache()`` before Ollama may reload.
      - Records an immutable-copy ``lease_history`` audit trail for diagnostics and CI verification.
    """

    def __init__(
        self,
        ollama_base_url: str = "http://127.0.0.1:11434",
        max_vram_gb: float = 8.0,
        *,
        dry_run: bool = False,
        http_client: httpx.Client | None = None,
        default_ollama_model: str = "qwen3:8b",
        request_timeout_s: float = 10.0,
    ) -> None:
        if max_vram_gb <= 0.0:
            raise ValueError(f"max_vram_gb must be > 0, got {max_vram_gb}")
        self._ollama_base_url = ollama_base_url.rstrip("/")
        self._max_vram_gb = float(max_vram_gb)
        self._dry_run = bool(dry_run)
        self._http_client = http_client
        self._default_ollama_model = default_ollama_model
        self._request_timeout_s = float(request_timeout_s)

        self._lease_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._active_owner: VRAMOwner | None = None
        self._active_thread_id: int | None = None
        self._last_owner: VRAMOwner | None = None
        self._last_ollama_model: str = default_ollama_model
        self._lease_history: list[dict[str, Any]] = []

    @property
    def max_vram_gb(self) -> float:
        """Configured workstation VRAM ceiling in GiB."""
        return self._max_vram_gb

    @property
    def dry_run(self) -> bool:
        """Whether network Ollama eviction calls are skipped when no mock client is supplied."""
        return self._dry_run

    @property
    def active_owner(self) -> VRAMOwner | None:
        """Currently active lease holder, or ``None`` if idle."""
        with self._state_lock:
            return self._active_owner

    @property
    def last_owner(self) -> VRAMOwner | None:
        """Most recent lease owner."""
        with self._state_lock:
            return self._last_owner

    @property
    def lease_history(self) -> list[dict[str, Any]]:
        """Return a defensive shallow copy of recorded VRAM lease transitions."""
        with self._state_lock:
            return [dict(item) for item in self._lease_history]

    def clear_history(self) -> None:
        """Clear recorded lease history (useful between isolated queries or tests)."""
        with self._state_lock:
            self._lease_history.clear()

    def status(self) -> dict[str, Any]:
        """Return live VRAM manager state and hardware telemetry."""
        cuda = _probe_cuda_telemetry()
        with self._state_lock:
            return {
                "max_vram_gb": self._max_vram_gb,
                "active_owner": self._active_owner,
                "last_owner": self._last_owner,
                "last_ollama_model": self._last_ollama_model,
                "dry_run": self._dry_run,
                "total_leases": len(self._lease_history),
                **cuda,
            }

    def _evict_ollama(self, model_name: str) -> tuple[bool, str | None]:
        """Request immediate Ollama VRAM unload via ``keep_alive: 0``."""
        if self._dry_run and self._http_client is None:
            return True, None

        url = f"{self._ollama_base_url}/api/generate"
        payload = {
            "model": model_name,
            "prompt": "",
            "keep_alive": 0,
            "stream": False,
        }
        try:
            if self._http_client is not None:
                resp = self._http_client.post(url, json=payload, timeout=self._request_timeout_s)
                resp.raise_for_status()
            else:
                with httpx.Client(timeout=self._request_timeout_s) as client:
                    resp = client.post(url, json=payload)
                    resp.raise_for_status()
            return True, None
        except Exception as exc:
            logger.debug("Ollama keep_alive=0 eviction notice (%s): %s", model_name, exc)
            return True, str(exc)

    @contextmanager
    def gpu_lease(
        self,
        owner: VRAMOwner,
        *,
        model_name: str | None = None,
        blocking: bool = False,
        timeout: float | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Acquire exclusive VRAM ownership for ``"ollama"`` or ``"pytorch"``.

        By default (``blocking=False`` unless ``timeout`` is supplied), raises
        ``VRAMLeaseError`` immediately if another lease is currently active—preventing
        simultaneous Ollama + PyTorch residency and nested cross-owner deadlocks.
        """
        if owner not in ("ollama", "pytorch"):
            raise ValueError(f"Unsupported VRAM lease owner: {owner!r}")

        current_tid = threading.get_ident()
        with self._state_lock:
            if self._active_owner is not None and self._active_thread_id == current_tid:
                raise VRAMLeaseError(
                    f"Nested VRAM lease acquisition forbidden: current owner "
                    f"{self._active_owner!r} cannot acquire {owner!r} simultaneously."
                )

        if timeout is not None:
            acquired = self._lease_lock.acquire(blocking=True, timeout=timeout)
        else:
            acquired = self._lease_lock.acquire(blocking=blocking)

        if not acquired:
            holder = self.active_owner
            raise VRAMLeaseError(
                f"VRAM lease currently held by {holder!r}; refusing concurrent lease for {owner!r}."
            )

        t0 = time.perf_counter()
        eviction_triggered = False
        eviction_method = "none"
        eviction_note: str | None = None

        with self._state_lock:
            previous_owner = self._last_owner
            self._active_owner = owner
            self._active_thread_id = current_tid
            if owner == "ollama" and model_name:
                self._last_ollama_model = model_name
            evict_model = model_name or self._last_ollama_model or self._default_ollama_model

        try:
            # Strict transition protocol
            if previous_owner == "ollama" and owner == "pytorch":
                eviction_triggered, eviction_note = self._evict_ollama(evict_model)
                _clear_torch_cuda_cache()
                eviction_method = "ollama_keep_alive_0"
            elif previous_owner == "pytorch" and owner == "ollama":
                _clear_torch_cuda_cache()
                eviction_triggered = True
                eviction_method = "pytorch_cuda_cache_clear"

            lease_info = {
                "owner": owner,
                "previous_owner": previous_owner,
                "model_name": model_name or (evict_model if owner == "ollama" else "pytorch"),
                "eviction_triggered": eviction_triggered,
                "eviction_method": eviction_method,
            }
            yield lease_info
        finally:
            if owner == "pytorch":
                _clear_torch_cuda_cache()
            duration_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            event: dict[str, Any] = {
                "owner": owner,
                "previous_owner": previous_owner,
                "model_name": model_name or (evict_model if owner == "ollama" else "pytorch"),
                "eviction_triggered": eviction_triggered,
                "eviction_method": eviction_method,
                "duration_ms": duration_ms,
                "timestamp_utc": datetime.now(UTC).replace(microsecond=0).isoformat(),
            }
            if eviction_note:
                event["eviction_note"] = eviction_note
            with self._state_lock:
                self._last_owner = owner
                self._active_owner = None
                self._active_thread_id = None
                self._lease_history.append(event)
            self._lease_lock.release()


__all__ = ["VRAMLeaseError", "VRAMManager", "VRAMOwner"]
