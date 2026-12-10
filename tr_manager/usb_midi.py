"""USB MIDI (Roland SysEx) hardware transfer & memory management for Roland TR-8S and TR-6S.

Supports both machines:
- Roland TR-8S: SysEx Model ID [0x00, 0x00, 0x00, 0x45] (11 pads)
- Roland TR-6S: SysEx Model ID [0x00, 0x00, 0x00, 0x6D] (6 pads)

Cross-platform MIDI backends:
1. `python-rtmidi` (macOS CoreMIDI, Linux ALSA/JACK, Windows WinMM) when installed.
2. Native zero-dependency `winmm.dll` (ctypes) backend on Windows (works out-of-the-box on Python 3.15+).
"""

from __future__ import annotations

import contextlib
import ctypes
import operator
import platform
import queue
import time
from typing import Callable, Dict, Iterator, List, Optional, Sequence, Tuple

import numpy as np

from .format_t8k_t6k import (
    INST_OFS,
    INST_STRIDE,
    KIT_BODY_SIZE,
    COLOR_OFS,
    KitData,
    PadSlot,
    TR6S_PADS,
    TR8S_PADS,
    USER_TONE_BASE,
    build_kit_body,
    convert_kit_machine,
    encode_sample_record,
)

try:
    import rtmidi
except ImportError:
    rtmidi = None

# Roland SysEx Constants
ROLAND_MFG_ID = 0x41
DEFAULT_DEVICE_ID = 0x10  # Hardware menu: UTILITY > MIDI > Device ID = 17 (0x10 in 0-indexed SysEx)
RQ1 = 0x11                # Data Request 1
DT1 = 0x12                # Data Set 1

MODEL_IDS: Dict[str, List[int]] = {
    "TR-8S": [0x00, 0x00, 0x00, 0x45],
    "TR-6S": [0x00, 0x00, 0x00, 0x6D],
}

PORT_HINTS: Dict[str, Tuple[str, ...]] = {
    "TR-8S": ("TR-8S CTRL", "TR-8S"),
    "TR-6S": ("TR-6S CTRL", "TR-6S"),
}

UTILITY_BASE = [0x50, 0x00, 0x00, 0x00]
COMMANDS = {
    "playing": 0x10,
    "lock": 0x11,
    "display": 0x12,
    "version": 0x13,
    "optimize": 0x20,
    "freeArea": 0x21,
    "freeToneCount": 0x22,
    "freeTone": 0x23,
    "deleteTone": 0x24,
}
WRITE_CMD = {"kit": 0x02, "tone": 0x03}
SEND_CMD = {"kit": 0x50, "tone": 0x60, "pcmTone": 0x70, "sample": 0x72}
GET_CMD = {"kit": 0x51, "tone": 0x61, "pcmTone": 0x71, "sample": 0x73}
RECORD_SIZES = {"kit": 1312, "tone": 36, "pcmTone": 64}
PROGRESS_OFFSET = [0x01, 0x10]

SEND_GAP = 0.064
CHUNK_GAP = 0.050
MAX_SAMPLE_ADDR = 0x03FFFFFF
MIN_USER_TONE = 624
MAX_USER_TONE = 1023
ADDR_BLOCK_STEP = [0x01, 0x00, 0x00]

KIT_NAME_SPEC = ([0x10, 0x00, 0x00, 0x00], 16)
KIT_TONE_SPEC = ([0x10, 0x00, 0x10, 0x00], 16)
TONE_NAME_SPEC = ([0x30, 0x00, 0x00, 0x00], 16)
TONE_CAT_SPEC = ([0x30, 0x00, 0x00, 0x10], 1)
TONE_TYPE_SPEC = ([0x30, 0x00, 0x00, 0x11], 1)
TONE_ADDR_SPEC = ([0x40, 0x00, 0x00, 0x00], 8)
TONE_SIZE_SPEC = ([0x40, 0x00, 0x00, 0x10], 8)
TONE_CHAN_SPEC = ([0x40, 0x00, 0x00, 0x38], 1)

# MIDI CC Mappings for TR-6S and TR-8S
TR6S_VOICE_CCS = [
    {"track": "BD", "name": "Bass Drum", "tune": 20, "decay": 23, "level": 24, "ctrl": 96, "note": 36, "note_name": "C2"},
    {"track": "SD", "name": "Snare Drum", "tune": 25, "decay": 28, "level": 29, "ctrl": 97, "note": 38, "note_name": "D2"},
    {"track": "LT", "name": "Low Tom", "tune": 46, "decay": 47, "level": 48, "ctrl": 102, "note": 43, "note_name": "G2"},
    {"track": "HC", "name": "Hand Clap", "tune": 58, "decay": 59, "level": 60, "ctrl": 106, "note": 39, "note_name": "D#2"},
    {"track": "CH", "name": "Closed Hat", "tune": 61, "decay": 62, "level": 63, "ctrl": 107, "note": 42, "note_name": "F#2"},
    {"track": "OH", "name": "Open Hat", "tune": 80, "decay": 81, "level": 82, "ctrl": 108, "note": 46, "note_name": "A#2"},
]

TR8S_VOICE_CCS = [
    {"track": "BD", "name": "Bass Drum", "tune": 20, "decay": 23, "level": 24, "ctrl": 96, "note": 36, "note_name": "C2"},
    {"track": "SD", "name": "Snare Drum", "tune": 25, "decay": 28, "level": 29, "ctrl": 97, "note": 38, "note_name": "D2"},
    {"track": "LT", "name": "Low Tom", "tune": 46, "decay": 47, "level": 48, "ctrl": 102, "note": 43, "note_name": "G2"},
    {"track": "MT", "name": "Mid Tom", "tune": 49, "decay": 50, "level": 51, "ctrl": 103, "note": 47, "note_name": "B2"},
    {"track": "HT", "name": "Hi Tom", "tune": 52, "decay": 53, "level": 54, "ctrl": 104, "note": 50, "note_name": "D3"},
    {"track": "RS", "name": "Rim Shot", "tune": 55, "decay": 56, "level": 57, "ctrl": 105, "note": 37, "note_name": "C#2"},
    {"track": "HC", "name": "Hand Clap", "tune": 58, "decay": 59, "level": 60, "ctrl": 106, "note": 39, "note_name": "D#2"},
    {"track": "CH", "name": "Closed Hat", "tune": 61, "decay": 62, "level": 63, "ctrl": 107, "note": 42, "note_name": "F#2"},
    {"track": "OH", "name": "Open Hat", "tune": 80, "decay": 81, "level": 82, "ctrl": 108, "note": 46, "note_name": "A#2"},
    {"track": "CC", "name": "Crash Cymbal", "tune": 83, "decay": 84, "level": 85, "ctrl": 109, "note": 49, "note_name": "C#3"},
    {"track": "RC", "name": "Ride Cymbal", "tune": 86, "decay": 87, "level": 88, "ctrl": 110, "note": 51, "note_name": "D#3"},
]

