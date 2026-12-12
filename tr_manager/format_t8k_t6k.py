"""Binary reader, writer, converter, and validator for Roland TR-8S (.t8k) and TR-6S (.t6k) kit files.

Both .t8k and .t6k use the same chunked binary container format (starting with magic 'T8K '):
- File Header (0x40 = 64 bytes):
    0x00..0x03: 'T8K '
    0x04..0x07: 0 (uint32)
    0x08..0x0B: 5 (uint32 number of chunks)
    0x0C..0x0F: 0 (uint32)
    0x10..0x1F: 16 ASCII spaces (0x20)
    0x20..0x2B: 12-byte Device ID
    0x2C..0x37: 12 zero bytes
    0x38..0x3B: CRC-32 of all five 32-byte chunk headers
    0x3C..0x3F: CRC-32 of file header bytes 0x00..0x3B
- 5 Chunks (each with a 32-byte header):
    1. 'NAME' (16 bytes): Kit name (ASCII, space-padded)
    2. 'KIT ' (1312 bytes): Kit mixer/FX/pad parameters (11 pads for TR-8S, 6 pads for TR-6S)
    3. 'TONE' (36 * N bytes): User sample names and categories
    4. 'PCMT' (64 * N bytes): User sample memory layout, sample rate, channels
    5. 'WAVE' (variable): N sequential 'SMPL' records (16-byte header + planar int16 PCM padded to 128 KB blocks)
"""

from __future__ import annotations

import base64
import os
import struct
import zlib
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .io_utils import atomic_write_bytes, atomic_write_text

import numpy as np

# Constants
BLOCK_SIZE = 0x20000  # 128 KB (131,072 bytes = 65,536 int16 samples = ~1.486s mono @ 44.1 kHz)
HARDWARE_SAMPLE_RATE = 44100
MAX_BLOCKS = 408      # Total hardware user sample memory: 408 blocks = 51 MB (0x03300000 bytes)
MAX_USER_SLOTS = 400  # US 1..400 (tone IDs 624..1023)
MAX_SAMPLE_BYTES = 4 * 1024 * 1024   # 4 MB max per individual sample (32 blocks)
MAX_KIT_BYTES = 12 * 1024 * 1024     # 12 MB recommended max per kit file (96 blocks)
MAX_KIT_FILE_BYTES = 64 * 1024 * 1024

USER_TONE_BASE = 0x0270  # 624: Tone ID of US 1
SAMPLE_MEM_BASE = 0x00D00000  # Base address for imported kit samples
DEFAULT_DEVID = bytes([0x00, 0x83, 0x00, 0x05, 0x55, 0x14, 0x05, 0xA0, 0x02, 0x13, 0x93, 0x74])

KIT_BODY_SIZE = 1312
INST_OFS = 0x184     # 388: offset of Pad 0 inside KIT chunk
INST_STRIDE = 0x34   # 52 bytes per pad inside KIT chunk
EXT_PAD_OFS = 0x3C0  # 960: offset of extended per-pad block inside KIT chunk
EXT_PAD_STRIDE = 0x20  # 32 bytes per pad
COLOR_OFS = 0x2A     # 42: offset of pad LED color indices inside KIT chunk

COLORS = [
    "Red", "Orange", "Yellow", "Lime", "Green", "SkyBlue",
    "LightBlue", "Blue", "Purple", "Magenta", "Pink", "White",
]

CATEGORIES = [
    "IMPORT", "BD", "SD", "TOM", "RS", "HC", "CH/OH", "CC/RC",
    "PERC1", "PERC2", "PERC3", "PERC4", "PERC5", "FX/HIT",
    "VOICE", "SYNTH1", "SYNTH2", "BASS", "SCALED", "CHORD", "OTHERS",
]

# Pad definitions for TR-8S (11 pads) and TR-6S (6 pads)
TR8S_PADS = [
    ("BD", "Bass Drum", 27, "Bass Drum", 8, 1),
    ("SD", "Snare Drum", 31, "Snare Drum", 7, 2),
    ("LT", "Low Tom", 33, "Low Tom", 4, 3),
    ("MT", "Mid Tom", 34, "Mid Tom", 4, 3),
    ("HT", "High Tom", 35, "High Tom", 4, 3),
    ("RS", "Rim Shot", 36, "Rim Shot", 3, 4),
    ("HC", "Hand Clap", 37, "Hand Clap", 10, 5),
    ("CH", "Closed Hi-Hat", 38, "Closed Hi-Hat", 6, 6),
    ("OH", "Open Hi-Hat", 39, "Open Hi-Hat", 6, 6),
    ("CC", "Crash Cymbal", 40, "Crash Cymbal", 5, 7),
    ("RC", "Ride Cymbal", 41, "Ride Cymbal", 5, 7),
]

TR6S_PADS = [
    ("BD", "Bass Drum", 27, "Bass Drum", 8, 1),
    ("SD", "Snare Drum", 31, "Snare Drum", 7, 2),
    ("LT", "Low Tom", 33, "Low Tom", 4, 3),
    ("HC", "Hand Clap", 37, "Hand Clap", 10, 5),
    ("CH", "Closed Hi-Hat", 38, "Closed Hi-Hat", 6, 6),
    ("OH", "Open Hi-Hat", 39, "Open Hi-Hat", 6, 6),
]

# 50-byte pad tail required after the 2-byte tone_id for user sample playback on hardware
SAMPLE_PAD_TAIL = bytes.fromhex(
    "807f005180000001018000000000000000000000000000000000"
    "18c832000001000100ff0000200000000000000000000000"
)

