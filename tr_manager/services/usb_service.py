"""USB hardware orchestration."""

from __future__ import annotations

from typing import Callable, Dict, Optional

from ..format_t8k_t6k import KitData
from ..usb_midi import RolandTRHardware


class UsbService:
    def preflight(
        self,
        kit: KitData,
        slot: int,
    ) -> Dict[str, object]:
        hw = RolandTRHardware(machine=kit.machine)
        try:
            return hw.preflight_upload(kit, slot)
        finally:
            hw.close()

    def upload(
        self,
        kit: KitData,
        slot: int,
        status_cb: Optional[Callable[[str], None]] = None,
        progress_cb: Optional[Callable[[int], None]] = None,
        cancel_cb: Optional[Callable[[], bool]] = None,
    ) -> Dict[str, object]:
        hw = RolandTRHardware(machine=kit.machine)
        try:
            return hw.upload_kit(
                kit,
                slot,
                status_cb=status_cb,
                progress_cb=progress_cb,
                cancel_cb=cancel_cb,
            )
        finally:
            hw.close()
