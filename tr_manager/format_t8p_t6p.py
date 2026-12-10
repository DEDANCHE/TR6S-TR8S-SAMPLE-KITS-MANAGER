"""Binary reader, writer, converter, and validator for Roland TR-8S (.t8p) and TR-6S (.t6p) pattern files.

Uses the same little-endian CRC-32-protected chunked container architecture as .t8k / .t6k:
- File Header (0x40 = 64 bytes):
    0x00..0x03: 'T8P '
    0x04..0x07: 0 (uint32)
    0x08..0x0B: number of chunks (uint32)
    0x0C..0x0F: 0 (uint32)
    0x10..0x1F: 16 ASCII spaces (0x20)
    0x20..0x2B: 12-byte Device ID
    0x2C..0x37: 12 zero bytes
    0x38..0x3B: CRC-32 of all chunk headers concatenated
    0x3C..0x3F: CRC-32 of file header bytes 0x00..0x3B
- 4 Standard Chunks (each with a 32-byte header):
    1. 'NAME' (16 bytes): Pattern name (ASCII, space-padded)
    2. 'PTN ' (64 bytes): Pattern metadata (BPM x10, shuffle, kit index, variation count, step length)
    3. 'STEP' (variable): 8 variations (A..H) x pad_count x 32 steps (4 bytes per step)
    4. 'MOTN' (variable): 8 variations (A..H) x pad_count x 32 steps (3 motion values per step)
"""

from __future__ import annotations

import os
import struct
import zlib
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .io_utils import atomic_write_bytes, atomic_write_text

from .format_t8k_t6k import (
    DEFAULT_DEVID,
    TR6S_PADS,
    TR8S_PADS,
    build_chunk,
    format_ascii_name,
)

PTN_MAGIC = b"T8P "
PTN_META_SIZE = 64
VARIATION_IDS = ("A", "B", "C", "D", "E", "F", "G", "H")
MAX_STEPS_PER_VARIATION = 32
STEP_RECORD_SIZE = 4  # trigger_flags(u8), velocity(u8), sub_step(u8), probability(u8)
MAX_PATTERN_FILE_BYTES = 16 * 1024 * 1024


@dataclass
class PatternStep:
    """Single step in a TR-8S / TR-6S pattern track."""

    trigger: bool = False
    velocity: int = 100       # 1..127
    accent: bool = False
    flam: bool = False
    sub_step: int = 0         # 0 = none, 1 = 1/2, 2 = 1/3, 3 = 1/4
    probability: int = 100    # 0..100 %
    motion_tune: int = -1     # -1 = off, 0..127 = CC automation
    motion_decay: int = -1    # -1 = off, 0..127 = CC automation
    motion_ctrl: int = -1     # -1 = off, 0..127 = CC automation


@dataclass
class PatternVariation:
    """One variation (A..H) containing step sequences for each track."""

    variation_id: str = "A"
    length: int = 16
    tracks: Dict[str, List[PatternStep]] = field(default_factory=dict)


@dataclass
class PatternData:
    """Complete in-memory representation of a TR-8S (.t8p) or TR-6S (.t6p) pattern."""

    machine: str = "TR-8S"
    name: str = "USER PTN"
    bpm: float = 120.0
    shuffle: int = 0          # -50 .. +50
    kit_index: int = 0        # 0 .. 127
    variations: List[PatternVariation] = field(default_factory=list)
    devid: bytes = DEFAULT_DEVID

    def __post_init__(self) -> None:
        self.machine = "TR-6S" if "6" in self.machine.upper() else "TR-8S"
        pad_defs = TR6S_PADS if self.machine == "TR-6S" else TR8S_PADS
        pad_ids = [p[0] for p in pad_defs]
        if not self.variations:
            self.variations = [
                PatternVariation(
                    variation_id=vid,
                    length=16,
                    tracks={pid: [PatternStep() for _ in range(MAX_STEPS_PER_VARIATION)] for pid in pad_ids},
                )
                for vid in VARIATION_IDS
            ]
        else:
            for var in self.variations:
                for pid in pad_ids:
                    if pid not in var.tracks:
                        var.tracks[pid] = [PatternStep() for _ in range(MAX_STEPS_PER_VARIATION)]
                    elif len(var.tracks[pid]) < MAX_STEPS_PER_VARIATION:
                        var.tracks[pid].extend(
                            PatternStep() for _ in range(MAX_STEPS_PER_VARIATION - len(var.tracks[pid]))
                        )

    @property
    def pad_count(self) -> int:
        return 6 if self.machine == "TR-6S" else 11

    @property
    def extension(self) -> str:
        return ".t6p" if self.machine == "TR-6S" else ".t8p"

    @property
    def active_step_count(self) -> int:
        total = 0
        pad_ids = [p[0] for p in (TR6S_PADS if self.machine == "TR-6S" else TR8S_PADS)]
        for var in self.variations:
            for pid in pad_ids:
                steps = var.tracks.get(pid, [])
                total += sum(1 for s in steps[: var.length] if s.trigger)
        return total


