"""Hardware-safe PyTorch device selection, AMP context, and RTX A1000 VRAM memory guard."""

from __future__ import annotations

import contextlib
import gc
import logging
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from typing import Any

import torch

logger = logging.getLogger("geoharvest_ai.experts.device")


@dataclass
class VRAMGuardReport:
    """Telemetry captured during a ``torch_memory_guard`` execution scope."""

    device: str
    peak_vram_mb: float = 0.0
    max_vram_gb: float = 4.0
    exceeded_budget: bool = False


def select_torch_device(prefer_gpu: bool = True) -> torch.device:
    """Select CUDA only when ``prefer_gpu=True`` and CUDA is available, else fall back to CPU."""
    if prefer_gpu and torch.cuda.is_available():
        return torch.device("cuda")
    return torch.device("cpu")


def get_amp_context(device: torch.device) -> AbstractContextManager[Any]:
    """Return FP16/BF16 mixed-precision autocast on CUDA and a no-op context on CPU."""
    if device.type == "cuda" and torch.cuda.is_available():
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        return torch.amp.autocast(device_type="cuda", dtype=dtype)
    return contextlib.nullcontext()


@contextmanager
def torch_memory_guard(
    device: torch.device,
    max_vram_gb: float = 4.0,
    *,
    raise_on_exceed: bool = False,
) -> Iterator[VRAMGuardReport]:
    """Track peak CUDA VRAM, enforce the 4 GB PyTorch budget, and reclaim GPU cache on exit."""
    if max_vram_gb <= 0.0:
        raise ValueError(f"max_vram_gb must be > 0, got {max_vram_gb}")

    report = VRAMGuardReport(device=str(device), max_vram_gb=float(max_vram_gb))
    is_cuda = device.type == "cuda" and torch.cuda.is_available()

    if is_cuda:
        torch.cuda.reset_peak_memory_stats(device)

    try:
        yield report
    finally:
        if is_cuda:
            peak_bytes = int(torch.cuda.max_memory_allocated(device))
            report.peak_vram_mb = round(peak_bytes / (1024.0 * 1024.0), 3)
            report.exceeded_budget = (report.peak_vram_mb / 1024.0) > max_vram_gb
            gc.collect()
            torch.cuda.empty_cache()
            if report.exceeded_budget:
                msg = (
                    f"PyTorch peak VRAM ({report.peak_vram_mb:.1f} MB) exceeded configured "
                    f"budget ({max_vram_gb:.2f} GB) on {device}"
                )
                logger.warning(msg)
                if raise_on_exceed:
                    raise MemoryError(msg)
        else:
            report.peak_vram_mb = 0.0
            report.exceeded_budget = False
            gc.collect()


__all__ = [
    "VRAMGuardReport",
    "get_amp_context",
    "select_torch_device",
    "torch_memory_guard",
]