# Baseline 1312-byte KIT chunk templates for TR-8S and TR-6S (so kits can be created from scratch)
_TR8S_KIT_B64 = (
    "Q1ItNzggICAgICAgICAgIGUAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAEDAwMBAQICAgIAAAAAAAAAAAAAAAAAAAAClnUUAgsK"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAFrYngHAA0AADIBDw+AgIAEgIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAwAAAAAAAAAAAAAAAAAAAAAAAAAAHuAAigBANYA1tYAAAAAAAAAAAAAAAAAAAAAAAAAAFeA//8AAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAgAEAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAGBQUFBQUFBQUFBQUGBwgI"
    "CAAAAAAAAAYHCAgIAAAAAAAABgcICAgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAACAAAAHACu0v/UYAAAAEBgAAAAAAAAAAAAAAAAAAAAAAYyDIAAAEAAQD/AAAgAAAAAAAAAAAAAABxAjb//1GAAAAB"
    "AYAAAAAAAAAAAAAAAAAAAAAAGMgyAAABAAEA/wAAIAAAAAAAAAAAAAAAcgIm+/9RWQAAAQGAAAAAAAAAAAAAAAAAAAAAABjIMgAA"
    "AQABAP8AACAAAAAAAAAAAAAAAHMCPQD/UX8AAAEBgAAAAAAAAAAAAAAAAAAAAAAYyDIAAAEAAQD/AAAgAAAAAAAAAAAAAAB0AnPR"
    "/1GmAAABAYAAAAAAAAAAAAAAAAAAAAAAGMgyAAABAAEA/wAAIAAAAAAAAAAAAAAAdQJDr/9RgAAAAQGAAAAAAAAAAAAAAAAAAAAA"
    "ABjIMgAAAQABAP8AACAAAAAAAAAAAAAAAHYCgID/UYAAAAEBgAAAAAAAAAAAAAAAAAAAAAAYyDIAAAEAAQD/AAAgAAAAAAAAAAAA"
    "AAAB3Am2A/1GmAAABAYAAAAAAAAAAAAAAAAAAAAAAGMgyAAABAAEA/wAAIAAAAAAAAAAAAAAAeAIXf/9RpgAAAQGAAAAAAAAAAAA"
    "AAAAAAAAAABjIMgAAAQABAP8AACAAAAAAAAAAAAAAAHkChID/UXMAAAEBgAAAAAAAAAAAAAAAAAAAAAAYyDIAAAEAAQD/AAAgAAAA"
    "AAAAAAAAAAB6AoD//1FZAAABAYAAAAAAAAAAAAAAAAAAAAAAGMgyAAABAAEA/wAAIAAAAAAAAAAAAAAAAwAAAAAA/wAAAyEvDQnA"
    "LUCA1q6A1tYAAAAAAAAAAAAJAAAAAACAKCgBAwCA1tZDQIDWroDW1gAAAAAAAAAAAAEAAAAAAMAtQIDWroDW1kJAgNaugNbWAAAA"
    "AAAAAAAAAQAAAAAAwC1AgNaugNbWQkCA1q6A1tYAAAAAAAAAAAABAAAAAADALUCA1q6A1tZCQIDWroDW1gAAAAAAAAAAAAEAAAAA"
    "AMAtQIDWroDW1i1AgNaugNbWAAAAAAAAAAAAAQAAAAAAwC1AgNaugNbWLUCA1q6A1tYAAAAAAAAAAAAGAAAAAACAAigBFy0NCYA3"
    "QIDWroDW1gAAAAAAAAAAAAYAAAAAAIACKAEXLQ0JgDdAgNaugNbWAAAAAAAAAAAAAQAAAAAAwC1AgNaugNbWNYCA1q6A1tYAAAAA"
    "AAAAAAAHAAAAAH+AAigBFy0NCYA1IIDWroDW1gAAAAAAAAAAAA=="
)

_TR6S_KIT_B64 = (
    "AAAAAAAAAAAAAAAAAAAAAGMAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAEDAQICAQICAgIAAAAAAAAAAAAAAAAAAAAClpkUAgsK"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAE4eHgHAA0AADIBDw+AgIAEgIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAYAAAAAAAAAAAAAAAAAAAAAAAAAAHRYgBSAAwGA1tYAAAAAAAAAAAAAAAAAAAAAAAAAAFmAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAgAEAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAGBgcIBQUFBQUFBQUGBwgAA"
    "AAAAAAAAABgcIAAAAAAAAAAAABgcIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAABQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=="
)

TR8S_DEFAULT_KIT_BODY = base64.b64decode(_TR8S_KIT_B64)
TR6S_DEFAULT_KIT_BODY = base64.b64decode(_TR6S_KIT_B64)