def serialize_pattern(pattern: PatternData) -> Tuple[bytes, str]:
    """Serialize a PatternData object into (binary .t8p/.t6p bytes, companion .txt summary)."""
    pad_defs = TR6S_PADS if pattern.machine == "TR-6S" else TR8S_PADS
    pad_ids = [p[0] for p in pad_defs]
    pad_count = len(pad_ids)
    num_vars = len(VARIATION_IDS)

    name_bytes = format_ascii_name(pattern.name, 16, uppercase=False)

    # 64-byte PTN metadata chunk
    ptn_buf = bytearray(PTN_META_SIZE)
    ptn_buf[0:16] = name_bytes
    bpm_x10 = max(200, min(3000, int(round(pattern.bpm * 10.0))))
    shuffle_u8 = max(0, min(100, int(pattern.shuffle) + 50))
    kit_idx = max(0, min(127, int(pattern.kit_index)))
    machine_flag = 6 if pattern.machine == "TR-6S" else 8
    struct.pack_into("<HBBBB", ptn_buf, 16, bpm_x10, shuffle_u8, kit_idx, num_vars, machine_flag)
    for v_idx in range(num_vars):
        v_len = pattern.variations[v_idx].length if v_idx < len(pattern.variations) else 16
        ptn_buf[24 + v_idx] = max(1, min(MAX_STEPS_PER_VARIATION, int(v_len)))

    # STEP chunk: num_vars * pad_count * MAX_STEPS_PER_VARIATION * 4 bytes
    # MOTN chunk: num_vars * pad_count * MAX_STEPS_PER_VARIATION * 3 signed int8 bytes (-1 = off, 0..127)
    step_buf = bytearray(num_vars * pad_count * MAX_STEPS_PER_VARIATION * STEP_RECORD_SIZE)
    motn_buf = bytearray(num_vars * pad_count * MAX_STEPS_PER_VARIATION * 3)
    pos = 0
    m_pos = 0
    for v_idx in range(num_vars):
        var = pattern.variations[v_idx] if v_idx < len(pattern.variations) else PatternVariation(VARIATION_IDS[v_idx])
        for pid in pad_ids:
            steps = var.tracks.get(pid, [])
            for s_idx in range(MAX_STEPS_PER_VARIATION):
                step = steps[s_idx] if s_idx < len(steps) else PatternStep()
                flags = (
                    (0x01 if step.trigger else 0)
                    | (0x02 if step.accent else 0)
                    | (0x04 if step.flam else 0)
                )
                vel = max(0, min(127, int(step.velocity)))
                sub = max(0, min(3, int(step.sub_step)))
                prob = max(0, min(100, int(step.probability)))
                step_buf[pos] = flags
                step_buf[pos + 1] = vel
                step_buf[pos + 2] = sub
                step_buf[pos + 3] = prob
                pos += STEP_RECORD_SIZE

                mt = max(-1, min(127, int(step.motion_tune)))
                md = max(-1, min(127, int(step.motion_decay)))
                mc = max(-1, min(127, int(step.motion_ctrl)))
                struct.pack_into("<3b", motn_buf, m_pos, mt, md, mc)
                m_pos += 3

    chunks = [
        build_chunk(b"NAME", 1, 16, name_bytes),
        build_chunk(b"PTN ", 1, PTN_META_SIZE, bytes(ptn_buf)),
        build_chunk(b"STEP", num_vars * pad_count, MAX_STEPS_PER_VARIATION * STEP_RECORD_SIZE, bytes(step_buf)),
        build_chunk(b"MOTN", num_vars * pad_count, MAX_STEPS_PER_VARIATION * 3, bytes(motn_buf)),
    ]

    devid_12 = (pattern.devid or DEFAULT_DEVID)[:12].ljust(12, b"\x00")
    file_head_56 = PTN_MAGIC + struct.pack("<3I", 0, len(chunks), 0) + (b" " * 16) + devid_12 + bytes(12)
    chunks_crc = zlib.crc32(b"".join(h for h, _ in chunks)) & 0xFFFFFFFF
    file_head_60 = file_head_56 + struct.pack("<I", chunks_crc)
    file_head_crc = zlib.crc32(file_head_60) & 0xFFFFFFFF
    file_header = file_head_60 + struct.pack("<I", file_head_crc)

    binary = bytearray(file_header)
    for h, b in chunks:
        binary.extend(h)
        binary.extend(b)

    txt_lines = [
        "; Pattern List  Version 1.00",
        "",
        "[PATTERN]",
        f'NAME = "{name_bytes.decode("ascii", errors="replace")}"',
        f"MACHINE = {pattern.machine}",
        f"BPM = {pattern.bpm:.1f}",
        f"SHUFFLE = {pattern.shuffle:+d}",
        f"KIT = {pattern.kit_index + 1}",
        f"ACTIVE_TRIGGERS = {pattern.active_step_count}",
    ]
    return bytes(binary), "\r\n".join(txt_lines) + "\r\n"


