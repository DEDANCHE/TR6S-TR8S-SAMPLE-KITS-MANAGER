"""In-process virtual MIDI transport for deterministic protocol and GUI testing."""

from __future__ import annotations

import queue
from typing import List, Optional, Sequence

from .usb_midi import DT1, ROLAND_MFG_ID, RQ1, dec7, roland_checksum, unpack7, pack7


class VirtualRolandTransport:
    def __init__(self, machine: str = "TR-8S") -> None:
        self.machine = machine
        self._messages: queue.Queue[List[int]] = queue.Queue()
        self.kit_slots = [b"\x00" * 1312 for _ in range(128)]
        self.pattern_slots = [b"\x00" * 64 for _ in range(128)]
        self.tone_slots = [b"\x00" * 36 for _ in range(400)]
        self.pcm_slots = [b"\x00" * 64 for _ in range(400)]
        self.sample_memory = bytearray(51 * 1024 * 1024)
        self._pending_transfer: Optional[dict[str, object]] = None
        self.closed = False

    def get_in_ports(self) -> List[str]:
        return [f"Virtual {self.machine} CTRL"]

    def get_out_ports(self) -> List[str]:
        return [f"Virtual {self.machine} CTRL"]

    def open_ports(self, in_idx: Optional[int], out_idx: int) -> None:
        if in_idx is not None and in_idx != 0:
            raise ValueError("Invalid virtual MIDI input port")
        if out_idx != 0:
            raise ValueError("Invalid virtual MIDI output port")

    def send_message(self, sysex_bytes: Sequence[int]) -> None:
        if self.closed:
            raise RuntimeError("Virtual MIDI transport is closed")
        msg = list(sysex_bytes)
        if len(msg) < 12 or msg[0] != 0xF0:
            self._messages.put(msg)
            return
        try:
            cmd = msg[7]
            address = msg[8:12]
            body = msg[12:-2]
            if cmd == RQ1:
                size = dec7(body[:4]) if len(body) >= 4 else 4
                response_data = (b"\x31\x2E\x30\x30\x2E\x30\x30\x2E\x30"[:size].ljust(size, b"\x00"))
                response_body = list(address) + [b & 0x7F for b in response_data]
                checksum = roland_checksum(response_body)
                model_id = msg[3:7]
                reply = [0xF0, ROLAND_MFG_ID, msg[2], *model_id, DT1, *response_body, checksum, 0xF7]
                self._messages.put(reply)
            elif cmd == DT1:
                kind = self._kind_for_address(address)
                if kind == "chunk":
                    raw = unpack7(body)
                    pending = self._pending_transfer
                    if pending is not None:
                        received = pending.setdefault("data", bytearray())
                        received.extend(raw)
                        total = int(pending.get("size", 0))
                        percent = 100 if total <= 0 or len(received) >= total else min(99, int(len(received) * 100 / total))
                        self._queue_reply(address=[0x50, 0x01, 0x10, 0x00], data=[percent])
                        if total > 0 and len(received) >= total:
                            self._commit_pending_transfer()
                            self._queue_reply(address=[0x50, 0x01, 0x10, 0x00], data=[100])
                elif kind == "send":
                    send_kind = self._send_kind_for_address(address)
                    if send_kind:
                        params = body
                        size = dec7(params[4:8]) if send_kind == "sample" and len(params) >= 8 else (
                            1312 if send_kind == "kit" else (36 if send_kind == "tone" else 64)
                        )
                        if send_kind == "sample":
                            addr = dec7(params[:4]) if len(params) >= 4 else 0
                        else:
                            addr = dec7(params[:4]) if len(params) >= 4 else 0
                        self._pending_transfer = {
                            "kind": send_kind,
                            "index": addr,
                            "size": size,
                            "data": bytearray(),
                        }
                        self._queue_reply(address=address, data=[0])
                elif kind == "get":
                    get_kind = self._get_kind_for_address(address)
                    if get_kind:
                        index = dec7(body[:4]) if len(body) >= 4 else 0
                        size = dec7(body[4:8]) if len(body) >= 8 else (
                            1312 if get_kind == "kit" else (36 if get_kind == "tone" else 64)
                        )
                        data = self._read_virtual_data(get_kind, index, size)
                        self._queue_reply(address=address, data=[0])
                        for k, pos in enumerate(range(0, len(data), 1024)):
                            chunk = data[pos : pos + 1024]
                            chunk_addr = [0x50, 0x00, 0x01, min(k, 10)]
                            packed = pack7(chunk)
                            self._queue_reply(address=chunk_addr, data=packed)
        except Exception as exc:
            raise RuntimeError("Malformed virtual MIDI DT1 message") from exc
        self._messages.put(msg)

    def _queue_reply(self, address: List[int], data: List[int]) -> None:
        response_body = list(address) + [value & 0x7F for value in data]
        checksum = roland_checksum(response_body)
        model_id = [0x00, 0x00, 0x00, 0x45] if self.machine == "TR-8S" else [0x00, 0x00, 0x00, 0x6D]
        reply = [0xF0, ROLAND_MFG_ID, 0x10, *model_id, DT1, *response_body, checksum, 0xF7]
        self._messages.put(reply)

    def _kind_for_address(self, address: List[int]) -> Optional[str]:
        if len(address) < 4:
            return None
        if address[:2] == [0x50, 0x01]:
            return "progress"
        address_value = dec7(address)
        send_addresses = {
            dec7([0x50, 0x00, 0x00, code])
            for code in (0x50, 0x60, 0x70, 0x72)
        }
        get_addresses = {
            dec7([0x50, 0x00, 0x00, code])
            for code in (0x51, 0x61, 0x71, 0x73)
        }
        if address_value in send_addresses:
            return "send"
        if address_value in get_addresses:
            return "get"
        if len(address) >= 3 and address[:2] == [0x50, 0x00] and address[2] == 0x01:
            return "chunk"
        if address_value >= 0x500000 and address_value < 0x500100:
            return "chunk"
        return None

    def _send_kind_for_address(self, address: List[int]) -> Optional[str]:
        if len(address) < 3:
            return None
        address_value = dec7(address)
        mapping = {
            dec7([0x50, 0x00, 0x00, 0x50]): "kit",
            dec7([0x50, 0x00, 0x00, 0x60]): "tone",
            dec7([0x50, 0x00, 0x00, 0x70]): "pcmTone",
            dec7([0x50, 0x00, 0x00, 0x72]): "sample",
        }
        return mapping.get(address_value)

    def _get_kind_for_address(self, address: List[int]) -> Optional[str]:
        if len(address) < 3:
            return None
        address_value = dec7(address)
        mapping = {
            dec7([0x50, 0x00, 0x00, 0x51]): "kit",
            dec7([0x50, 0x00, 0x00, 0x61]): "tone",
            dec7([0x50, 0x00, 0x00, 0x71]): "pcmTone",
            dec7([0x50, 0x00, 0x00, 0x73]): "sample",
        }
        return mapping.get(address_value)

    def _commit_pending_transfer(self) -> None:
        pending = self._pending_transfer
        if pending is None:
            return
        kind = str(pending["kind"])
        data = bytes(pending["data"])
        index = int(pending["index"])
        if kind == "kit" and 0 <= index < 128:
            self.kit_slots[index] = data[:1312].ljust(1312, b"\x00")
        elif kind == "tone" and 624 <= index <= 1023:
            slot = index - 624
            if 0 <= slot < 400:
                self.tone_slots[slot] = data[:36].ljust(36, b"\x00")
        elif kind == "pcmTone" and 624 <= index <= 1023:
            slot = index - 624
            if 0 <= slot < 400:
                self.pcm_slots[slot] = data[:64].ljust(64, b"\x00")
        elif kind == "sample":
            address = int(pending["index"])
            if address >= 0:
                end = min(len(self.sample_memory), address + len(data))
                self.sample_memory[address:end] = data[: end - address]
        self._pending_transfer = None

    def _read_virtual_data(self, kind: str, index: int, size: int) -> bytes:
        if kind == "kit" and 0 <= index < 128:
            return self.kit_slots[index][:size]
        if kind == "tone" and 624 <= index <= 1023:
            slot = index - 624
            if 0 <= slot < 400:
                return self.tone_slots[slot][:size]
        if kind == "pcmTone" and 624 <= index <= 1023:
            slot = index - 624
            if 0 <= slot < 400:
                return self.pcm_slots[slot][:size]
        if kind == "sample" and index >= 0:
            end = min(len(self.sample_memory), index + size)
            return bytes(self.sample_memory[index:end])
        return bytes(size)

    def send_short_message(self, status: int, data1: int, data2: int = 0) -> None:
        self._messages.put([status, data1, data2])

    def send_realtime(self, status: int) -> None:
        self._messages.put([status])

    def get_message(self) -> Optional[List[int]]:
        try:
            return self._messages.get_nowait()
        except queue.Empty:
            return None

    def close(self) -> None:
        self.closed = True
