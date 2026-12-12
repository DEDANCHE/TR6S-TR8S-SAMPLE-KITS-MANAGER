"""Cross-platform audio I/O, DSP processing chain, and real-time preview player.

Supports:
- Reading WAV (8/16/24/32-bit PCM, 32/64-bit IEEE float, WAVE_FORMAT_EXTENSIBLE),
  AIFF/AIFC (8/16/24/32-bit big/little endian), and FLAC (via soundfile or ffmpeg).
- Writing 16-bit 44.1 kHz WAV files for SD card export and preview.
- Non-destructive sample processing chain for TR-8S / TR-6S pads:
  Trim -> Mono -> HPF/LPF (4th-order Butterworth) -> Normalize -> Gain ->
  Fit-to-1-Block (128 KB) -> S-curve Fade In/Out -> 3ms De-click -> 44.1 kHz PCM16.
- Cross-platform non-blocking audio preview on Windows (winsound), macOS (afplay), and Linux (paplay/aplay).
"""

from __future__ import annotations

import atexit
import io
import math
import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from typing import Optional, Tuple

from .io_utils import atomic_write_bytes

import numpy as np

try:
    from scipy import signal as sp_signal
except ImportError:
    sp_signal = None

try:
    import soundfile as sf
except ImportError:
    sf = None

from .format_t8k_t6k import BLOCK_SIZE

SUPPORTED_AUDIO_EXTENSIONS = (
    ".wav",
    ".aif",
    ".aiff",
    ".flac",
    ".mp3",
    ".ogg",
    ".opus",
    ".m4a",
    ".aac",
    ".wma",
)
STANDARD_RATE = 44100
FRAMES_PER_BLOCK_MONO = BLOCK_SIZE // 2  # 65,536 int16 samples per 128 KB block


@dataclass
class SampleEditParams:
    """Non-destructive editing parameters for a pad sample."""
    trim_start: float = 0.0       # 0.0 .. 1.0 fraction of original audio
    trim_end: float = 1.0         # 0.0 .. 1.0 fraction of original audio
    fade_in_ms: float = 0.0       # 0 .. 500 ms S-curve fade-in
    fade_out_ms: float = 0.0      # 0 .. 2000 ms S-curve fade-out
    hpf_hz: float = 0.0           # High-pass cutoff Hz (0 = off, 20..2000 Hz)
    lpf_hz: float = 20000.0       # Low-pass cutoff Hz (20000 = off, 200..20000 Hz)
    gain_db: float = 0.0          # -12.0 .. +12.0 dB
    normalize: bool = False       # Peak normalize to 0 dBFS
    mono: bool = False            # Convert stereo to mono (halves memory blocks)
    fit_one_block: bool = False   # Fit into 1 hardware block (128 KB) with 30 ms fade-out
    pitch_semitones: float = 0.0  # -12.0 .. +12.0 semitones
    reverse: bool = False         # Reverse playback

    def is_identity(self) -> bool:
        return (
            self.trim_start <= 0.0
            and self.trim_end >= 1.0
            and self.fade_in_ms <= 0.0
            and self.fade_out_ms <= 0.0
            and self.hpf_hz <= 20.0
            and self.lpf_hz >= 19999.0
            and abs(self.gain_db) < 1e-4
            and not self.normalize
            and not self.mono
            and not self.fit_one_block
            and abs(self.pitch_semitones) < 1e-3
            and not self.reverse
        )

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "SampleEditParams":
        valid = {k: v for k, v in (d or {}).items() if k in cls.__dataclass_fields__}
        return cls(**valid)


def _unpack_24bit_le(raw: bytes) -> np.ndarray:
    """Convert packed 24-bit signed little-endian bytes to float32 in [-1.0, 1.0]."""
    n = len(raw) // 3
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    b = np.frombuffer(raw[: n * 3], dtype=np.uint8).reshape(n, 3)
    vals = (
        b[:, 0].astype(np.int32)
        | (b[:, 1].astype(np.int32) << 8)
        | (b[:, 2].astype(np.int8).astype(np.int32) << 16)
    )
    return (vals / 8388608.0).astype(np.float32)


def _unpack_24bit_be(raw: bytes) -> np.ndarray:
    """Convert packed 24-bit signed big-endian bytes to float32 in [-1.0, 1.0]."""
    n = len(raw) // 3
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    b = np.frombuffer(raw[: n * 3], dtype=np.uint8).reshape(n, 3)
    vals = (
        (b[:, 0].astype(np.int8).astype(np.int32) << 16)
        | (b[:, 1].astype(np.int32) << 8)
        | b[:, 2].astype(np.int32)
    )
    return (vals / 8388608.0).astype(np.float32)


