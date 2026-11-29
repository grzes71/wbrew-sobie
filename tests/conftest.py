"""Shared pytest fixtures.

The real engine's ``wait_frame`` polls ``RTCLOK+2`` ($14), which only the OS VBI
increments. py65 has no VBI, so tick it on every emulated instruction: the wait
returns after one loop iteration and costs ~constant cycles (the real-hardware
VBLANK wait of up to one frame is a wall-clock property verified E2E instead).
"""

from __future__ import annotations

from typing import Any, Iterator

import pytest
from py65.devices.mpu6502 import MPU

RTCLOK_HI: int = 0x14


@pytest.fixture(autouse=True)
def _tick_rtclok(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    orig_step = MPU.step

    def step(self: MPU, *args: Any, **kwargs: Any) -> Any:
        self.memory[RTCLOK_HI] = (self.memory[RTCLOK_HI] + 1) & 0xFF
        return orig_step(self, *args, **kwargs)

    monkeypatch.setattr(MPU, "step", step)
    yield