MASTER_FX_CCS = [
    {"name": "Shuffle / Swing", "cc": 9, "desc": "Centered swing timing (0-127)", "default": 64},
    {"name": "Master FX Param", "cc": 15, "desc": "Controls active Master FX parameter (0-127)", "default": 64},
    {"name": "Delay Level", "cc": 16, "desc": "Global Delay return level (0-127)", "default": 0},
    {"name": "Delay Time", "cc": 17, "desc": "Global Delay tap time (0-127)", "default": 64},
    {"name": "Delay Feedback", "cc": 18, "desc": "Global Delay feedback (0-127)", "default": 40},
    {"name": "Master FX Ctrl", "cc": 19, "desc": "Master FX Macro knob (0-127)", "default": 64},
    {"name": "Reverb Level", "cc": 91, "desc": "Global Reverb send/return level (0-127)", "default": 0},
]


class TRHardwareError(Exception):
    """Raised when USB MIDI communication with a TR-8S or TR-6S fails."""


def roland_checksum(address_and_data: Sequence[int]) -> int:
    """Compute standard 7-bit Roland SysEx checksum."""
    return (128 - (sum(address_and_data) % 128)) % 128


def pack7(data: bytes) -> List[int]:
    """Pack 8-bit binary data into 7-bit MIDI bytes (each 7 bytes become 8 MIDI bytes)."""
    out: List[int] = []
    for i in range(0, len(data), 7):
        grp = data[i : i + 7]
        msb_byte = sum(((b >> 7) & 1) << j for j, b in enumerate(grp))
        out.append(msb_byte)
        out.extend(b & 0x7F for b in grp)
    return out


def unpack7(midi_bytes: Sequence[int]) -> bytes:
    """Unpack 7-bit MIDI bytes (8 bytes -> 7 bytes) back to 8-bit binary data."""
    out = bytearray()
    for i in range(0, len(midi_bytes), 8):
        head = midi_bytes[i]
        for j, b in enumerate(midi_bytes[i + 1 : i + 8]):
            out.append((b & 0x7F) | (((head >> j) & 1) << 7))
    return bytes(out)


def enc7(value: int, num_bytes: int) -> List[int]:
    """Encode an integer as big-endian 7-bit MIDI bytes."""
    return [(value >> (7 * (num_bytes - 1 - i))) & 0x7F for i in range(num_bytes)]


def dec7(midi_bytes: Sequence[int]) -> int:
    """Decode big-endian 7-bit MIDI bytes into an integer."""
    v = 0
    for b in midi_bytes:
        v = (v << 7) | (b & 0x7F)
    return v


def validate_kit_slot_index(slot_idx: object) -> int:
    """Return a hardware kit slot as an integer in the valid 0..127 range."""
    if isinstance(slot_idx, bool):
        raise TRHardwareError("Invalid kit slot (must be an integer from 0..127).")
    try:
        normalized = operator.index(slot_idx)
    except TypeError as exc:
        raise TRHardwareError("Invalid kit slot (must be an integer from 0..127).") from exc
    if not 0 <= normalized <= 127:
        raise TRHardwareError("Invalid kit slot (must be 0..127).")
    return normalized


def decode_nibbles(midi_bytes: Sequence[int]) -> int:
    """Decode big-endian 4-bit nibbles into an integer."""
    v = 0
    for b in midi_bytes:
        v = (v << 4) | (b & 0x0F)
    return v


def addr_offset(base_addr: Sequence[int], step: Sequence[int], count: int = 1) -> List[int]:
    """Add `count * step` to a 4-byte 7-bit Roland address."""
    return enc7(dec7(base_addr) + dec7(step) * count, 4)


# ---------------------------------------------------------------------------
# Cross-Platform MIDI Port Abstraction (rtmidi + native Windows WinMM ctypes)
# ---------------------------------------------------------------------------