def _read_wav_native(path: str) -> Tuple[np.ndarray, int]:
    """Pure-Python + NumPy WAV reader supporting 8/16/24/32-bit int and 32/64-bit float."""
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 12 or data[:4] not in (b"RIFF", b"RF64") or data[8:12] != b"WAVE":
        raise ValueError(f"Not a valid WAV file: {path}")

    pos = 12
    fmt_tag = 1
    channels = 1
    sample_rate = 44100
    bits_per_sample = 16
    pcm_bytes = b""
    found_fmt = False
    found_data = False

    while pos + 8 <= len(data):
        chunk_id = data[pos : pos + 4]
        chunk_size = struct.unpack_from("<I", data, pos + 4)[0]
        body_start = pos + 8
        body_end = min(len(data), body_start + chunk_size)

        if chunk_id == b"fmt " and chunk_size >= 16:
            fmt_tag, channels, sample_rate, _, _, bits_per_sample = struct.unpack_from(
                "<HHIIHH", data, body_start
            )
            if fmt_tag == 0xFFFE and chunk_size >= 40:
                # WAVE_FORMAT_EXTENSIBLE: subformat code is in first 2 bytes of SubFormat GUID at +24
                fmt_tag = struct.unpack_from("<H", data, body_start + 24)[0]
            found_fmt = True
        elif chunk_id == b"data":
            pcm_bytes = data[body_start:body_end]
            found_data = True

        if found_fmt and found_data:
            break

        pos = body_start + chunk_size + (chunk_size & 1)

    if not pcm_bytes:
        raise ValueError(f"No audio data chunk found in WAV file: {path}")

    channels = max(1, int(channels))
    if fmt_tag == 1:  # Integer PCM
        if bits_per_sample == 8:
            arr = (np.frombuffer(pcm_bytes, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        elif bits_per_sample == 16:
            n = len(pcm_bytes) // 2
            arr = np.frombuffer(pcm_bytes[: n * 2], dtype="<i2").astype(np.float32) / 32768.0
        elif bits_per_sample == 24:
            arr = _unpack_24bit_le(pcm_bytes)
        elif bits_per_sample == 32:
            n = len(pcm_bytes) // 4
            arr = np.frombuffer(pcm_bytes[: n * 4], dtype="<i4").astype(np.float32) / 2147483648.0
        else:
            raise ValueError(f"Unsupported WAV bit depth: {bits_per_sample}")
    elif fmt_tag == 3:  # IEEE Float
        if bits_per_sample == 32:
            n = len(pcm_bytes) // 4
            arr = np.frombuffer(pcm_bytes[: n * 4], dtype="<f4").astype(np.float32)
        elif bits_per_sample == 64:
            n = len(pcm_bytes) // 8
            arr = np.frombuffer(pcm_bytes[: n * 8], dtype="<f8").astype(np.float32)
        else:
            raise ValueError(f"Unsupported float WAV bit depth: {bits_per_sample}")
    else:
        raise ValueError(f"Unsupported WAV format tag: 0x{fmt_tag:04X}")

    frames = len(arr) // channels
    arr = arr[: frames * channels].reshape(frames, channels)
    if channels > 2:
        arr = arr[:, :2]
    return np.clip(arr, -1.0, 1.0), int(sample_rate)


def _decode_ieee_extended_80(b: bytes) -> int:
    """Decode 80-bit IEEE 754 extended precision float used in AIFF COMM headers."""
    if len(b) < 10:
        return 44100
    expon = ((b[0] & 0x7F) << 8) | b[1]
    hi = struct.unpack_from(">I", b, 2)[0]
    lo = struct.unpack_from(">I", b, 6)[0]
    if expon == 0 and hi == 0 and lo == 0:
        return 44100
    f = (hi * (2.0 ** 32) + lo) * (2.0 ** (expon - 16383 - 63))
    return max(1000, int(round(f)))


def _read_aiff_native(path: str) -> Tuple[np.ndarray, int]:
    """Pure-Python + NumPy AIFF / AIFC reader."""
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 12 or data[:4] != b"FORM" or data[8:12] not in (b"AIFF", b"AIFC"):
        raise ValueError(f"Not a valid AIFF/AIFC file: {path}")

    is_aifc = data[8:12] == b"AIFC"
    pos = 12
    channels = 1
    num_frames = 0
    sample_rate = 44100
    bits_per_sample = 16
    little_endian = False
    float32_fmt = False
    ssnd_bytes = b""

    while pos + 8 <= len(data):
        chunk_id = data[pos : pos + 4]
        chunk_size = struct.unpack_from(">I", data, pos + 4)[0]
        body_start = pos + 8
        body_end = min(len(data), body_start + chunk_size)

        if chunk_id == b"COMM" and chunk_size >= 18:
            channels, num_frames, bits_per_sample = struct.unpack_from(">hIh", data, body_start)
            sample_rate = _decode_ieee_extended_80(data[body_start + 8 : body_start + 18])
            if is_aifc and chunk_size >= 22:
                comp_type = data[body_start + 18 : body_start + 22]
                if comp_type == b"sowt":
                    little_endian = True
                elif comp_type in (b"fl32", b"FL32"):
                    float32_fmt = True
                elif comp_type not in (b"NONE", b"twos"):
                    raise ValueError(f"Unsupported AIFC compression: {comp_type!r}")
        elif chunk_id == b"SSND" and chunk_size >= 8:
            offset = struct.unpack_from(">I", data, body_start)[0]
            ssnd_bytes = data[body_start + 8 + offset : body_end]

        pos = body_start + chunk_size + (chunk_size & 1)

    if not ssnd_bytes:
        raise ValueError(f"No SSND audio data found in AIFF file: {path}")

    channels = max(1, int(channels))
    if float32_fmt:
        n = len(ssnd_bytes) // 4
        arr = np.frombuffer(ssnd_bytes[: n * 4], dtype=">f4").astype(np.float32)
    elif bits_per_sample == 8:
        arr = np.frombuffer(ssnd_bytes, dtype=np.int8).astype(np.float32) / 128.0
    elif bits_per_sample == 16:
        n = len(ssnd_bytes) // 2
        dt = "<i2" if little_endian else ">i2"
        arr = np.frombuffer(ssnd_bytes[: n * 2], dtype=dt).astype(np.float32) / 32768.0
    elif bits_per_sample == 24:
        arr = _unpack_24bit_le(ssnd_bytes) if little_endian else _unpack_24bit_be(ssnd_bytes)
    elif bits_per_sample == 32:
        n = len(ssnd_bytes) // 4
        dt = "<i4" if little_endian else ">i4"
        arr = np.frombuffer(ssnd_bytes[: n * 4], dtype=dt).astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"Unsupported AIFF bit depth: {bits_per_sample}")

    frames = len(arr) // channels
    if num_frames > 0:
        frames = min(frames, int(num_frames))
    arr = arr[: frames * channels].reshape(frames, channels)
    if channels > 2:
        arr = arr[:, :2]
    return np.clip(arr, -1.0, 1.0), int(sample_rate)


def load_audio_file(path: str, target_rate: int = STANDARD_RATE) -> Tuple[np.ndarray, int]:
    """Load WAV, AIFF, FLAC, or MP3 audio and return (float32 array (frames, channels), sample_rate).

    Resamples automatically to `target_rate` (default 44100 Hz) if the source sample rate differs.
    """
    ext = os.path.splitext(path)[1].lower()
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Audio file not found: {path}")
    if ext not in SUPPORTED_AUDIO_EXTENSIONS:
        raise ValueError(
            f"Unsupported audio format '{ext or '(none)'}'; "
            "use WAV, AIFF/AIF, FLAC, MP3, OGG/Opus, M4A/AAC or WMA."
        )
    if target_rate not in (0, STANDARD_RATE):
        raise ValueError(
            f"Unsupported target sample rate {target_rate}; use 44100 Hz."
        )
    arr: Optional[np.ndarray] = None
    sr: int = STANDARD_RATE

    if sf is not None:
        try:
            data, sr = sf.read(path, dtype="float32", always_2d=True)
            arr = data[:, :2]
        except Exception:
            arr = None

    if arr is None:
        if ext == ".wav":
            arr, sr = _read_wav_native(path)
        elif ext in (".aif", ".aiff"):
            arr, sr = _read_aiff_native(path)
        else:
            # Fallback to ffmpeg if available for FLAC or exotic formats
            ffmpeg_bin = None
            bundled_names = (
                "ffmpeg.exe",
                "ffmpeg",
            )
            candidates = []
            meipass = getattr(sys, "_MEIPASS", None)
            if meipass:
                candidates.extend(
                    os.path.join(meipass, name) for name in bundled_names
                )
            candidates.extend(
                (
                    os.path.join(os.path.dirname(sys.executable), name)
                    for name in bundled_names
                )
            )
            for candidate in candidates:
                if os.path.isfile(candidate):
                    ffmpeg_bin = candidate
                    break
            if ffmpeg_bin is None:
                ffmpeg_bin = shutil.which("ffmpeg")
            if ffmpeg_bin:
                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                    tmp_path = tmp.name
                try:
                    ffmpeg_args = [ffmpeg_bin, "-y", "-i", path]
                    if target_rate:
                        ffmpeg_args.extend(["-ar", str(target_rate)])
                    ffmpeg_args.append(tmp_path)
                    subprocess.run(
                        ffmpeg_args,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=True,
                        timeout=120,
                    )
                    arr, sr = _read_wav_native(tmp_path)
                except subprocess.TimeoutExpired as exc:
                    raise ValueError(
                        f"Timed out decoding '{os.path.basename(path)}' with ffmpeg."
                    ) from exc
                except subprocess.CalledProcessError as exc:
                    raise ValueError(
                        f"ffmpeg could not decode '{os.path.basename(path)}'."
                    ) from exc
                finally:
                    if os.path.exists(tmp_path):
                        os.remove(tmp_path)
            else:
                raise ValueError(
                    f"Cannot decode '{os.path.basename(path)}': install 'soundfile' or 'ffmpeg' for FLAC/MP3 support."
                )

    if arr is None or arr.shape[0] == 0:
        raise ValueError(f"Audio file contains no samples: {path}")
    if arr.ndim == 1:
        arr = arr[:, np.newaxis]
    if arr.shape[1] < 1:
        raise ValueError(f"Audio file has no channels: {path}")
    if arr.shape[1] > 2:
        arr = arr[:, :2]
    arr = np.nan_to_num(arr, nan=0.0, posinf=1.0, neginf=-1.0)
    arr = np.clip(arr, -1.0, 1.0).astype(np.float32)
    if sr <= 0:
        raise ValueError(f"Invalid sample rate in audio file: {path}")
    if target_rate and sr != target_rate and arr.shape[0] > 0:
        arr = resample_audio(arr, sr, target_rate)
        sr = target_rate

    return np.ascontiguousarray(arr, dtype=np.float32), sr


def get_audio_duration(path: str) -> float:
    """Fast header check for audio file duration in seconds."""
    if sf is not None:
        try:
            return float(sf.info(path).duration)
        except Exception:
            pass
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".wav":
            with open(path, "rb") as f:
                riff_head = f.read(12)
                if len(riff_head) == 12 and riff_head[:4] in (b"RIFF", b"RF64") and riff_head[8:12] == b"WAVE":
                    byte_rate = 0
                    while True:
                        ch_hdr = f.read(8)
                        if len(ch_hdr) < 8:
                            break
                        cid = ch_hdr[:4]
                        csz = struct.unpack_from("<I", ch_hdr, 4)[0]
                        if cid == b"fmt " and csz >= 16:
                            fmt_bytes = f.read(16)
                            if len(fmt_bytes) == 16:
                                byte_rate = struct.unpack_from("<I", fmt_bytes, 8)[0]
                            f.seek(csz - len(fmt_bytes) + (csz & 1), io.SEEK_CUR)
                        elif cid == b"data" and byte_rate > 0:
                            return csz / float(byte_rate)
                        else:
                            f.seek(csz + (csz & 1), io.SEEK_CUR)
        arr, sr = load_audio_file(path, target_rate=0)
        return arr.shape[0] / float(sr) if sr > 0 else 0.0
    except Exception:
        return 0.0


def resample_audio(audio: np.ndarray, orig_sr: int, target_sr: int) -> np.ndarray:
    """Resample float32 audio (frames, channels) from orig_sr to target_sr."""
    if orig_sr <= 0 or target_sr <= 0:
        raise ValueError(
            f"Invalid resampling range: {orig_sr} Hz -> {target_sr} Hz"
        )
    if orig_sr == target_sr or audio.shape[0] == 0:
        return audio
    if sp_signal is not None:
        g = math.gcd(int(orig_sr), int(target_sr))
        up = int(target_sr) // g
        down = int(orig_sr) // g
        out = sp_signal.resample_poly(audio, up, down, axis=0)
        return np.clip(out, -1.0, 1.0).astype(np.float32)

    # Pure-NumPy linear interpolation fallback
    n_in = audio.shape[0]
    n_out = max(1, int(round(n_in * float(target_sr) / float(orig_sr))))
    x_old = np.linspace(0.0, 1.0, n_in, endpoint=False)
    x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
    ch = audio.shape[1]
    out = np.empty((n_out, ch), dtype=np.float32)
    for c in range(ch):
        out[:, c] = np.interp(x_new, x_old, audio[:, c])
    return np.clip(out, -1.0, 1.0)


def pitch_shift_audio(audio: np.ndarray, semitones: float) -> np.ndarray:
    """Pitch shift float32 audio (frames, channels) by semitones using authentic hardware varispeed interpolation."""
    if abs(semitones) < 1e-3 or audio.shape[0] == 0:
        return audio
    ratio = 2.0 ** (float(semitones) / 12.0)
    n_in = audio.shape[0]
    n_out = max(1, int(round(n_in / ratio)))
    x_old = np.linspace(0.0, 1.0, n_in, endpoint=False)
    x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
    ch = audio.shape[1] if audio.ndim > 1 else 1
    arr = audio if audio.ndim > 1 else audio[:, np.newaxis]
    out = np.empty((n_out, ch), dtype=np.float32)
    for c in range(ch):
        out[:, c] = np.interp(x_new, x_old, arr[:, c])
    out = np.clip(out, -1.0, 1.0)
    return out if audio.ndim > 1 else out[:, 0]


def reverse_audio(audio: np.ndarray) -> np.ndarray:
    """Reverse audio along frame axis."""
    return audio[::-1].copy() if audio.shape[0] > 0 else audio


def apply_butterworth_filter(audio: np.ndarray, sr: int, cutoff_hz: float, btype: str) -> np.ndarray:
    """Apply a 4th-order Butterworth highpass or lowpass filter."""
    if audio.shape[0] < 16:
        return audio
    nyq = 0.5 * sr
    norm_cutoff = max(0.001, min(0.99, cutoff_hz / nyq))
    if sp_signal is not None:
        sos = sp_signal.butter(4, norm_cutoff, btype=btype, output="sos")
        filtered = sp_signal.sosfilt(sos, audio, axis=0)
        return filtered.astype(np.float32)
    return audio


def trim_silence_bounds(audio: np.ndarray, threshold_db: float = -50.0) -> Tuple[float, float]:
    """Return normalized (trim_start, trim_end) fractions stripping leading/trailing silence."""
    if audio.shape[0] == 0:
        return 0.0, 1.0
    thresh = 10.0 ** (threshold_db / 20.0)
    env = np.max(np.abs(audio), axis=1)
    active = np.flatnonzero(env > thresh)
    if active.size == 0:
        return 0.0, 1.0
    n = float(audio.shape[0])
    start_frac = max(0.0, (int(active[0]) - 64) / n)
    end_frac = min(1.0, (int(active[-1]) + 64) / n)
    if end_frac <= start_frac:
        return 0.0, 1.0
    return start_frac, end_frac


def _s_curve(length: int) -> np.ndarray:
    """Raised-cosine S-curve from 0.0 to 1.0."""
    if length <= 0:
        return np.zeros(0, dtype=np.float32)
    t = np.linspace(0.0, math.pi, length, dtype=np.float32)
    return 0.5 * (1.0 - np.cos(t))


def process_sample_audio(
    source_audio: np.ndarray,
    source_sr: int,
    params: SampleEditParams,
) -> Tuple[np.ndarray, int]:
    """Run the full non-destructive TR-8S/TR-6S DSP chain and return (int16 array (frames, ch), output_sr).

    Processing steps:
    1. Start / End trim
    2. Stereo-to-Mono downmix (if params.mono)
    3. 4th-order Butterworth HPF & LPF
    4. Peak Normalization (if params.normalize) & Gain (dB)
    5. Fit to 1 Block (truncates to 65,536 frames at output rate with 30 ms S-curve fade-out)
    6. User S-curve Fade-In & Fade-Out
    7. Automatic 3 ms de-click micro-fade at non-zero cut boundaries
    8. Conversion to 44.1 kHz 16-bit signed PCM
    """
    arr = np.asarray(source_audio, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr[:, np.newaxis]
    if arr.ndim != 2:
        raise ValueError(
            f"Source audio must be mono or stereo; received {arr.ndim} dimensions."
        )
    if arr.shape[1] not in (1, 2):
        raise ValueError(
            f"Source audio must have 1 or 2 channels; received {arr.shape[1]}."
        )
    if int(source_sr) < 8000 or int(source_sr) > 192000:
        raise ValueError(
            f"Unsupported source sample rate {source_sr}; use a rate between 8000 and 192000 Hz."
        )
    if arr.shape[0] == 0:
        return np.zeros((1, 1), dtype="<i2"), STANDARD_RATE
    arr = np.nan_to_num(arr, nan=0.0, posinf=1.0, neginf=-1.0)

    # If source is already int16 scale, normalize to float32 [-1, 1]
    if np.issubdtype(source_audio.dtype, np.integer):
        arr = arr / 32768.0

    # Ensure base rate is 44.1 kHz before filtering
    if source_sr != STANDARD_RATE:
        arr = resample_audio(arr, source_sr, STANDARD_RATE)
        source_sr = STANDARD_RATE

    # Fast bit-exact path when no edits are active
    if params.is_identity():
        pcm16 = np.clip(np.round(arr * 32767.0), -32768, 32767).astype("<i2")
        return pcm16, STANDARD_RATE

    n_total = arr.shape[0]
    i0 = max(0, min(n_total - 1, int(round(params.trim_start * n_total))))
    i1 = max(i0 + 1, min(n_total, int(round(params.trim_end * n_total))))
    cut_start = i0 > 0
    cut_end = i1 < n_total
    x = arr[i0:i1].copy()

    # Reverse playback
    if params.reverse:
        x = x[::-1].copy()

    # Hardware Varispeed Pitch Shift (-12 .. +12 semitones)
    if abs(params.pitch_semitones) >= 1e-2:
        x = pitch_shift_audio(x, params.pitch_semitones)
        if x.ndim == 1:
            x = x[:, np.newaxis]

    # Mono conversion
    if params.mono and x.shape[1] > 1:
        x = np.mean(x, axis=1, keepdims=True, dtype=np.float32)

    # Filters
    if params.hpf_hz > 20.0:
        x = apply_butterworth_filter(x, source_sr, params.hpf_hz, "highpass")
    if params.lpf_hz < 19999.0:
        x = apply_butterworth_filter(x, source_sr, params.lpf_hz, "lowpass")

    # Normalize & Gain
    if params.normalize:
        peak = float(np.max(np.abs(x)))
        if peak > 1e-6:
            x = x * (0.999 / peak)
    if abs(params.gain_db) >= 1e-4:
        x = x * (10.0 ** (params.gain_db / 20.0))

    # Fit to 1 hardware block (65,536 mono frames at target rate)
    ch = x.shape[1]
    max_frames_at_44k = FRAMES_PER_BLOCK_MONO // ch
    if params.fit_one_block and x.shape[0] > max_frames_at_44k:
        x = x[:max_frames_at_44k].copy()
        fit_fade_len = min(x.shape[0], int(round(0.030 * source_sr)))  # 30 ms fade
        if fit_fade_len > 1:
            x[-fit_fade_len:] *= _s_curve(fit_fade_len)[::-1, np.newaxis]

    # S-curve Fade-In and Fade-Out
    if params.fade_in_ms > 0.0:
        fi_len = min(x.shape[0], int(round((params.fade_in_ms / 1000.0) * source_sr)))
        if fi_len > 1:
            x[:fi_len] *= _s_curve(fi_len)[:, np.newaxis]
    if params.fade_out_ms > 0.0:
        fo_len = min(x.shape[0], int(round((params.fade_out_ms / 1000.0) * source_sr)))
        if fo_len > 1:
            x[-fo_len:] *= _s_curve(fo_len)[::-1, np.newaxis]

    # Automatic 3 ms de-click micro-fade on non-silent cuts
    declick_len = min(x.shape[0] // 2, int(round(0.003 * source_sr)))
    if declick_len > 1:
        if cut_start and params.fade_in_ms <= 0.0 and np.max(np.abs(x[0])) > 1e-3:
            x[:declick_len] *= _s_curve(declick_len)[:, np.newaxis]
        if cut_end and params.fade_out_ms <= 0.0 and np.max(np.abs(x[-1])) > 1e-3:
            x[-declick_len:] *= _s_curve(declick_len)[::-1, np.newaxis]

    pcm16 = np.clip(np.round(x * 32767.0), -32768, 32767).astype("<i2")
    return pcm16, STANDARD_RATE


def encode_wav_bytes(audio_int16: np.ndarray, sample_rate: int = STANDARD_RATE) -> bytes:
    """Encode an int16 NumPy array (frames, channels) into an in-memory standard RIFF WAV byte buffer."""
    arr = np.asarray(audio_int16, dtype="<i2")
    if arr.ndim == 1:
        arr = arr[:, np.newaxis]
    if arr.ndim != 2 or arr.shape[1] not in (1, 2):
        raise ValueError("Exported WAV audio must be mono or stereo.")
    if int(sample_rate) < 8000 or int(sample_rate) > 192000:
        raise ValueError(
            f"Unsupported export sample rate {sample_rate}; use 44100 Hz."
        )
    if int(sample_rate) != STANDARD_RATE:
        arr, _ = process_sample_audio(
            arr,
            int(sample_rate),
            SampleEditParams(),
        )
        sample_rate = STANDARD_RATE
    else:
        arr = np.nan_to_num(arr, nan=0, posinf=32767, neginf=-32768)
    frames, channels = arr.shape
    interleaved_bytes = np.ascontiguousarray(arr, dtype="<i2").tobytes()
    data_size = len(interleaved_bytes)
    byte_rate = int(sample_rate) * channels * 2
    block_align = channels * 2

    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,  # PCM
        channels,
        int(sample_rate),
        byte_rate,
        block_align,
        16,
        b"data",
        data_size,
    )
    return header + interleaved_bytes


def save_wav_file(path: str, audio_int16: np.ndarray, sample_rate: int = STANDARD_RATE) -> str:
    """Save an int16 NumPy array (frames, channels) as a standard 16-bit WAV file."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    wav_bytes = encode_wav_bytes(audio_int16, sample_rate)
    return atomic_write_bytes(path, wav_bytes)


class AudioPreviewPlayer:
    """Cross-platform non-blocking audio preview player (Windows, macOS, Linux)."""

    def __init__(self) -> None:
        self._proc: Optional[subprocess.Popen] = None
        self._tmp_file: Optional[str] = None
        self._sys = platform.system()
        self.volume = 1.0
        atexit.register(self.stop)

    def set_volume(self, volume: float) -> None:
        self.volume = max(0.0, min(1.0, float(volume)))

    def stop(self) -> None:
        if self._sys == "Windows":
            try:
                import winsound
                winsound.PlaySound(None, 0)
            except Exception:
                pass
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=0.2)
            except Exception:
                pass
            self._proc = None
        if self._tmp_file and os.path.exists(self._tmp_file):
            try:
                os.remove(self._tmp_file)
            except Exception:
                pass
            self._tmp_file = None

    def play(self, audio_int16: np.ndarray, sample_rate: int = STANDARD_RATE) -> None:
        """Play an int16 audio array asynchronously across Windows, macOS, and Linux."""
        self.stop()
        if audio_int16 is None or audio_int16.size == 0:
            return
        if self.volume < 1.0:
            scaled = np.clip(audio_int16.astype(np.float32) * self.volume, -32768.0, 32767.0).astype("<i2")
        else:
            scaled = audio_int16
        wav_bytes = encode_wav_bytes(scaled, sample_rate)

        fd, tmp_path = tempfile.mkstemp(suffix=".wav", prefix="tr_preview_")
        os.close(fd)
        with open(tmp_path, "wb") as f:
            f.write(wav_bytes)
        self._tmp_file = tmp_path

        if self._sys == "Windows":
            try:
                import winsound
                winsound.PlaySound(
                    tmp_path,
                    winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
                )
                return
            except Exception:
                pass

        cmd = None
        if self._sys == "Darwin":
            cmd = ["afplay", tmp_path]
        else:
            for player in ("pw-play", "paplay", "aplay", "ffplay"):
                if shutil.which(player):
                    cmd = [player, "-nodisp", "-autoexit", tmp_path] if player == "ffplay" else [player, tmp_path]
                    break
        if cmd:
            try:
                self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass


def find_nearest_zero_crossing(audio: np.ndarray, target_frame: int, search_radius: int = 150) -> int:
    """Locate the nearest zero-crossing around target_frame to prevent slicing pops."""
    total_frames = len(audio)
    min_f = max(0, target_frame - search_radius)
    max_f = min(total_frames - 2, target_frame + search_radius)
    if min_f >= max_f:
        return target_frame

    s = audio[min_f:max_f]
    s_next = audio[min_f + 1 : max_f + 1]
    crossings = np.where(((s <= 0) & (s_next >= 0)) | ((s >= 0) & (s_next <= 0)))[0]
    if len(crossings) > 0:
        actual_indices = min_f + crossings
        closest = actual_indices[np.argmin(np.abs(actual_indices - target_frame))]
        return int(closest)

    abs_vals = np.abs(audio[min_f:max_f])
    return int(min_f + np.argmin(abs_vals))


def detect_transients(
    audio: np.ndarray,
    sample_rate: int = 44100,
    sensitivity: float = 0.55,
    min_dist_ms: float = 60.0,
    snap_zero_crossing: bool = True,
) -> List[Dict[str, object]]:
    """Detect transient onsets in an audio waveform and return slice boundary markers."""
    if len(audio) < 512:
        return []

    mono = np.mean(audio, axis=1) if audio.ndim > 1 else audio.astype(np.float32)
    max_amp = np.max(np.abs(mono))
    if max_amp > 0:
        mono = mono / max_amp

    total_frames = len(mono)
    hop = 128
    win = 256
    num_hops = (total_frames - win) // hop
    if num_hops <= 2:
        return []

    energies = np.zeros(num_hops, dtype=np.float32)
    for h in range(num_hops):
        start = h * hop
        energies[h] = np.sqrt(np.mean(mono[start : start + win] ** 2))

    diff = np.maximum(0.0, np.diff(energies))
    max_d = float(np.max(diff)) if len(diff) > 0 else 0.001
    avg_d = float(np.mean(diff)) if len(diff) > 0 else 0.001

    sens_coeff = float(np.clip(1.0 - sensitivity, 0.05, 0.95))
    threshold = max(0.003, avg_d * 1.2 + max_d * sens_coeff * 0.45)
    min_hop_dist = max(3, int((min_dist_ms / 1000.0) * sample_rate / hop))

    onsets = [0]
    last_hop = -min_hop_dist

    for h in range(1, len(diff) - 1):
        d = diff[h]
        if d > threshold and d > diff[h - 1] and d >= diff[h + 1]:
            if (h - last_hop) >= min_hop_dist:
                frame = h * hop
                if snap_zero_crossing:
                    frame = find_nearest_zero_crossing(mono, frame)
                if frame > onsets[-1] + 256 and frame < total_frames - 256:
                    onsets.append(frame)
                    last_hop = h

    if len(onsets) == 1 and total_frames > 4410:
        step = total_frames // 4
        for i in range(1, 4):
            f = find_nearest_zero_crossing(mono, i * step) if snap_zero_crossing else i * step
            onsets.append(f)

    slices: List[Dict[str, object]] = []
    for i, start in enumerate(onsets):
        end = onsets[i + 1] if i + 1 < len(onsets) else total_frames
        slice_len = end - start
        if slice_len <= 100:
            continue

        dur_sec = slice_len / sample_rate
        slice_sig = mono[start : min(end, start + 2048)]
        zcr = np.mean(np.diff(np.signbit(slice_sig)).astype(bool)) if len(slice_sig) > 2 else 0.0
        peak = float(np.max(np.abs(slice_sig))) if len(slice_sig) > 0 else 0.0

        if zcr < 0.08 and (dur_sec * 1000.0) > 120:
            pred = "BD"
        elif 0.12 <= zcr <= 0.32:
            pred = "SD"
        elif zcr > 0.35 and (dur_sec * 1000.0) < 120:
            pred = "CH"
        elif zcr > 0.30 and (dur_sec * 1000.0) >= 120:
            pred = "OH"
        else:
            pred = "BD" if i % 2 == 0 else "SD"

        slices.append({
            "index": i,
            "start_frame": start,
            "end_frame": end,
            "start_sec": start / sample_rate,
            "end_sec": end / sample_rate,
            "duration_ms": dur_sec * 1000.0,
            "peak": peak,
            "predicted": pred,
        })

    return slices


def extract_slice_audio(
    audio: np.ndarray,
    start_frame: int,
    end_frame: int,
    sample_rate: int = 44100,
) -> np.ndarray:
    """Extract a slice segment from audio with 2ms micro anti-click fades."""
    start_f = max(0, start_frame)
    end_f = min(len(audio), end_frame)
    if start_f >= end_f:
        return np.zeros((0,) if audio.ndim == 1 else (0, audio.shape[1]), dtype=audio.dtype)

    segment = audio[start_f:end_f].copy().astype(np.float32)
    fade_len = min(len(segment) // 4, max(4, int(0.002 * sample_rate)))

    fade_in = np.linspace(0.0, 1.0, fade_len, dtype=np.float32)
    fade_out = np.linspace(1.0, 0.0, fade_len, dtype=np.float32)

    if segment.ndim == 1:
        segment[:fade_len] *= fade_in
        segment[-fade_len:] *= fade_out
    else:
        segment[:fade_len] *= fade_in[:, np.newaxis]
        segment[-fade_len:] *= fade_out[:, np.newaxis]

    if issubclass(audio.dtype.type, np.integer):
        return np.clip(segment, -32768, 32767).astype(audio.dtype)
    return segment.astype(audio.dtype)