def read_pattern_bytes(data: bytes, path_hint: str = "") -> PatternData:
    """Parse a .t8p or .t6p binary buffer into a PatternData instance, verifying all CRC-32 checksums."""
    if len(data) > MAX_PATTERN_FILE_BYTES:
        raise ValueError(f"Pattern file exceeds the {MAX_PATTERN_FILE_BYTES // (1024 * 1024)} MB safety limit.")
    if len(data) < 0x40 or data[:4] != PTN_MAGIC:
        raise ValueError("Not a valid Roland TR-8S (.t8p) or TR-6S (.t6p) pattern file (missing 'T8P ' header).")

    expected_header_crc = struct.unpack_from("<I", data, 0x3C)[0]
    actual_header_crc = zlib.crc32(data[:0x3C]) & 0xFFFFFFFF
    if expected_header_crc != actual_header_crc:
        raise ValueError(
            f"Pattern header CRC-32 mismatch: expected 0x{expected_header_crc:08X}, got 0x{actual_header_crc:08X}"
        )

    num_chunks = struct.unpack_from("<I", data, 0x08)[0]
    chunks: Dict[bytes, Tuple[int, bytes]] = {}
    pos = 0x40

    for _ in range(num_chunks):
        if pos + 32 > len(data):
            raise ValueError("Unexpected end of pattern file while reading chunk headers.")
        tag = data[pos : pos + 4]
        body_size, _, item_count, _, body_crc, header_crc = struct.unpack_from("<6I", data, pos + 8)
        calc_hcrc = zlib.crc32(data[pos : pos + 28]) & 0xFFFFFFFF
        if header_crc != calc_hcrc:
            raise ValueError(f"Pattern chunk {tag!r} header CRC-32 mismatch.")
        body = data[pos + 32 : pos + 32 + body_size]
        if len(body) != body_size:
            raise ValueError(f"Pattern chunk {tag!r} truncated.")
        if body_crc != 0 and (zlib.crc32(body) & 0xFFFFFFFF) != body_crc:
            raise ValueError(f"Pattern chunk {tag!r} body CRC-32 mismatch.")
        chunks[tag] = (item_count, body)
        pos += 32 + body_size

    for req in (b"NAME", b"PTN ", b"STEP"):
        if req not in chunks:
            raise ValueError(f"Missing required chunk {req!r} in pattern file.")

    ptn_name = chunks[b"NAME"][1].decode("ascii", errors="replace").rstrip(" \x00")
    ptn_meta = chunks[b"PTN "][1]
    step_body = chunks[b"STEP"][1]
    motn_body = chunks[b"MOTN"][1] if b"MOTN" in chunks else b""
    if len(ptn_meta) < PTN_META_SIZE:
        raise ValueError("PTN chunk body too short.")

    bpm_x10, shuffle_u8, kit_idx, num_vars, machine_flag = struct.unpack_from("<HBBBB", ptn_meta, 16)
    ext = os.path.splitext(path_hint)[1].lower()
    if ext == ".t6p":
        machine = "TR-6S"
    elif ext == ".t8p":
        machine = "TR-8S"
    else:
        machine = "TR-6S" if machine_flag == 6 else "TR-8S"

    pad_defs = TR6S_PADS if machine == "TR-6S" else TR8S_PADS
    pad_ids = [p[0] for p in pad_defs]
    pad_count = len(pad_ids)

    variations: List[PatternVariation] = []
    s_pos = 0
    m_pos = 0
    for v_idx in range(min(num_vars, len(VARIATION_IDS))):
        v_len = max(1, min(MAX_STEPS_PER_VARIATION, int(ptn_meta[24 + v_idx])))
        tracks: Dict[str, List[PatternStep]] = {}
        for pid in pad_ids:
            t_steps: List[PatternStep] = []
            for _ in range(MAX_STEPS_PER_VARIATION):
                mt, md, mc = (-1, -1, -1)
                if m_pos + 3 <= len(motn_body):
                    mt, md, mc = struct.unpack_from("<3b", motn_body, m_pos)
                    m_pos += 3
                if s_pos + STEP_RECORD_SIZE <= len(step_body):
                    flags = step_body[s_pos]
                    vel = step_body[s_pos + 1]
                    sub = step_body[s_pos + 2]
                    prob = step_body[s_pos + 3]
                    t_steps.append(
                        PatternStep(
                            trigger=bool(flags & 0x01),
                            velocity=vel,
                            accent=bool(flags & 0x02),
                            flam=bool(flags & 0x04),
                            sub_step=sub,
                            probability=prob,
                            motion_tune=mt,
                            motion_decay=md,
                            motion_ctrl=mc,
                        )
                    )
                    s_pos += STEP_RECORD_SIZE
                else:
                    t_steps.append(PatternStep(motion_tune=mt, motion_decay=md, motion_ctrl=mc))
            tracks[pid] = t_steps
        variations.append(PatternVariation(variation_id=VARIATION_IDS[v_idx], length=v_len, tracks=tracks))

    return PatternData(
        machine=machine,
        name=ptn_name or "USER PTN",
        bpm=bpm_x10 / 10.0,
        shuffle=int(shuffle_u8) - 50,
        kit_index=kit_idx,
        variations=variations,
        devid=data[0x20:0x2C],
    )