class _WinMMTransport:
    """Zero-dependency Windows WinMM MIDI In/Out transport supporting long SysEx messages."""

    CALLBACK_FUNCTION = 0x00030000
    MIM_DATA = 0x3C3
    MIM_LONGDATA = 0x3C4
    SYSEX_BUF_SIZE = 4096
    NUM_SYSEX_BUFS = 8

    class MIDIINCAPSW(ctypes.Structure):
        _fields_ = [
            ("wMid", ctypes.c_uint16),
            ("wPid", ctypes.c_uint16),
            ("vDriverVersion", ctypes.c_uint32),
            ("szPname", ctypes.c_wchar * 32),
            ("dwSupport", ctypes.c_uint32),
        ]

    class MIDIOUTCAPSW(ctypes.Structure):
        _fields_ = [
            ("wMid", ctypes.c_uint16),
            ("wPid", ctypes.c_uint16),
            ("vDriverVersion", ctypes.c_uint32),
            ("szPname", ctypes.c_wchar * 32),
            ("wTechnology", ctypes.c_uint16),
            ("wVoices", ctypes.c_uint16),
            ("wNotes", ctypes.c_uint16),
            ("wChannelMask", ctypes.c_uint16),
            ("dwSupport", ctypes.c_uint32),
        ]

    class MIDIHDR(ctypes.Structure):
        _fields_ = [
            ("lpData", ctypes.c_char_p),
            ("dwBufferLength", ctypes.c_uint32),
            ("dwBytesRecorded", ctypes.c_uint32),
            ("dwUser", ctypes.c_size_t),
            ("dwFlags", ctypes.c_uint32),
            ("lpNext", ctypes.c_void_p),
            ("reserved", ctypes.c_size_t),
            ("dwOffset", ctypes.c_uint32),
            ("dwReserved", ctypes.c_size_t * 8),
        ]

    def __init__(self) -> None:
        self.winmm = ctypes.windll.winmm
        self.h_in = ctypes.c_void_p()
        self.h_out = ctypes.c_void_p()
        self.rx_queue: "queue.Queue[List[int]]" = queue.Queue()
        self._closing = False
        self._in_buffers: List[Tuple[ctypes.Array, _WinMMTransport.MIDIHDR]] = []
        self._cb_type = ctypes.WINFUNCTYPE(
            None,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_size_t,
            ctypes.c_size_t,
            ctypes.c_size_t,
        )
        self._cb_ref = self._cb_type(self._midi_in_proc)

    def get_in_ports(self) -> List[str]:
        n = self.winmm.midiInGetNumDevs()
        names = []
        caps = self.MIDIINCAPSW()
        for i in range(n):
            if self.winmm.midiInGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
                names.append(caps.szPname)
            else:
                names.append(f"MIDI In {i}")
        return names

    def get_out_ports(self) -> List[str]:
        n = self.winmm.midiOutGetNumDevs()
        names = []
        caps = self.MIDIOUTCAPSW()
        for i in range(n):
            if self.winmm.midiOutGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
                names.append(caps.szPname)
            else:
                names.append(f"MIDI Out {i}")
        return names

    def _midi_in_proc(self, h_midi_in, w_msg, dw_instance, dw_param1, dw_param2) -> None:
        if w_msg == self.MIM_DATA and not self._closing:
            status = dw_param1 & 0xFF
            d1 = (dw_param1 >> 8) & 0x7F
            d2 = (dw_param1 >> 16) & 0x7F
            if status >= 0x80:
                self.rx_queue.put([status, d1, d2])
        elif w_msg == self.MIM_LONGDATA and not self._closing and dw_param1:
            hdr = ctypes.cast(dw_param1, ctypes.POINTER(self.MIDIHDR)).contents
            if hdr.dwBytesRecorded > 0 and hdr.lpData:
                raw = ctypes.string_at(hdr.lpData, hdr.dwBytesRecorded)
                self.rx_queue.put(list(raw))
            if not self._closing and self.h_in.value:
                self.winmm.midiInAddBuffer(self.h_in, ctypes.c_void_p(dw_param1), ctypes.sizeof(self.MIDIHDR))

    def open_ports(self, in_idx: Optional[int], out_idx: int) -> None:
        self._closing = False
        if in_idx is not None:
            rc_in = self.winmm.midiInOpen(
                ctypes.byref(self.h_in), in_idx, self._cb_ref, 0, self.CALLBACK_FUNCTION
            )
            if rc_in != 0:
                raise TRHardwareError(f"WinMM midiInOpen failed with code {rc_in}")

        rc_out = self.winmm.midiOutOpen(ctypes.byref(self.h_out), out_idx, 0, 0, 0)
        if rc_out != 0:
            if self.h_in.value:
                self.winmm.midiInClose(self.h_in)
                self.h_in = ctypes.c_void_p()
            raise TRHardwareError(f"WinMM midiOutOpen failed with code {rc_out}")

        if in_idx is not None:
            self._in_buffers.clear()
            for _ in range(self.NUM_SYSEX_BUFS):
                buf = ctypes.create_string_buffer(self.SYSEX_BUF_SIZE)
                hdr = self.MIDIHDR()
                hdr.lpData = ctypes.cast(buf, ctypes.c_char_p)
                hdr.dwBufferLength = self.SYSEX_BUF_SIZE
                hdr.dwFlags = 0
                self.winmm.midiInPrepareHeader(self.h_in, ctypes.byref(hdr), ctypes.sizeof(hdr))
                self.winmm.midiInAddBuffer(self.h_in, ctypes.byref(hdr), ctypes.sizeof(hdr))
                self._in_buffers.append((buf, hdr))

            self.winmm.midiInStart(self.h_in)

    def send_message(self, sysex_bytes: Sequence[int]) -> None:
        if not self.h_out.value:
            raise TRHardwareError("MIDI Out port is not open.")
        raw = bytes(sysex_bytes)
        buf = ctypes.create_string_buffer(raw, len(raw))
        hdr = self.MIDIHDR()
        hdr.lpData = ctypes.cast(buf, ctypes.c_char_p)
        hdr.dwBufferLength = len(raw)
        hdr.dwBytesRecorded = len(raw)
        hdr.dwFlags = 0
        self.winmm.midiOutPrepareHeader(self.h_out, ctypes.byref(hdr), ctypes.sizeof(hdr))
        try:
            rc = self.winmm.midiOutLongMsg(self.h_out, ctypes.byref(hdr), ctypes.sizeof(hdr))
            if rc != 0:
                raise TRHardwareError(f"WinMM midiOutLongMsg failed with code {rc}")
            # Wait briefly for MHDR_DONE (0x01) before unpreparing the header
            deadline = time.monotonic() + 1.0
            while not (hdr.dwFlags & 0x01) and time.monotonic() < deadline:
                time.sleep(0.0005)
        finally:
            self.winmm.midiOutUnprepareHeader(self.h_out, ctypes.byref(hdr), ctypes.sizeof(hdr))

    def send_short_message(self, status: int, data1: int, data2: int = 0) -> None:
        if not self.h_out.value:
            raise TRHardwareError("MIDI Out port is not open.")
        dw_msg = (status & 0xFF) | ((data1 & 0x7F) << 8) | ((data2 & 0x7F) << 16)
        rc = self.winmm.midiOutShortMsg(self.h_out, dw_msg)
        if rc != 0:
            raise TRHardwareError(f"WinMM midiOutShortMsg failed with code {rc}")

    def send_realtime(self, status: int) -> None:
        if not self.h_out.value:
            raise TRHardwareError("MIDI Out port is not open.")
        rc = self.winmm.midiOutShortMsg(self.h_out, status & 0xFF)
        if rc != 0:
            raise TRHardwareError(f"WinMM midiOutShortMsg realtime failed with code {rc}")

    def get_message(self) -> Optional[List[int]]:
        try:
            return self.rx_queue.get_nowait()
        except queue.Empty:
            return None

    def close(self) -> None:
        self._closing = True
        if self.h_in.value:
            self.winmm.midiInReset(self.h_in)
            for _, hdr in self._in_buffers:
                self.winmm.midiInUnprepareHeader(self.h_in, ctypes.byref(hdr), ctypes.sizeof(hdr))
            self._in_buffers.clear()
            self.winmm.midiInClose(self.h_in)
            self.h_in = ctypes.c_void_p()
        if self.h_out.value:
            self.winmm.midiOutReset(self.h_out)
            self.winmm.midiOutClose(self.h_out)
            self.h_out = ctypes.c_void_p()