@dataclass
class PadSlot:
    """Represents a single instrument pad in a TR-8S (11 pads) or TR-6S (6 pads) kit."""
    pad_id: str                       # e.g., 'BD', 'SD', 'LT', ...
    name: str = ""                    # Up to 16 ASCII characters
    audio: Optional[np.ndarray] = None  # int16 numpy array of shape (frames, channels), or None if empty
    sample_rate: int = 44100          # Hardware output: 44100 Hz
    category: int = 0                 # Index into CATEGORIES (0 = IMPORT)
    color: int = 0                    # Index into COLORS (0..11)
    level: int = 100                  # Hardware Pad Volume: 0 .. 127
    pan: int = 64                     # Hardware Pan: 0 (L64) .. 64 (Center) .. 127 (R63)
    tune: int = 0                     # Hardware Tune: -100 .. +100
    decay: int = 64                   # Hardware Decay: 0 .. 127

    @property
    def is_user_sample(self) -> bool:
        return self.audio is not None and self.audio.size > 0

    @property
    def channels(self) -> int:
        if not self.is_user_sample:
            return 1
        return 1 if self.audio.ndim == 1 else int(self.audio.shape[1])

    @property
    def frames(self) -> int:
        if not self.is_user_sample:
            return 0
        return int(self.audio.shape[0])

    @property
    def duration_seconds(self) -> float:
        if not self.is_user_sample or self.sample_rate <= 0:
            return 0.0
        return self.frames / float(self.sample_rate)

    @property
    def raw_pcm_bytes(self) -> int:
        if not self.is_user_sample:
            return 0
        return self.frames * self.channels * 2

    @property
    def allocated_bytes(self) -> int:
        """Hardware allocates whole 128 KB (0x20000) blocks per sample."""
        raw = self.raw_pcm_bytes
        if raw <= 0:
            return 0
        return ((raw + BLOCK_SIZE - 1) // BLOCK_SIZE) * BLOCK_SIZE

    @property
    def allocated_blocks(self) -> int:
        return self.allocated_bytes // BLOCK_SIZE


@dataclass
class KitData:
    """Complete in-memory representation of a TR-8S (.t8k) or TR-6S (.t6k) kit."""
    machine: str = "TR-8S"  # 'TR-8S' or 'TR-6S'
    name: str = "USER KIT"
    slots: List[PadSlot] = field(default_factory=list)
    kit_body: Optional[bytes] = None
    devid: bytes = DEFAULT_DEVID
    base_address: int = SAMPLE_MEM_BASE

    def __post_init__(self) -> None:
        self.machine = "TR-6S" if "6" in self.machine.upper() else "TR-8S"
        pad_defs = TR6S_PADS if self.machine == "TR-6S" else TR8S_PADS
        if not self.slots:
            self.slots = [
                PadSlot(
                    pad_id=p[0],
                    name="",
                    audio=None,
                    sample_rate=44100,
                    category=0,
                    color=p[4],
                )
                for p in pad_defs
            ]

    @property
    def pad_count(self) -> int:
        return 6 if self.machine == "TR-6S" else 11

    @property
    def extension(self) -> str:
        return ".t6k" if self.machine == "TR-6S" else ".t8k"

    @property
    def user_sample_count(self) -> int:
        return sum(1 for s in self.slots[:self.pad_count] if s.is_user_sample)

    @property
    def is_complete(self) -> bool:
        return (
            len(self.slots) >= self.pad_count
            and self.user_sample_count == self.pad_count
        )

    @property
    def total_allocated_bytes(self) -> int:
        return sum(s.allocated_bytes for s in self.slots[:self.pad_count] if s.is_user_sample)

    @property
    def total_allocated_blocks(self) -> int:
        return self.total_allocated_bytes // BLOCK_SIZE


def format_ascii_name(text: str, length: int = 16, uppercase: bool = False) -> bytes:
    """Format a string as fixed-length space-padded printable ASCII bytes."""
    clean = (text or "").strip()
    if uppercase:
        clean = clean.upper()
    cleaned_chars = [ch if 32 <= ord(ch) <= 126 else "_" for ch in clean]
    encoded = "".join(cleaned_chars).encode("ascii", errors="replace")[:length]
    return encoded.ljust(length, b" ")


def build_chunk(tag: bytes, count: int, item_size: int, body: bytes, compute_body_crc: bool = True) -> Tuple[bytes, bytes]:
    """Construct a 32-byte chunk header and return (header, body)."""
    if len(tag) != 4:
        raise ValueError(f"Chunk tag must be 4 bytes, got {tag!r}")
    body_crc = (zlib.crc32(body) & 0xFFFFFFFF) if compute_body_crc else 0
    header_28 = tag + struct.pack("<6I", 0, len(body), 0, count, item_size, body_crc)
    header_crc = zlib.crc32(header_28) & 0xFFFFFFFF
    return header_28 + struct.pack("<I", header_crc), body


def _apply_tr8s_stereo_flags(kit_buf: bytearray, has_stereo: bool) -> None:
    """Set TR-8S kit header flags depending on whether any pad uses stereo samples."""
    if has_stereo:
        kit_buf[68] = 2
        kit_buf[69] = 150
        kit_buf[74] = 10
        kit_buf[161] = 0
        kit_buf[181] = 0
        for idx in (285, 286, 288, 289, 290, 291, 292, 293, 294, 295):
            kit_buf[idx] = 5
    else:
        kit_buf[68] = 1
        kit_buf[69] = 146
        kit_buf[74] = 7
        kit_buf[161] = 1
        kit_buf[181] = 123
        for idx in (285, 286, 288, 289):
            kit_buf[idx] = 2
        for idx in (290, 291, 292, 293, 294, 295):
            kit_buf[idx] = 3


def build_kit_body(kit: KitData, tone_ids: List[int]) -> bytes:
    """Build the 1312-byte KIT chunk body for TR-8S (11 pads) or TR-6S (6 pads)."""
    pad_count = kit.pad_count
    default_template = TR6S_DEFAULT_KIT_BODY if kit.machine == "TR-6S" else TR8S_DEFAULT_KIT_BODY

    if kit.kit_body and len(kit.kit_body) == KIT_BODY_SIZE:
        buf = bytearray(kit.kit_body)
    else:
        buf = bytearray(default_template)
        if pad_count == 11:
            buf[160:192] = bytes(32)

    # Kit name in first 16 bytes
    buf[0:16] = format_ascii_name(kit.name, 16, uppercase=False)

    # Pad LED colors at 0x2A
    for i in range(min(pad_count, len(kit.slots))):
        buf[COLOR_OFS + i] = max(0, min(11, int(kit.slots[i].color)))

    # Pad instrument blocks at 0x184 (stride 0x34 = 52 bytes)
    for i in range(pad_count):
        ofs = INST_OFS + i * INST_STRIDE
        tid = tone_ids[i]
        prev_tid = struct.unpack_from("<H", buf, ofs)[0]
        if tid >= USER_TONE_BASE:
            # Ensure pad has valid user sample playback parameters (byte 4 must be 0x00)
            if prev_tid < USER_TONE_BASE or buf[ofs + 4] != 0 or kit.kit_body is None:
                buf[ofs + 2 : ofs + INST_STRIDE] = SAMPLE_PAD_TAIL
            if kit.kit_body is None:
                ext_ofs = EXT_PAD_OFS + i * EXT_PAD_STRIDE
                buf[ext_ofs : ext_ofs + EXT_PAD_STRIDE] = b"\x0c" + bytes(EXT_PAD_STRIDE - 1)
        elif prev_tid >= USER_TONE_BASE:
            # Pad was cleared from a user sample: restore default instrument parameters
            buf[ofs + 2 : ofs + INST_STRIDE] = default_template[ofs + 2 : ofs + INST_STRIDE]
        struct.pack_into("<H", buf, ofs, tid)

        # Encode user pad level, pan, decay, tune
        if i < len(kit.slots):
            s = kit.slots[i]
            buf[ofs + 2] = max(0, min(127, int(s.level)))
            buf[ofs + 3] = max(0, min(127, int(s.pan)))
            buf[ofs + 5] = max(0, min(127, int(s.decay)))
            buf[ofs + 10] = max(0, min(255, int(s.tune) + 128))

    if pad_count == 11 and kit.kit_body is None:
        has_stereo = any(s.is_user_sample and s.channels >= 2 for s in kit.slots[:pad_count])
        _apply_tr8s_stereo_flags(buf, has_stereo)

    return bytes(buf)


def encode_sample_record(
    name: str,
    audio: np.ndarray,
    sample_rate: int,
    addr: int,
    devid: bytes = DEFAULT_DEVID,
    category: int = 0,
) -> Tuple[bytes, bytes, bytes]:
    """Encode a user sample into (TONE 36B entry, PCMT 64B entry, padded planar PCM audio bytes).

    Audio must be int16 array of shape (frames,) or (frames, channels).
    Stereo audio is stored planar (all Left int16 samples, then all Right int16 samples)
    and padded with trailing zeroes to a whole multiple of 128 KB (0x20000 bytes).
    """
    arr = np.asarray(audio, dtype="<i2")
    if arr.ndim == 1:
        arr = arr[:, np.newaxis]
    if arr.ndim != 2:
        raise ValueError(
            f"Sample '{name}' must be mono or stereo audio; "
            f"received {arr.ndim}-dimensional data."
        )
    frames, channels = arr.shape
    if channels not in (1, 2):
        raise ValueError(
            f"Sample '{name}' must have 1 or 2 channels; received {channels}."
        )

    if frames == 0:
        raise ValueError(f"Sample '{name}' has 0 audio frames")
    source_rate = int(sample_rate)
    if source_rate < 8000 or source_rate > 192000:
        raise ValueError(
            f"Sample '{name}' uses unsupported sample rate {source_rate}; "
            "use a rate between 8000 and 192000 Hz."
        )
    if source_rate != HARDWARE_SAMPLE_RATE:
        target_frames = max(
            1,
            int(round(frames * HARDWARE_SAMPLE_RATE / source_rate)),
        )
        source_positions = np.arange(frames, dtype=np.float64)
        target_positions = np.linspace(
            0.0,
            frames - 1,
            target_frames,
            dtype=np.float64,
        )
        arr = np.column_stack([
            np.interp(
                target_positions,
                source_positions,
                arr[:, channel].astype(np.float64),
            ).astype("<i2")
            for channel in range(channels)
        ])
        frames = target_frames
        sample_rate = HARDWARE_SAMPLE_RATE

    # Planar layout: transpose (frames, channels) -> (channels, frames) and serialize as int16 little-endian
    planar_bytes = np.ascontiguousarray(arr.T, dtype="<i2").tobytes()
    alloc_size = ((len(planar_bytes) + BLOCK_SIZE - 1) // BLOCK_SIZE) * BLOCK_SIZE
    padded_audio = planar_bytes.ljust(alloc_size, b"\x00")

    if alloc_size > MAX_SAMPLE_BYTES:
        raise ValueError(
            f"Sample '{name}' requires {alloc_size / (1024 * 1024):.2f} MB, exceeding the 4.00 MB per-sample hardware limit."
        )

    # 36-byte TONE entry
    cat_byte = max(0, min(len(CATEGORIES) - 1, int(category)))
    tone_entry = format_ascii_name(name, 16, uppercase=False) + bytes([cat_byte, 2]) + bytes(18)

    # 64-byte PCMT entry
    channel_bytes = frames * 2
    right_addr = addr + channel_bytes if channels == 2 else addr
    devid_12 = (devid or DEFAULT_DEVID)[:12].ljust(12, b"\x00")
    pcmt_entry = (
        struct.pack(
            "<7I2B2x",
            addr,
            right_addr,
            channel_bytes,
            0,
            frames - 1,
            frames - 1,
            int(sample_rate),
            channels,
            0x12,
        )
        + devid_12
        + bytes(20)
    )

    return tone_entry, pcmt_entry, padded_audio


def serialize_kit(kit: KitData) -> Tuple[bytes, str]:
    """Serialize a KitData object into (binary .t8k/.t6k bytes, companion .txt string)."""
    pad_count = kit.pad_count
    pad_defs = TR6S_PADS if kit.machine == "TR-6S" else TR8S_PADS

    empty_pads = [
        i + 1
        for i, slot in enumerate(kit.slots[:pad_count])
        if not slot.is_user_sample
    ]
    if len(kit.slots) < pad_count:
        empty_pads.extend(range(len(kit.slots) + 1, pad_count + 1))
    if empty_pads:
        pad_list = ", ".join(str(i) for i in empty_pads)
        raise ValueError(
            f"Only user-sample kits are supported; pads {pad_list} have no imported sample."
        )

    tone_entries: List[bytes] = []
    pcmt_entries: List[bytes] = []
    wave_parts: List[bytes] = []
    tone_ids: List[int] = []
    user_pad_indices: List[int] = []

    addr = kit.base_address

    for i in range(pad_count):
        slot = kit.slots[i] if i < len(kit.slots) else PadSlot(pad_id=pad_defs[i][0])
        if slot.is_user_sample:
            tone_b, pcmt_b, pcm_data = encode_sample_record(
                name=slot.name or pad_defs[i][1],
                audio=slot.audio,
                sample_rate=slot.sample_rate,
                addr=addr,
                devid=kit.devid,
                category=slot.category,
            )
            tone_entries.append(tone_b)
            pcmt_entries.append(pcmt_b)

            smpl_head_12 = b"SMPL" + struct.pack("<II", len(pcm_data), zlib.crc32(pcm_data) & 0xFFFFFFFF)
            smpl_head_crc = struct.pack("<I", zlib.crc32(smpl_head_12) & 0xFFFFFFFF)
            wave_parts.extend([smpl_head_12, smpl_head_crc, pcm_data])

            tone_ids.append(USER_TONE_BASE + len(user_pad_indices))
            user_pad_indices.append(i)
            addr += len(pcm_data)
        else:
            raise ValueError(
                f"Only user-sample kits are supported; pad {i + 1} has no imported sample."
            )

    num_user = len(user_pad_indices)
    if num_user == 0:
        raise ValueError(
            f"A {kit.extension} kit file requires at least 1 user sample; "
            f"the {kit.machine} fails with a Read Error when importing kits without audio."
        )

    total_pcm_bytes = addr - kit.base_address
    if total_pcm_bytes > MAX_KIT_BYTES:
        raise ValueError(
            f"Kit '{kit.name}' uses {total_pcm_bytes // BLOCK_SIZE} blocks "
            f"({total_pcm_bytes / (1024 * 1024):.2f} MB), exceeding the {MAX_KIT_BYTES // BLOCK_SIZE}-block "
            f"({MAX_KIT_BYTES / (1024 * 1024):.2f} MB) hardware limit. Enable Mono or Fit 1 Block."
        )

    kit_body_bytes = build_kit_body(kit, tone_ids)
    name_bytes = format_ascii_name(kit.name, 16, uppercase=False)

    chunks = [
        build_chunk(b"NAME", 1, 16, name_bytes),
        build_chunk(b"KIT ", 1, len(kit_body_bytes), kit_body_bytes),
        build_chunk(b"TONE", num_user, 36, b"".join(tone_entries)),
        build_chunk(b"PCMT", num_user, 64, b"".join(pcmt_entries)),
        build_chunk(b"WAVE", num_user, 0, b"".join(wave_parts), compute_body_crc=False),
    ]

    devid_12 = (kit.devid or DEFAULT_DEVID)[:12].ljust(12, b"\x00")
    file_head_56 = b"T8K " + struct.pack("<3I", 0, len(chunks), 0) + (b" " * 16) + devid_12 + bytes(12)
    chunks_crc = zlib.crc32(b"".join(h for h, _ in chunks)) & 0xFFFFFFFF
    file_head_60 = file_head_56 + struct.pack("<I", chunks_crc)
    file_head_crc = zlib.crc32(file_head_60) & 0xFFFFFFFF
    file_header = file_head_60 + struct.pack("<I", file_head_crc)

    binary_payload = bytearray(file_header)
    for h, b in chunks:
        binary_payload.extend(h)
        binary_payload.extend(b)

    # Companion .txt manifest
    kit_name_str = name_bytes.decode("ascii", errors="replace")
    txt_lines = [
        "; Kit List  Version 1.00",
        "",
        "[KIT]",
        f'1 = "{kit_name_str}"',
    ]
    for i in range(pad_count):
        slot = kit.slots[i]
        pad_short = pad_defs[i][0]
        sname_str = format_ascii_name(slot.name or pad_defs[i][3], 16, uppercase=False).decode("ascii", errors="replace")
        if i in user_pad_indices:
            us_num = user_pad_indices.index(i) + 1
            txt_lines.append(f'; {pad_short} "{sname_str}"\t(US {us_num})')
        else:
            txt_lines.append(f'; {pad_short} "{sname_str}"')
    txt_lines.append(";")
    txt_lines.append("")
    txt_lines.append("[USER SAMPLE TONE]")
    for k, pad_idx in enumerate(user_pad_indices):
        sname_str = format_ascii_name(kit.slots[pad_idx].name, 16, uppercase=False).decode("ascii", errors="replace")
        cat_name = CATEGORIES[max(0, min(len(CATEGORIES) - 1, kit.slots[pad_idx].category))]
        txt_lines.append(f'{k + 1} = "{sname_str}" ;\t{cat_name}')

    txt_content = "\r\n".join(txt_lines) + "\r\n"
    return bytes(binary_payload), txt_content


def write_kit_file(path: str, kit: KitData, write_companion_txt: bool = True) -> Tuple[str, Optional[str]]:
    """Write a .t8k or .t6k file (and optional companion .txt file) to disk."""
    expected_extension = kit.extension
    actual_extension = os.path.splitext(path)[1].lower()
    if actual_extension not in (".t8k", ".t6k"):
        raise ValueError(
            f"Invalid kit file extension '{actual_extension or '(none)'}'; "
            f"use {expected_extension} for a {kit.machine} kit."
        )
    if actual_extension != expected_extension:
        raise ValueError(
            f"Cannot write a {kit.machine} kit to '{actual_extension}'; "
            f"use {expected_extension}."
        )
    binary_data, txt_content = serialize_kit(kit)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    k_path = atomic_write_bytes(path, binary_data)

    txt_path = None
    if write_companion_txt:
        txt_path = os.path.splitext(path)[0] + ".txt"
        atomic_write_text(txt_path, txt_content, encoding="ascii", newline="")

    return k_path, txt_path


def _detect_machine_from_kit_chunk(kit_body: bytes, path_hint: str = "") -> str:
    """Detect whether a kit file is for TR-6S or TR-8S from file extension and KIT chunk layout."""
    ext = os.path.splitext(path_hint)[1].lower()
    if ext == ".t6k":
        return "TR-6S"
    if ext == ".t8k":
        return "TR-8S"
    # Heuristic fallback if no extension: check if pads 6..10 in KIT chunk are all zeroed
    if len(kit_body) >= INST_OFS + 11 * INST_STRIDE:
        tail_pads = kit_body[INST_OFS + 6 * INST_STRIDE : INST_OFS + 11 * INST_STRIDE]
        if not any(tail_pads):
            return "TR-6S"
    return "TR-8S"


def read_kit_bytes(data: bytes, path_hint: str = "", companion_txt: Optional[str] = None) -> KitData:
    """Parse a .t8k or .t6k binary buffer into a KitData instance, verifying all CRC-32 checksums."""
    if len(data) > MAX_KIT_FILE_BYTES:
        raise ValueError(f"Kit file exceeds the {MAX_KIT_FILE_BYTES // (1024 * 1024)} MB safety limit.")
    if len(data) < 0x40 or data[:4] != b"T8K ":
        raise ValueError("Not a valid Roland TR-8S (.t8k) or TR-6S (.t6k) file (missing 'T8K ' header).")

    expected_header_crc = struct.unpack_from("<I", data, 0x3C)[0]
    actual_header_crc = zlib.crc32(data[:0x3C]) & 0xFFFFFFFF
    if expected_header_crc != actual_header_crc:
        raise ValueError(
            f"File header CRC-32 mismatch: expected 0x{expected_header_crc:08X}, got 0x{actual_header_crc:08X}"
        )

    num_chunks = struct.unpack_from("<I", data, 0x08)[0]
    chunks: Dict[bytes, Tuple[int, bytes]] = {}
    pos = 0x40

    for _ in range(num_chunks):
        if pos + 32 > len(data):
            raise ValueError("Unexpected end of file while reading chunk headers.")
        tag = data[pos : pos + 4]
        body_size, _, item_count, _, body_crc, header_crc = struct.unpack_from("<6I", data, pos + 8)
        calc_hcrc = zlib.crc32(data[pos : pos + 28]) & 0xFFFFFFFF
        if header_crc != calc_hcrc:
            raise ValueError(f"Chunk {tag!r} header CRC-32 mismatch.")
        body = data[pos + 32 : pos + 32 + body_size]
        if len(body) != body_size:
            raise ValueError(f"Chunk {tag!r} truncated (expected {body_size} bytes, got {len(body)}).")
        if body_crc != 0:
            calc_bcrc = zlib.crc32(body) & 0xFFFFFFFF
            if body_crc != calc_bcrc:
                raise ValueError(f"Chunk {tag!r} body CRC-32 mismatch.")
        chunks[tag] = (item_count, body)
        pos += 32 + body_size

    for req in (b"NAME", b"KIT ", b"TONE", b"PCMT", b"WAVE"):
        if req not in chunks:
            raise ValueError(f"Missing required chunk {req!r} in kit file.")

    kit_name = chunks[b"NAME"][1].decode("ascii", errors="replace").rstrip(" \x00")
    kit_body = chunks[b"KIT "][1]
    ntone, tone_body = chunks[b"TONE"]
    pcmt_body = chunks[b"PCMT"][1]
    wave_body = chunks[b"WAVE"][1]

    if len(kit_body) < KIT_BODY_SIZE:
        raise ValueError(f"KIT chunk body too short (expected {KIT_BODY_SIZE} bytes, got {len(kit_body)}).")
    if len(tone_body) < ntone * 36 or len(pcmt_body) < ntone * 64:
        raise ValueError(f"TONE/PCMT chunk bodies truncated for {ntone} sample(s).")

    machine = _detect_machine_from_kit_chunk(kit_body, path_hint)
    pad_defs = TR6S_PADS if machine == "TR-6S" else TR8S_PADS
    pad_count = len(pad_defs)

    # Parse embedded user samples
    parsed_samples: List[Tuple[str, np.ndarray, int, int]] = []
    q = 0
    for i in range(ntone):
        t_ofs = i * 36
        s_name = tone_body[t_ofs : t_ofs + 16].decode("ascii", errors="replace").rstrip(" \x00")
        s_cat = tone_body[t_ofs + 16] if t_ofs + 16 < len(tone_body) else 0

        p_ofs = i * 64
        end_frame, _, s_rate, s_ch = struct.unpack_from("<3IB", pcmt_body, p_ofs + 16)
        n_frames = end_frame + 1
        s_ch = max(1, min(2, int(s_ch)))

        if q + 16 > len(wave_body) or wave_body[q : q + 4] != b"SMPL":
            raise ValueError(f"Corrupt or missing SMPL block #{i + 1} at WAVE offset 0x{q:X}")
        smpl_size, smpl_data_crc, smpl_hcrc = struct.unpack_from("<3I", wave_body, q + 4)
        if (zlib.crc32(wave_body[q : q + 12]) & 0xFFFFFFFF) != smpl_hcrc:
            raise ValueError(f"SMPL #{i + 1} header CRC-32 mismatch.")
        raw_block = wave_body[q + 16 : q + 16 + smpl_size]
        if len(raw_block) != smpl_size or (zlib.crc32(raw_block) & 0xFFFFFFFF) != smpl_data_crc:
            raise ValueError(f"SMPL #{i + 1} audio payload CRC-32 mismatch.")

        # Clamp frame count to available block size
        max_possible_frames = smpl_size // (2 * s_ch)
        actual_frames = min(n_frames, max_possible_frames)
        # Planar (channels, actual_frames) -> (actual_frames, channels)
        audio_arr = (
            np.frombuffer(raw_block, dtype="<i2", count=s_ch * actual_frames, offset=0)
            .reshape(s_ch, actual_frames)
            .T.copy()
        )
        source_rate = int(s_rate)
        if source_rate != 44100:
            if source_rate < 8000 or source_rate > 192000:
                raise ValueError(
                    f"Invalid sample rate {source_rate} Hz in kit sample #{i + 1}"
                )
            old_frames = audio_arr.shape[0]
            if old_frames > 0:
                new_frames = max(
                    1,
                    int(round(old_frames * 44100 / source_rate)),
                )
                old_positions = np.arange(old_frames, dtype=np.float64)
                new_positions = np.linspace(
                    0.0,
                    old_frames - 1,
                    new_frames,
                    dtype=np.float64,
                )
                audio_arr = np.column_stack([
                    np.interp(
                        new_positions,
                        old_positions,
                        audio_arr[:, channel].astype(np.float64),
                    ).astype("<i2")
                    for channel in range(audio_arr.shape[1])
                ])
            s_rate = 44100
        parsed_samples.append((s_name, audio_arr, int(s_rate or 44100), int(s_cat)))
        q += 16 + smpl_size

    colors = [min(int(c), 11) for c in kit_body[COLOR_OFS : COLOR_OFS + pad_count]]
    slots: List[PadSlot] = []
    for i in range(pad_count):
        pad_id, pad_label, default_rom_id, default_rom_name, default_color, default_cat = pad_defs[i]
        pad_ofs = INST_OFS + i * INST_STRIDE
        tid = struct.unpack_from("<H", kit_body, pad_ofs)[0]
        user_idx = tid - USER_TONE_BASE
        pad_color = colors[i] if i < len(colors) else default_color

        pad_level = int(kit_body[pad_ofs + 2]) if pad_ofs + 2 < len(kit_body) else 100
        pad_pan = int(kit_body[pad_ofs + 3]) if pad_ofs + 3 < len(kit_body) else 64
        pad_decay = int(kit_body[pad_ofs + 5]) if pad_ofs + 5 < len(kit_body) else 64
        raw_tune = int(kit_body[pad_ofs + 10]) if pad_ofs + 10 < len(kit_body) else 128
        pad_tune = max(-100, min(100, raw_tune - 128))

        if 0 <= user_idx < len(parsed_samples):
            s_name, s_audio, s_rate, s_cat = parsed_samples[user_idx]
            slots.append(
                PadSlot(
                    pad_id=pad_id,
                    name=s_name or pad_label,
                    audio=s_audio,
                    sample_rate=s_rate,
                    category=s_cat,
                    color=pad_color,
                    level=pad_level,
                    pan=pad_pan,
                    tune=pad_tune,
                    decay=pad_decay,
                )
            )
        else:
            raise ValueError(
                f"Only user-sample kits are supported; pad {i + 1} [{pad_id}] has no imported sample."
            )

    base_addr = struct.unpack_from("<I", pcmt_body, 0)[0] if ntone > 0 else SAMPLE_MEM_BASE
    return KitData(
        machine=machine,
        name=kit_name,
        slots=slots,
        kit_body=kit_body,
        devid=data[0x20:0x2C],
        base_address=base_addr,
    )


def parse_kit_from_body(kit_body: bytes, machine: str = "TR-8S") -> KitData:
    """Construct a KitData directly from a 1312-byte KIT chunk dumped via SysEx."""
    if len(kit_body) < KIT_BODY_SIZE:
        kit_body = kit_body + bytes(KIT_BODY_SIZE - len(kit_body))
    kit_name = kit_body[:16].decode("ascii", errors="replace").rstrip(" \x00") or "DUMPED_KIT"
    pad_count = 6 if machine == "TR-6S" else 11
    pad_defs = TR6S_PADS if machine == "TR-6S" else TR8S_PADS
    colors = [min(int(c), 11) for c in kit_body[COLOR_OFS : COLOR_OFS + pad_count]]
    slots: List[PadSlot] = []
    for i in range(pad_count):
        pad_id, pad_label, default_rom_id, default_rom_name, default_color, default_cat = pad_defs[i]
        pad_ofs = INST_OFS + i * INST_STRIDE
        tid = struct.unpack_from("<H", kit_body, pad_ofs)[0]
        pad_color = colors[i] if i < len(colors) else default_color
        pad_level = int(kit_body[pad_ofs + 2]) if pad_ofs + 2 < len(kit_body) else 100
        pad_pan = int(kit_body[pad_ofs + 3]) if pad_ofs + 3 < len(kit_body) else 64
        pad_decay = int(kit_body[pad_ofs + 5]) if pad_ofs + 5 < len(kit_body) else 64
        raw_tune = int(kit_body[pad_ofs + 10]) if pad_ofs + 10 < len(kit_body) else 128
        pad_tune = max(-100, min(100, raw_tune - 128))

        raise ValueError(
            f"Only user-sample kits are supported; pad {i + 1} [{pad_id}] has no imported sample."
        )
    return KitData(machine=machine, name=kit_name, slots=slots, kit_body=kit_body)


def read_kit_file(path: str) -> KitData:
    """Read a .t8k or .t6k file (and its companion .txt if present) from disk."""
    if os.path.getsize(path) > MAX_KIT_FILE_BYTES:
        raise ValueError(f"Kit file exceeds the {MAX_KIT_FILE_BYTES // (1024 * 1024)} MB safety limit.")
    with open(path, "rb") as f:
        data = f.read()
    txt_path = os.path.splitext(path)[0] + ".txt"
    txt_content = None
    if os.path.isfile(txt_path):
        if os.path.getsize(txt_path) > 1024 * 1024:
            raise ValueError("Companion kit manifest exceeds the 1 MB safety limit.")
        with open(txt_path, "r", encoding="ascii", errors="replace") as tf:
            txt_content = tf.read()
    return read_kit_bytes(data, path_hint=path, companion_txt=txt_content)


def convert_kit_machine(
    kit: KitData,
    target_machine: str,
    allow_partial: bool = False,
) -> KitData:
    """Convert a KitData between TR-8S (11 pads, .t8k) and TR-6S (6 pads, .t6k).

    Maps shared instrument pads (BD, SD, LT, HC, CH, OH) by pad_id so user samples
    on shared slots carry over seamlessly.
    """
    target = "TR-6S" if "6" in target_machine.upper() else "TR-8S"
    if kit.machine == target:
        return kit
    empty_pads = [i + 1 for i, slot in enumerate(kit.slots[: kit.pad_count]) if not slot.is_user_sample]
    if len(kit.slots) < kit.pad_count:
        empty_pads.extend(range(len(kit.slots) + 1, kit.pad_count + 1))
    if empty_pads and not allow_partial:
        raise ValueError(
            f"Only user-sample kits are supported; pads {', '.join(str(i) for i in empty_pads)} have no imported sample."
        )

    target_defs = TR6S_PADS if target == "TR-6S" else TR8S_PADS
    by_id: Dict[str, PadSlot] = {s.pad_id: s for s in kit.slots}

    # If converting TR-8S -> TR-6S and a shared slot is empty on TR-8S while a non-shared slot has a sample,
    # also allow fallback mapping of extra user samples into remaining empty TR-6S slots.
    unmapped_samples = [
        s for s in kit.slots if s.is_user_sample and s.pad_id not in {p[0] for p in target_defs}
    ]

    new_slots: List[PadSlot] = []
    for pad_id, _, def_rom_id, def_rom_name, def_color, def_cat in target_defs:
        if pad_id in by_id:
            src = by_id[pad_id]
            new_slots.append(
                PadSlot(
                    pad_id=pad_id,
                    name=src.name,
                    audio=src.audio.copy() if src.audio is not None else None,
                    sample_rate=src.sample_rate,
                    category=src.category,
                    color=src.color,
                    level=src.level,
                    pan=src.pan,
                    tune=src.tune,
                    decay=src.decay,
                )
            )
        else:
            if allow_partial:
                new_slots.append(
                    PadSlot(
                        pad_id=pad_id,
                        color=def_color,
                        category=def_cat,
                    )
                )
                continue
            source = kit.slots[len(new_slots) % len(kit.slots)]
            new_slots.append(
                PadSlot(
                    pad_id=pad_id,
                    name=source.name,
                    audio=source.audio.copy() if source.audio is not None else None,
                    sample_rate=source.sample_rate,
                    category=source.category,
                    color=source.color,
                    level=source.level,
                    pan=source.pan,
                    tune=source.tune,
                    decay=source.decay,
                )
            )

    # Fill any empty slots on TR-6S with overflow user samples from MT/HT/RS/CC/RC if available
    if target == "TR-6S" and unmapped_samples:
        for slot in new_slots:
            if not slot.is_user_sample and unmapped_samples:
                extra = unmapped_samples.pop(0)
                slot.name = extra.name
                slot.audio = extra.audio.copy() if extra.audio is not None else None
                slot.sample_rate = extra.sample_rate
                slot.category = extra.category
                slot.color = extra.color
                slot.level = extra.level
                slot.pan = extra.pan
                slot.tune = extra.tune
                slot.decay = extra.decay

    return KitData(
        machine=target,
        name=kit.name,
        slots=new_slots,
        kit_body=None,  # Reset to clean target machine KIT template
        devid=kit.devid,
        base_address=kit.base_address,
    )