def write_pattern_file(path: str, pattern: PatternData, write_companion_txt: bool = True) -> Tuple[str, Optional[str]]:
    """Write a .t8p or .t6p pattern file (and optional companion .txt) to disk."""
    binary_data, txt_content = serialize_pattern(pattern)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    p_path = atomic_write_bytes(path, binary_data)

    txt_path = None
    if write_companion_txt:
        txt_path = os.path.splitext(path)[0] + ".txt"
        atomic_write_text(txt_path, txt_content, encoding="ascii", newline="")

    return p_path, txt_path


def read_pattern_file(path: str) -> PatternData:
    """Read a .t8p or .t6p pattern file from disk."""
    if os.path.getsize(path) > MAX_PATTERN_FILE_BYTES:
        raise ValueError(f"Pattern file exceeds the {MAX_PATTERN_FILE_BYTES // (1024 * 1024)} MB safety limit.")
    with open(path, "rb") as f:
        data = f.read()
    return read_pattern_bytes(data, path_hint=path)


def convert_pattern_machine(pattern: PatternData, target_machine: str) -> PatternData:
    """Convert a PatternData between TR-8S (11 tracks, .t8p) and TR-6S (6 tracks, .t6p)."""
    target = "TR-6S" if "6" in target_machine.upper() else "TR-8S"
    if pattern.machine == target:
        return pattern

    target_ids = [p[0] for p in (TR6S_PADS if target == "TR-6S" else TR8S_PADS)]
    new_vars: List[PatternVariation] = []
    for var in pattern.variations:
        new_tracks: Dict[str, List[PatternStep]] = {}
        for pid in target_ids:
            src_steps = var.tracks.get(pid)
            if src_steps:
                new_tracks[pid] = [
                    PatternStep(
                        trigger=s.trigger,
                        velocity=s.velocity,
                        accent=s.accent,
                        flam=s.flam,
                        sub_step=s.sub_step,
                        probability=s.probability,
                        motion_tune=s.motion_tune,
                        motion_decay=s.motion_decay,
                        motion_ctrl=s.motion_ctrl,
                    )
                    for s in src_steps[:MAX_STEPS_PER_VARIATION]
                ]
            else:
                new_tracks[pid] = [PatternStep() for _ in range(MAX_STEPS_PER_VARIATION)]
        new_vars.append(PatternVariation(variation_id=var.variation_id, length=var.length, tracks=new_tracks))

    return PatternData(
        machine=target,
        name=pattern.name,
        bpm=pattern.bpm,
        shuffle=pattern.shuffle,
        kit_index=pattern.kit_index,
        variations=new_vars,
        devid=pattern.devid,
    )