class _RtMidiTransport:
    """python-rtmidi transport wrapper for macOS, Linux, and Windows."""

    def __init__(self) -> None:
        self.inp = rtmidi.MidiIn()
        self.out = rtmidi.MidiOut()
        self.inp.ignore_types(sysex=False, timing=False, active_sense=True)

    def get_in_ports(self) -> List[str]:
        return list(self.inp.get_ports())

    def get_out_ports(self) -> List[str]:
        return list(self.out.get_ports())

    def open_ports(self, in_idx: Optional[int], out_idx: int) -> None:
        if in_idx is not None:
            self.inp.open_port(in_idx)
        self.out.open_port(out_idx)

    def send_message(self, sysex_bytes: Sequence[int]) -> None:
        self.out.send_message(list(sysex_bytes))

    def send_short_message(self, status: int, data1: int, data2: int = 0) -> None:
        self.out.send_message([status & 0xFF, data1 & 0x7F, data2 & 0x7F])

    def send_realtime(self, status: int) -> None:
        self.out.send_message([status & 0xFF])

    def get_message(self) -> Optional[List[int]]:
        msg = self.inp.get_message()
        return list(msg[0]) if msg else None

    def close(self) -> None:
        try:
            self.inp.close_port()
        except Exception:
            pass
        try:
            self.out.close_port()
        except Exception:
            pass


def create_midi_transport():
    """Return an active cross-platform MIDI transport instance."""
    if rtmidi is not None:
        return _RtMidiTransport()
    if platform.system() == "Windows":
        return _WinMMTransport()
    raise TRHardwareError(
        "USB MIDI requires 'python-rtmidi' on macOS/Linux. Install it with: pip install python-rtmidi"
    )


class MidiCcThrottler:
    """Rate-limits per-(channel, cc) MIDI CC sends during rapid UI slider drags."""

    def __init__(self, min_interval_sec: float = 0.025) -> None:
        self.min_interval_sec = min_interval_sec
        self._last_sent: Dict[Tuple[int, int], Tuple[float, int]] = {}

    def should_send(self, channel: int, cc: int, value: int, force: bool = False) -> bool:
        now = time.monotonic()
        key = (channel & 0x0F, cc & 0x7F)
        prev = self._last_sent.get(key)
        if not force and prev is not None:
            last_t, last_v = prev
            if last_v == value or (now - last_t) < self.min_interval_sec:
                return False
        self._last_sent[key] = (now, value)
        return True


def list_midi_ports() -> Dict[str, List[str]]:
    """List available MIDI input and output port names on the system."""
    try:
        t = create_midi_transport()
        try:
            return {"inputs": t.get_in_ports(), "outputs": t.get_out_ports()}
        finally:
            t.close()
    except Exception:
        return {"inputs": [], "outputs": []}


class RolandTRHardware:
    """USB MIDI (SysEx) interface for both Roland TR-8S and Roland TR-6S."""

    def __init__(
        self,
        machine: Optional[str] = None,
        device_id: int = DEFAULT_DEVICE_ID,
        timeout: float = 2.0,
        transport: Optional[object] = None,
    ) -> None:
        self.dev = device_id
        self.timeout = timeout
        self.transport = transport if transport is not None else create_midi_transport()
        self._partial: List[int] = []
        self.machine: str = "TR-8S"
        self.model_id: List[int] = MODEL_IDS["TR-8S"]
        self.port_name: str = ""
        self.version: Tuple[str, str] = ("", "")

        candidates = [machine.upper()] if machine and machine.upper() in MODEL_IDS else ["TR-8S", "TR-6S"]
        in_ports = self.transport.get_in_ports()
        out_ports = self.transport.get_out_ports()
        last_err: Optional[Exception] = None

        for mach in candidates:
            self.machine = mach
            self.model_id = MODEL_IDS[mach]
            for hint in PORT_HINTS[mach]:
                in_idx = next(
                    (i for i, n in enumerate(in_ports) if hint in n and ("CTRL" in n) == ("CTRL" in hint)),
                    None,
                )
                out_idx = next(
                    (i for i, n in enumerate(out_ports) if hint in n and ("CTRL" in n) == ("CTRL" in hint)),
                    None,
                )
                if in_idx is None or out_idx is None:
                    continue
                try:
                    self.transport.open_ports(in_idx, out_idx)
                    self.version = self.read_version()
                    self.port_name = hint
                    return
                except Exception as exc:
                    last_err = exc
                    self.transport.close()
                    self.transport = create_midi_transport()

        self.close()
        target_label = machine or "TR-8S / TR-6S"
        raise TRHardwareError(
            f"No response from {target_label} over USB MIDI ({last_err or 'no matching MIDI ports found'}). "
            f"Verify that the Roland USB driver is installed, the unit is ON (not in Storage mode), "
            f"UTILITY > MIDI > Device ID is set to 17, and no DAW is locking the MIDI port."
        )

    @property
    def pad_count(self) -> int:
        return 6 if self.machine == "TR-6S" else 11

    @property
    def pad_defs(self):
        return TR6S_PADS if self.machine == "TR-6S" else TR8S_PADS

    def close(self) -> None:
        self.transport.close()

    def _build_sysex(self, cmd: int, address: Sequence[int], data: Sequence[int]) -> List[int]:
        body = list(address) + list(data)
        return [0xF0, ROLAND_MFG_ID, self.dev, *self.model_id, cmd, *body, roland_checksum(body), 0xF7]

    def send_cc(self, channel: int, cc: int, value: int) -> None:
        """Send a standard MIDI Control Change message (channel 0-15, default 9 for Ch 10)."""
        self.transport.send_short_message(0xB0 | (channel & 0x0F), cc & 0x7F, value & 0x7F)

    def send_note_on(self, channel: int, note: int, velocity: int = 100) -> None:
        """Send a MIDI Note On message."""
        self.transport.send_short_message(0x90 | (channel & 0x0F), note & 0x7F, velocity & 0x7F)

    def send_note_off(self, channel: int, note: int) -> None:
        """Send a MIDI Note Off message."""
        self.transport.send_short_message(0x80 | (channel & 0x0F), note & 0x7F, 0)

    def send_raw_sysex(self, sysex_bytes: Sequence[int]) -> None:
        """Send a raw Roland SysEx packet."""
        self.transport.send_message(sysex_bytes)

    def _flush(self) -> None:
        while self.transport.get_message() is not None:
            pass
        self._partial = []

    def _receive_complete_sysex(self) -> Optional[List[int]]:
        msg = self.transport.get_message()
        if not msg:
            return None
        if self._partial or (msg[0] == 0xF0 and msg[-1] != 0xF7):
            self._partial.extend(msg)
            if self._partial[-1] != 0xF7:
                return None
            full, self._partial = self._partial, []
            return full
        return msg

    def _ask(self, cmd: int, address: Sequence[int], data: Sequence[int]) -> List[int]:
        self._flush()
        self.transport.send_message(self._build_sysex(cmd, address, data))
        expected_head = [0xF0, ROLAND_MFG_ID, self.dev, *self.model_id, DT1, *address]
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            msg = self._receive_complete_sysex()
            if not msg:
                time.sleep(0.001)
                continue
            if msg[: len(expected_head)] == expected_head and msg[-1] == 0xF7:
                if roland_checksum(msg[8:-2]) != msg[-2]:
                    raise TRHardwareError(f"SysEx checksum error in reply from {self.machine}.")
                return msg[len(expected_head) : -2]
        raise TRHardwareError(f"Timeout waiting for {self.machine} at address {bytes(address).hex()}")

    def _command(self, name: str, data: Sequence[int] = (0,), timeout: Optional[float] = None) -> List[int]:
        addr = addr_offset(UTILITY_BASE, [COMMANDS[name]])
        if timeout is not None:
            prev, self.timeout = self.timeout, timeout
            try:
                return self._ask(DT1, addr, data)
            finally:
                self.timeout = prev
        return self._ask(DT1, addr, data)

    def _send(self, address: Sequence[int], data: Sequence[int]) -> None:
        self.transport.send_message(self._build_sysex(DT1, address, data))
        time.sleep(SEND_GAP)

    def _param(self, spec: Tuple[List[int], int], index: int, step: int = 0) -> List[int]:
        base, size = spec
        addr = addr_offset(addr_offset(base, ADDR_BLOCK_STEP, index), [0x01, 0x00], step)
        return self._ask(RQ1, addr, enc7(size, 4))

    # ---- Hardware Read Operations ----

    def read_version(self) -> Tuple[str, str]:
        d = self._command("version")
        return bytes(d[:4]).decode("ascii", "replace"), bytes(d[4:8]).decode("ascii", "replace")

    def is_playing(self) -> bool:
        return self._command("playing")[0] != 0

    def read_storage(self) -> Dict[str, int]:
        d = self._command("freeArea")
        total, longest, top = dec7(d[0:4]), dec7(d[4:8]), dec7(d[8:12])
        free_tones = dec7(self._command("freeToneCount")[:2])
        return {
            "free_bytes": total,
            "longest_free": longest,
            "top_free_address": top,
            "free_tones": free_tones,
        }

    def read_kit(self, slot_idx: int) -> Dict[str, object]:
        slot_idx = validate_kit_slot_index(slot_idx)
        name = bytes(self._param(KIT_NAME_SPEC, slot_idx)).split(b"\x00")[0].decode("ascii", "replace").strip()
        tones = [decode_nibbles(self._param(KIT_TONE_SPEC, slot_idx, i)[:4]) for i in range(self.pad_count)]
        return {"id": slot_idx, "name": name, "tones": tones}

    def read_tone(self, tone_id: int) -> Dict[str, object]:
        loaded = self._param(TONE_TYPE_SPEC, tone_id)[0] != 0
        info: Dict[str, object] = {
            "id": tone_id,
            "us": tone_id - MIN_USER_TONE + 1,
            "loaded": loaded,
        }
        if loaded:
            info.update(
                name=bytes(self._param(TONE_NAME_SPEC, tone_id)).split(b"\x00")[0].decode("ascii", "replace").strip(),
                category=self._param(TONE_CAT_SPEC, tone_id)[0],
                address=decode_nibbles(self._param(TONE_ADDR_SPEC, tone_id)),
                size=decode_nibbles(self._param(TONE_SIZE_SPEC, tone_id)),
                channels=self._param(TONE_CHAN_SPEC, tone_id)[0],
            )
        return info

    def read_all(self, progress: Optional[Callable[[float], None]] = None) -> Dict[str, object]:
        kits = []
        tones = []
        total_steps = 128 + (MAX_USER_TONE - MIN_USER_TONE + 1)
        for k in range(128):
            kits.append(self.read_kit(k))
            if progress:
                progress((k + 1) / total_steps)
        for t in range(MIN_USER_TONE, MAX_USER_TONE + 1):
            info = self.read_tone(t)
            if info["loaded"]:
                tones.append(info)
            if progress:
                progress((129 + t - MIN_USER_TONE) / total_steps)
        return {
            "machine": self.machine,
            "version": self.version,
            "storage": self.read_storage(),
            "kits": kits,
            "tones": tones,
        }

    # ---- Hardware Write & Management Operations ----

    @contextlib.contextmanager
    def locked(self, display_text: str = "TR SAMPLE MGR") -> Iterator[None]:
        if self.is_playing():
            raise TRHardwareError(f"Stop playback on the {self.machine} before transferring data.")
        if self._command("lock", [1])[0] != 0:
            raise TRHardwareError(f"The {self.machine} refused to lock its panel.")
        try:
            time.sleep(0.5)
            msg_bytes = list(display_text.encode("ascii", "replace")[:32].ljust(32, b" "))
            self._command("display", msg_bytes)
            yield
        finally:
            self._command("lock", [0])

    def _replies(self, timeout: float) -> Iterator[Tuple[List[int], List[int]]]:
        head = [0xF0, ROLAND_MFG_ID, self.dev, *self.model_id, DT1]
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            msg = self._receive_complete_sysex()
            if not msg:
                time.sleep(0.001)
                continue
            if msg[: len(head)] == head and msg[-1] == 0xF7 and len(msg) >= len(head) + 6:
                if roland_checksum(msg[8:-2]) != msg[-2]:
                    raise TRHardwareError(f"Corrupt reply from {self.machine} during transfer.")
                yield msg[8:12], msg[12:-2]
                deadline = time.monotonic() + timeout
        raise TRHardwareError(f"The {self.machine} stopped responding during transfer.")

    def send_data(
        self,
        kind: str,
        params: Sequence[int],
        data: bytes,
        progress: Optional[Callable[[int], None]] = None,
        cancel_cb: Optional[Callable[[], bool]] = None,
    ) -> None:
        if kind == "kit":
            if not params:
                raise TRHardwareError("Kit transfers require a destination slot.")
            params = [validate_kit_slot_index(params[0]), *params[1:]]
        start_addr = addr_offset(UTILITY_BASE, [SEND_CMD[kind]])
        prog_addr = addr_offset(UTILITY_BASE, PROGRESS_OFFSET)
        self._flush()
        param_bytes = [b for p in params for b in enc7(p, 4)]
        self.transport.send_message(self._build_sysex(DT1, start_addr, param_bytes))

        pos = 0
        for address, reply in self._replies(10.0):
            if cancel_cb and cancel_cb():
                raise TRHardwareError("USB transfer cancelled.")
            if address == prog_addr:
                if reply[0] > 100:
                    raise TRHardwareError(f"The {self.machine} rejected the {kind} transfer.")
                if progress:
                    progress(reply[0])
                if reply[0] == 100:
                    return
            elif address == start_addr and reply[0] != 0:
                raise TRHardwareError(f"The {self.machine} refused the {kind} transfer.")
            if pos < len(data):
                chunk_sz = 1024
                while pos + chunk_sz > len(data):
                    chunk_sz >>= 1
                time.sleep(CHUNK_GAP)
                chunk_addr = addr_offset(UTILITY_BASE, [0x01, chunk_sz.bit_length() - 1])
                self.transport.send_message(
                    self._build_sysex(DT1, chunk_addr, pack7(data[pos : pos + chunk_sz]))
                )
                pos += chunk_sz

    def get_data(self, kind: str, index: int, size: Optional[int] = None) -> bytes:
        if kind == "kit":
            index = validate_kit_slot_index(index)
        size = size or RECORD_SIZES[kind]
        start_addr = addr_offset(UTILITY_BASE, [GET_CMD[kind]])
        chunk_addrs = {dec7(addr_offset(UTILITY_BASE, [0x01, k])) for k in range(11)}
        self._flush()
        payload = enc7(index, 4) + enc7(size if kind == "sample" else 1, 4)
        self.transport.send_message(self._build_sysex(DT1, start_addr, payload))

        out = bytearray()
        for address, reply in self._replies(10.0):
            if address == start_addr:
                if reply[0] != 0:
                    raise TRHardwareError(f"The {self.machine} refused to send {kind} {index}.")
            elif dec7(address) in chunk_addrs:
                out.extend(unpack7(reply))
                if len(out) >= size:
                    return bytes(out[:size])
        raise TRHardwareError(f"Incomplete {kind} read from {self.machine}.")

    def fetch_kit_from_hardware(self, slot_idx: int) -> KitData:
        """Fetch a kit (1312-byte KIT chunk) directly from hardware slot (0..127)."""
        slot_idx = validate_kit_slot_index(slot_idx)
        kit_body = self.get_data("kit", slot_idx, 1312)
        kit_name = bytes(kit_body[:16]).split(b"\x00")[0].decode("ascii", "replace").strip() or "DUMPED_KIT"
        pad_defs = TR6S_PADS if self.machine == "TR-6S" else TR8S_PADS
        k_info = self.read_kit(slot_idx)
        slots: List[PadSlot] = []
        for i, (pad_id, _, _, _, pad_color, _) in enumerate(pad_defs):
            pad_ofs = INST_OFS + i * INST_STRIDE
            tone_id = int(k_info["tones"][i])
            if tone_id < USER_TONE_BASE:
                raise TRHardwareError(
                    f"Only user-sample kits are supported; pad {i + 1} [{pad_id}] uses a hardware tone."
                )
            tone = self.read_tone(tone_id)
            if not tone["loaded"]:
                raise TRHardwareError(
                    f"Only user-sample kits are supported; pad {i + 1} [{pad_id}] has no loaded user sample."
                )
            pcm = self.get_data("pcmTone", tone_id)
            if len(pcm) < 64:
                raise TRHardwareError(f"Incomplete PCM data for pad {i + 1} [{pad_id}].")
            n_frames = int.from_bytes(pcm[16:20], "little") + 1
            sample_rate = int.from_bytes(pcm[24:28], "little") or 44100
            channels = max(1, min(2, int(pcm[28]) or int(tone["channels"])))
            address = int(tone["address"])
            raw = self.get_data("sample", address, n_frames * channels * 2)
            if len(raw) != n_frames * channels * 2:
                raise TRHardwareError(f"Incomplete audio data for pad {i + 1} [{pad_id}].")
            audio = np.frombuffer(raw, dtype="<i2").reshape(channels, n_frames).T.copy()
            pad_level = int(kit_body[pad_ofs + 2]) if pad_ofs + 2 < len(kit_body) else 100
            pad_pan = int(kit_body[pad_ofs + 3]) if pad_ofs + 3 < len(kit_body) else 64
            pad_decay = int(kit_body[pad_ofs + 5]) if pad_ofs + 5 < len(kit_body) else 64
            raw_tune = int(kit_body[pad_ofs + 10]) if pad_ofs + 10 < len(kit_body) else 128
            slots.append(PadSlot(
                pad_id=pad_id,
                name=str(tone["name"])[:16],
                audio=audio,
                sample_rate=sample_rate,
                category=int(tone["category"]),
                color=int(kit_body[COLOR_OFS + i]) if kit_body[COLOR_OFS + i] < 12 else pad_defs[i][4],
                level=pad_level,
                pan=pad_pan,
                tune=max(-100, min(100, raw_tune - 128)),
                decay=pad_decay,
            ))
        return KitData(machine=self.machine, name=kit_name, slots=slots, kit_body=kit_body)

    def _commit_write(self, kind: str, index: int) -> None:
        self._send(addr_offset(UTILITY_BASE, [WRITE_CMD[kind]]), enc7(index, 2))

    def write_kit_slot(
        self,
        slot_idx: int,
        kit_body_bytes: bytes,
        progress: Optional[Callable[[int], None]] = None,
        cancel_cb: Optional[Callable[[], bool]] = None,
    ) -> None:
        slot_idx = validate_kit_slot_index(slot_idx)
        if len(kit_body_bytes) != KIT_BODY_SIZE:
            raise TRHardwareError(f"Invalid kit body length (must be {KIT_BODY_SIZE} bytes).")
        self.send_data("kit", [slot_idx, 1], kit_body_bytes, progress, cancel_cb)
        self._commit_write("kit", slot_idx)
        verify = self.get_data("kit", slot_idx)
        derived_bytes = {INST_OFS + i * INST_STRIDE + 4 for i in range(11)}
        if any(g != b for k, (g, b) in enumerate(zip(verify, kit_body_bytes)) if k not in derived_bytes):
            raise TRHardwareError(f"Kit slot {slot_idx + 1} verification failed after write.")

    def upload_sample(
        self,
        tone_bytes: bytes,
        pcmt_bytes: bytes,
        audio_bytes: bytes,
        progress: Optional[Callable[[int], None]] = None,
        cancel_cb: Optional[Callable[[], bool]] = None,
    ) -> int:
        st = self.read_storage()
        addr = st["top_free_address"]
        if st["free_tones"] < 1 or len(audio_bytes) > st["longest_free"] or addr + len(audio_bytes) - 1 > MAX_SAMPLE_ADDR:
            raise TRHardwareError(
                f"Not enough free sample memory or slots on {self.machine} (run Optimize to defragment)."
            )
        self.send_data("sample", [addr, len(audio_bytes)], audio_bytes, progress, cancel_cb)
        tone_id = dec7(self._command("freeTone")[:2])
        if not MIN_USER_TONE <= tone_id <= MAX_USER_TONE:
            raise TRHardwareError(f"No free user sample slots available on {self.machine}.")
        self.send_data("tone", [tone_id, 1], tone_bytes, None, cancel_cb)
        right_addr = addr + int.from_bytes(pcmt_bytes[8:12], "little") if pcmt_bytes[28] > 1 else addr
        updated_pcmt = addr.to_bytes(4, "little") + right_addr.to_bytes(4, "little") + pcmt_bytes[8:]
        self.send_data("pcmTone", [tone_id, 1], updated_pcmt, None, cancel_cb)
        self._commit_write("tone", tone_id)
        if self.get_data("tone", tone_id) != bytes(tone_bytes) or self.get_data("pcmTone", tone_id)[:8] != updated_pcmt[:8]:
            raise TRHardwareError(f"Sample slot US {tone_id - MIN_USER_TONE + 1} verification failed.")
        return tone_id

    def find_existing_sample(
        self,
        audio_int16: np.ndarray,
        sample_rate: int,
        loaded_tones: List[Dict[str, object]],
    ) -> Optional[int]:
        arr = np.asarray(audio_int16, dtype="<i2")
        if arr.ndim == 1:
            arr = arr[:, np.newaxis]
        n, ch = arr.shape
        planar_want = np.ascontiguousarray(arr.T, dtype="<i2").tobytes()
        for t in loaded_tones:
            if (
                t.get("size") == n * 2
                and t.get("channels") == ch
                and int.from_bytes(self.get_data("pcmTone", int(t["id"]))[24:28], "little") == sample_rate
                and self.get_data("sample", int(t["address"]), len(planar_want)) == planar_want
            ):
                return int(t["id"])
        return None

    def upload_kit(
        self,
        kit: KitData,
        slot_idx: int,
        existing_tones: Optional[List[Dict[str, object]]] = None,
        status_cb: Optional[Callable[[str], None]] = None,
        progress_cb: Optional[Callable[[int], None]] = None,
        cancel_cb: Optional[Callable[[], bool]] = None,
    ) -> Dict[str, object]:
        """Upload a KitData to `slot_idx` (0..127), deduplicating existing samples automatically."""
        slot_idx = validate_kit_slot_index(slot_idx)
        if kit.machine != self.machine or len(kit.slots) < self.pad_count:
            kit = convert_kit_machine(kit, self.machine)
        empty_pads = [i + 1 for i, slot in enumerate(kit.slots[: self.pad_count]) if not slot.is_user_sample]
        if len(kit.slots) < self.pad_count:
            empty_pads.extend(range(len(kit.slots) + 1, self.pad_count + 1))
        if empty_pads:
            raise TRHardwareError(
                f"Only user-sample kits are supported; pads {', '.join(str(i) for i in empty_pads)} are empty."
            )

        if existing_tones is None:
            existing_tones = []
            for t in range(MIN_USER_TONE, MAX_USER_TONE + 1):
                info = self.read_tone(t)
                if info["loaded"]:
                    existing_tones.append(info)

        tone_ids: List[int] = []
        uploaded_count = 0
        reused_count = 0
        pad_defs = self.pad_defs

        with self.locked(f"LOAD {kit.name[:10]}"):
            for i in range(self.pad_count):
                slot = kit.slots[i]
                if not slot.is_user_sample:
                    raise TRHardwareError(
                        f"Only user-sample kits are supported; pad {i + 1} [{slot.pad_id}] is empty."
                    )

                if status_cb:
                    status_cb(f"Checking pad {slot.pad_id} ({slot.name})...")
                existing_id = self.find_existing_sample(slot.audio, slot.sample_rate, existing_tones)
                if existing_id is not None:
                    tone_ids.append(existing_id)
                    reused_count += 1
                    continue

                if status_cb:
                    status_cb(f"Uploading pad {slot.pad_id} ({slot.name})...")
                t_bytes, p_bytes, a_bytes = encode_sample_record(
                    name=slot.name or pad_defs[i][1],
                    audio=slot.audio,
                    sample_rate=slot.sample_rate,
                    addr=0,
                    category=slot.category,
                )
                new_tid = self.upload_sample(t_bytes, p_bytes, a_bytes, progress_cb, cancel_cb)
                tone_ids.append(new_tid)
                uploaded_count += 1
                existing_tones.append(self.read_tone(new_tid))

            if status_cb:
                status_cb(f"Writing kit '{kit.name}' to slot {slot_idx + 1}...")
            # Read existing kit body on target slot if kit doesn't have one (without mutating caller's kit)
            orig_kit_body = kit.kit_body
            if kit.kit_body is None:
                try:
                    kit.kit_body = self.get_data("kit", slot_idx)
                except Exception:
                    pass
            try:
                body = build_kit_body(kit, tone_ids)
            finally:
                kit.kit_body = orig_kit_body
            self.write_kit_slot(slot_idx, body, progress_cb, cancel_cb)

        return {
            "slot": slot_idx,
            "tone_ids": tone_ids,
            "uploaded_samples": uploaded_count,
            "reused_samples": reused_count,
        }

    def preflight_upload(
        self,
        kit: KitData,
        slot_idx: int,
        existing_tones: Optional[List[Dict[str, object]]] = None,
    ) -> Dict[str, object]:
        """Plan a kit upload without modifying hardware or uploading samples."""
        slot_idx = validate_kit_slot_index(slot_idx)
        if kit.machine != self.machine or len(kit.slots) < self.pad_count:
            kit = convert_kit_machine(kit, self.machine)
        empty_pads = [
            i + 1
            for i, slot in enumerate(kit.slots[: self.pad_count])
            if not slot.is_user_sample
        ]
        if len(kit.slots) < self.pad_count:
            empty_pads.extend(range(len(kit.slots) + 1, self.pad_count + 1))
        if empty_pads:
            raise TRHardwareError(
                f"Only user-sample kits are supported; pads {', '.join(str(i) for i in empty_pads)} are empty."
            )

        if existing_tones is None:
            existing_tones = []
            for tone_id in range(MIN_USER_TONE, MAX_USER_TONE + 1):
                info = self.read_tone(tone_id)
                if info["loaded"]:
                    existing_tones.append(info)

        storage = self.read_storage()
        uploaded_pads: List[str] = []
        reused_pads: List[str] = []
        new_bytes = 0
        planned_samples: set[tuple[int, int, int, bytes]] = set()
        for i, slot in enumerate(kit.slots[: self.pad_count]):
            if not slot.is_user_sample:
                raise TRHardwareError(
                    f"Only user-sample kits are supported; pad {i + 1} [{slot.pad_id}] is empty."
                )
            sample_key = np.asarray(slot.audio, dtype="<i2").tobytes()
            planned_key = (
                int(slot.sample_rate),
                int(slot.channels),
                int(slot.frames),
                sample_key,
            )
            if planned_key in planned_samples:
                reused_pads.append(slot.pad_id)
                continue
            existing_id = self.find_existing_sample(slot.audio, slot.sample_rate, existing_tones)
            if existing_id is not None:
                reused_pads.append(slot.pad_id)
                planned_samples.add(planned_key)
            else:
                uploaded_pads.append(slot.pad_id)
                new_bytes += int(slot.allocated_bytes)
                planned_samples.add(planned_key)

        return {
            "machine": self.machine,
            "slot": slot_idx,
            "slot_number": slot_idx + 1,
            "kit_name": kit.name,
            "uploaded_pads": uploaded_pads,
            "reused_pads": reused_pads,
            "new_sample_bytes": new_bytes,
            "free_bytes": int(storage["free_bytes"]),
            "longest_free": int(storage["longest_free"]),
            "free_tones": int(storage["free_tones"]),
            "free_tone_slots": max(0, int(storage["free_tones"]) - len(uploaded_pads)),
            "sufficient_memory": new_bytes <= int(storage["longest_free"]),
            "sufficient_tone_slots": len(uploaded_pads) <= int(storage["free_tones"]),
        }

    def delete_samples(
        self,
        tone_ids: Sequence[int],
        status_cb: Optional[Callable[[str], None]] = None,
    ) -> Dict[int, List[int]]:
        """Safely delete unreferenced user samples (`624..1023`)."""
        ids_set = set(tone_ids)
        changed_kits: Dict[int, List[int]] = {}

        with self.locked("DELETE SAMPLES"):
            kits = []
            for k in range(128):
                k_info = self.read_kit(k)
                used_pads = [i for i, tid in enumerate(k_info["tones"]) if tid in ids_set]
                if used_pads:
                    changed_kits[k] = used_pads
                kits.append(k_info)

            for idx, tid in enumerate(sorted(ids_set), 1):
                if status_cb:
                    status_cb(f"Deleting {idx}/{len(ids_set)}: US {tid - MIN_USER_TONE + 1}...")
                if not MIN_USER_TONE <= tid <= MAX_USER_TONE:
                    raise TRHardwareError(f"Tone ID {tid} is not a user sample slot.")
                still_used = [k["name"] for k in kits if tid in k["tones"]]
                if still_used:
                    raise TRHardwareError(f"US {tid - MIN_USER_TONE + 1} is still used by: {', '.join(still_used)}")
                self._send(addr_offset(addr_offset(TONE_CAT_SPEC[0], ADDR_BLOCK_STEP, tid), [0]), [1])
                if self._command("deleteTone", enc7(tid, 2))[0] != 0:
                    raise TRHardwareError(f"Hardware refused to delete US {tid - MIN_USER_TONE + 1}.")
                self._commit_write("tone", tid)

        return changed_kits

    def optimize_memory(self, progress: Optional[Callable[[int], None]] = None) -> None:
        """Defragment hardware sample flash memory."""
        with self.locked("OPTIMIZE MEM"):
            addr = addr_offset(UTILITY_BASE, [COMMANDS["optimize"]])
            head = [0xF0, ROLAND_MFG_ID, self.dev, *self.model_id, DT1, *addr]
            self._flush()
            self.transport.send_message(self._build_sysex(DT1, addr, [0]))
            try:
                deadline = time.monotonic() + 30.0
                pct = -1
                while pct < 100:
                    if time.monotonic() > deadline:
                        raise TRHardwareError(f"{self.machine} stopped reporting Optimize progress.")
                    msg = self._receive_complete_sysex()
                    if not msg:
                        time.sleep(0.01)
                        continue
                    if msg[: len(head)] == head:
                        pct = msg[len(head)]
                        if pct > 100:
                            raise TRHardwareError(f"{self.machine} reported an error during Optimize.")
                        if progress:
                            progress(pct)
                        deadline = time.monotonic() + 30.0
            finally:
                self._commit_write("tone", 16383)


def fetch_kit_from_hardware(
    slot_idx: int,
    machine: str = "TR-8S",
    device_id: int = DEFAULT_DEVICE_ID,
) -> KitData:
    """Connect to TR-8S/6S over USB MIDI and fetch kit slot (0..127)."""
    slot_idx = validate_kit_slot_index(slot_idx)
    hw = RolandTRHardware(machine=machine, device_id=device_id)
    try:
        return hw.fetch_kit_from_hardware(slot_idx)
    finally:
        hw.close()