def euclidean_rhythm(pulses: int, steps: int, rotation: int = 0) -> List[bool]:
    """Generate a Euclidean rhythm boolean mask of `steps` length with `pulses` hits."""
    steps = max(1, int(steps))
    pulses = max(0, min(steps, int(pulses)))
    if pulses == 0:
        return [False] * steps
    pattern = [((i * pulses) % steps) < pulses for i in range(steps)]
    rot = rotation % steps
    return pattern[-rot:] + pattern[:-rot] if rot else pattern


def populate_euclidean_groove(pattern: PatternData, var_idx: int = 0) -> None:
    """Populate a variation with a balanced Euclidean groove across core drum tracks."""
    if not (0 <= var_idx < len(pattern.variations)):
        return
    var = pattern.variations[var_idx]
    n = max(4, min(MAX_STEPS_PER_VARIATION, var.length))
    presets = {
        "BD": (4, 0, True),
        "SD": (2, 4, False),
        "CH": (8, 0, False),
        "OH": (2, 2, False),
        "HC": (2, 4, False),
        "LT": (3, 1, False),
    }
    for pid, (pulses, rot, accent_downbeat) in presets.items():
        if pid not in var.tracks:
            continue
        mask = euclidean_rhythm(pulses, n, rot)
        for i in range(n):
            var.tracks[pid][i].trigger = mask[i]
            var.tracks[pid][i].accent = bool(mask[i] and accent_downbeat and i == 0)
            var.tracks[pid][i].velocity = 118 if var.tracks[pid][i].accent else 96


def generate_fill_variation(pattern: PatternData, target_var_idx: int = 6) -> None:
    """Copy variation A into `target_var_idx` (e.g. G/H) and add a snare/tom fill on the last 4 steps."""
    if not (0 <= target_var_idx < len(pattern.variations)) or not pattern.variations:
        return
    src = pattern.variations[0]
    dst = pattern.variations[target_var_idx]
    dst.length = src.length
    n = dst.length
    for pid, steps in src.tracks.items():
        if pid in dst.tracks:
            for i in range(MAX_STEPS_PER_VARIATION):
                s = steps[i]
                dst.tracks[pid][i] = PatternStep(
                    trigger=s.trigger,
                    velocity=s.velocity,
                    accent=s.accent,
                    flam=s.flam,
                    sub_step=s.sub_step,
                    probability=s.probability,
                )
    fill_start = max(0, n - 4)
    if "SD" in dst.tracks:
        for i in range(fill_start, n):
            dst.tracks["SD"][i].trigger = True
            dst.tracks["SD"][i].velocity = 85 + (i - fill_start) * 10
            dst.tracks["SD"][i].flam = (i == n - 1)
    if "LT" in dst.tracks and n >= 4:
        dst.tracks["LT"][fill_start + 1].trigger = True
        dst.tracks["LT"][fill_start + 2].trigger = True
