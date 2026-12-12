"""Sample library scanner, auto-categorizer, SD card manager, and project persistence."""

from __future__ import annotations

import json
import hashlib
import os
import platform
import random
import re
import shutil
import tempfile
import time
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Dict, List, Optional, Tuple

from .io_utils import atomic_write_bytes, atomic_write_json, atomic_write_zip, atomic_write_zip_sources

from .audio import (
    STANDARD_RATE,
    SampleEditParams,
    SUPPORTED_AUDIO_EXTENSIONS,
    get_audio_duration,
    load_audio_file,
    process_sample_audio,
    process_sample_audio,
    save_wav_file,
    encode_wav_bytes,
)
from .format_t8k_t6k import (
    KitData,
    PadSlot,
    TR6S_PADS,
    TR8S_PADS,
    read_kit_file,
    write_kit_file,
    serialize_kit,
)
from .format_t8p_t6p import (
    PatternData,
    serialize_pattern,
    write_pattern_file,
)

SD_SAMPLE_FOLDER_LIMIT = 256  # Hardware limit: max 256 files in ROLAND/TR-8S/SAMPLE or ROLAND/TR-6S/SAMPLE


def _safe_export_name(value: str, fallback: str, max_length: int = 16) -> str:
    """Create a short, filesystem-safe export name for kit and WAV files."""
    safe = re.sub(r'[<>:"/\\|?*\s]+', "_", str(value).strip())
    safe = safe.strip("._ ")
    if not safe:
        safe = fallback
    safe = safe[:max_length].rstrip("._ ")
    return safe or fallback[:max_length]


def _suffixed_export_name(base_name: str, suffix: int, max_length: int = 16) -> str:
    suffix_text = f"_{suffix}"
    return f"{base_name[: max_length - len(suffix_text)].rstrip('._ ')}{suffix_text}"

# Keyword rules mapping filenames/folder names to (UI category label, Roland TONE category index, preferred pad IDs)
CATEGORY_RULES: List[Tuple[str, int, set, Tuple[str, ...]]] = [
    ("Open Hat", 6, {"open", "oh", "ohh", "ophat", "openhat"}, ("OH", "CH")),
    ("Closed Hat", 6, {"closed", "ch", "chh", "hh", "hat", "hats", "hihat", "hihats", "closedhat"}, ("CH", "OH")),
    ("Kick", 1, {"kick", "kicks", "kik", "bd", "bassdrum", "kck", "subkick"}, ("BD",)),
    ("Snare", 2, {"snare", "snares", "sd", "snr"}, ("SD",)),
    ("Clap", 5, {"clap", "claps", "clp", "hc", "handclap"}, ("HC", "RS")),
    ("Rim", 4, {"rim", "rimshot", "rs", "stick", "sidestick"}, ("RS", "HC")),
    ("Tom", 3, {"tom", "toms", "lt", "mt", "ht", "floortom", "lowtom", "midtom", "hightom"}, ("LT", "MT", "HT")),
    ("Cymbal", 7, {"crash", "cymbal", "cymbals", "cym", "cc", "ride", "rc", "splash", "china"}, ("CC", "RC", "OH")),
    (
        "Perc",
        8,
        {
            "perc", "percs", "percussion", "shaker", "conga", "bongo", "cowbell",
            "clave", "tamb", "tambourine", "block", "cabasa", "guiro", "timbale",
        },
        ("RS", "MT", "HT", "LT"),
    ),
    ("Bass", 17, {"bass", "sub", "808bass", "reese", "acid"}, ("LT", "BD")),
    ("Chord/Stab", 19, {"stab", "stabs", "chord", "chords", "hit", "hits"}, ("CC", "RC", "HC")),
    ("Voice", 14, {"vox", "vocal", "vocals", "voice", "chant", "speech"}, ("RC", "CC", "HC")),
    ("Synth", 15, {"synth", "synths", "lead", "pad", "pluck", "arp", "keys", "organ"}, ("MT", "HT", "CC")),
    ("FX", 13, {"fx", "sfx", "noise", "riser", "impact", "sweep", "foley", "glitch", "zap"}, ("RC", "CC", "OH")),
]

UI_FILTER_CATEGORIES = [
    "All",
    "Favorites",
    "Duplicates",
    "Kick",
    "Snare",
    "Closed Hat",
    "Open Hat",
    "Clap",
    "Rim",
    "Tom",
    "Cymbal",
    "Perc",
    "Bass",
    "Synth",
    "FX",
    "Other",
    "Kits (.t8k/.t6k)",
]


@dataclass
class LibraryItem:
    """Represents a discovered audio sample or kit file in the local library."""
    path: str
    rel_path: str
    name: str
    category_label: str       # e.g., 'Kick', 'Snare', 'Kit (.t8k)', 'Kit (.t6k)'
    roland_category: int      # Index into CATEGORIES (0..20)
    duration_sec: float = 0.0
    is_kit_file: bool = False
    checksum: str = ""
    tags: tuple[str, ...] = ()


def classify_sample_path(path: str) -> Tuple[str, int, Tuple[str, ...]]:
    """Determine (ui_category_label, roland_category_id, preferred_pad_ids) from file and parent folder names."""
    norm = os.path.normpath(os.path.splitext(path)[0])
    parts = norm.split(os.sep)
    for part in reversed(parts[-4:]):
        clean = (
            part.lower()
            .replace("hi-hat", "hihat")
            .replace("open-hat", "openhat")
            .replace("open hat", "openhat")
            .replace("closed-hat", "closedhat")
            .replace("closed hat", "closedhat")
            .replace("bass-drum", "bassdrum")
        )
        tokens = set(re.findall(r"[a-z0-9]+", clean))
        for label, roland_cat, keywords, pref_pads in CATEGORY_RULES:
            if tokens & keywords:
                return label, roland_cat, pref_pads
    return "Other", 0, ()


def _library_file_identity(stat: os.stat_result) -> list[int]:
    return [stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino, stat.st_dev]


class LibraryScanCancelled(Exception):
    """The scan stopped before publishing a new library index."""


def scan_library_roots(
    roots: List[str],
    tags_by_path: Optional[Dict[str, List[str]]] = None,
    *,
    progress: Callable[[str, int, int, str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> List[LibraryItem]:
    """Scan a list of folders or files for audio samples and .t8k/.t6k kit files."""
    def check_cancelled() -> None:
        if is_cancelled is not None and is_cancelled():
            raise LibraryScanCancelled

    check_cancelled()
    if progress is not None:
        progress("discover", 0, 0, "")
    items: List[LibraryItem] = []
    seen_paths = set()
    cache_path = os.path.join(get_app_config_dir(), "library_index.json")
    cache: Dict[str, object] = {}
    if os.path.isfile(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as handle:
                loaded_cache = json.load(handle)
                if isinstance(loaded_cache, dict):
                    cache = loaded_cache
        except (json.JSONDecodeError, OSError) as exc:
            cache = {}
            try:
                os.replace(cache_path, cache_path + ".corrupt")
            except OSError:
                pass
            from .diagnostics import log_exception
            log_exception("library_cache_read_failed", exc, cache_path=cache_path)
    updated_cache: Dict[str, object] = {}

    candidates: list[tuple[str, str, str, str]] = []
    inaccessible: set[str] = set()

    def record_walk_error(exc: OSError) -> None:
        if exc.filename:
            inaccessible.add(exc.filename)

    eligible_extensions = (*SUPPORTED_AUDIO_EXTENSIONS, ".t8k", ".t6k")
    next_update = 0.0
    for root in roots:
        check_cancelled()
        root = os.path.abspath(root)
        if os.path.isfile(root):
            base_dir = os.path.dirname(root)
            walk_iter = [(base_dir, [], [os.path.basename(root)])]
        else:
            base_dir = root
            walk_iter = os.walk(root, onerror=record_walk_error)

        for dirpath, dirnames, filenames in walk_iter:
            check_cancelled()
            dirnames.sort()
            for fname in sorted(filenames):
                check_cancelled()
                if fname.startswith("."):
                    continue
                ext = os.path.splitext(fname)[1].lower()
                if ext not in eligible_extensions:
                    continue
                full_path = os.path.join(dirpath, fname)
                norm_key = os.path.normcase(full_path)
                if norm_key in seen_paths:
                    continue
                seen_paths.add(norm_key)
                candidates.append((full_path, norm_key, base_dir, ext))
            if progress is not None and time.monotonic() >= next_update:
                progress("discover", len(candidates), 0, dirpath)
                next_update = time.monotonic() + 0.15

    total = len(candidates)
    if progress is not None:
        progress("index", 0, total, "")
    next_update = time.monotonic() + 0.15
    for index, (full_path, norm_key, base_dir, ext) in enumerate(candidates):
        check_cancelled()
        if progress is not None and time.monotonic() >= next_update:
            progress("index", index, total, full_path)
            next_update = time.monotonic() + 0.15
        try:
            stat = os.stat(full_path)
            identity = _library_file_identity(stat)
            is_kit = ext in (".t8k", ".t6k")
            if is_kit:
                label, roland_cat, duration, checksum = "Kits (.t8k/.t6k)", 0, 0.0, ""
            else:
                cached = cache.get(norm_key)
                if (
                    isinstance(cached, dict)
                    and cached.get("identity") == identity
                    and isinstance(cached.get("duration_sec"), (int, float))
                    and isinstance(cached.get("checksum"), str)
                    and len(cached["checksum"]) == 64
                ):
                    duration, checksum = cached["duration_sec"], cached["checksum"]
                else:
                    duration = get_audio_duration(full_path)
                    check_cancelled()
                    digest = hashlib.sha256()
                    with open(full_path, "rb") as handle:
                        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                            check_cancelled()
                            digest.update(chunk)
                    if _library_file_identity(os.stat(full_path)) != identity:
                        continue
                    checksum = digest.hexdigest()
                label, roland_cat, _ = classify_sample_path(full_path)
        except OSError:
            inaccessible.add(full_path)
            continue

        name = os.path.splitext(os.path.basename(full_path))[0]
        updated_cache[norm_key] = {
            "identity": identity,
            "duration_sec": duration,
            "checksum": checksum,
        }
        items.append(
            LibraryItem(
                path=full_path,
                rel_path=os.path.relpath(full_path, base_dir),
                name=name,
                category_label=label,
                roland_category=roland_cat,
                duration_sec=duration,
                is_kit_file=is_kit,
                checksum=checksum,
                tags=tuple(sorted(set((tags_by_path or {}).get(norm_key, [])))) if not is_kit else (),
            )
        )

    if progress is not None:
        for directory in sorted(inaccessible):
            check_cancelled()
            progress("unavailable", 0, 0, directory)
        progress("save", total, total, "")
    check_cancelled()
    try:
        atomic_write_json(cache_path, updated_cache)
    except (OSError, TypeError, ValueError) as exc:
        try:
            from .diagnostics import log_exception
            log_exception("library_cache_write_failed", exc, cache_path=cache_path)
        except Exception:
            pass
    return items


def smart_assign_files_to_pads(paths: List[str], machine: str = "TR-8S") -> Dict[int, str]:
    """Smart-map a list of audio files onto TR-8S (11 pads) or TR-6S (6 pads) by drum category.

    First places samples whose filenames match specific drum pads (BD, SD, LT, MT, HT, RS, HC, CH, OH, CC, RC),
    then fills any remaining unassigned files into open pad slots in order.
    """
    pad_defs = TR6S_PADS if "6" in machine.upper() else TR8S_PADS
    pad_ids = [p[0] for p in pad_defs]
    assigned: Dict[int, str] = {}
    leftover: List[str] = []

    audio_files = [
        p for p in paths if os.path.isfile(p) and os.path.splitext(p)[1].lower() in SUPPORTED_AUDIO_EXTENSIONS
    ]

    for fpath in audio_files:
        _, _, pref_pads = classify_sample_path(fpath)
        placed = False
        for pid in pref_pads:
            if pid in pad_ids:
                idx = pad_ids.index(pid)
                if idx not in assigned:
                    assigned[idx] = fpath
                    placed = True
                    break
        if not placed:
            leftover.append(fpath)

    for fpath in leftover:
        for idx in range(len(pad_ids)):
            if idx not in assigned:
                assigned[idx] = fpath
                break

    return assigned


def find_duplicate_library_items(items: List[LibraryItem]) -> List[LibraryItem]:
    """Return every library item belonging to a duplicate checksum group."""
    groups: Dict[str, List[LibraryItem]] = {}
    for item in items:
        if item.is_kit_file or not item.checksum:
            continue
        groups.setdefault(item.checksum, []).append(item)
    return [
        item
        for group in groups.values()
        if len(group) > 1
        for item in group
    ]


def extract_kit_samples_to_wav(kit_path: str, output_dir: str) -> List[str]:
    """Extract all embedded user samples from a .t8k or .t6k file into standard .wav files."""
    kit = read_kit_file(kit_path)
    os.makedirs(output_dir, exist_ok=True)
    written: List[str] = []

    for i, slot in enumerate(kit.slots[: kit.pad_count]):
        if slot.is_user_sample:
            safe_name = re.sub(r'[<>:"/\\|?*]+', "_", slot.name.strip() or f"Pad_{i + 1}_{slot.pad_id}")
            out_wav = os.path.join(output_dir, f"{i + 1:02d}_{slot.pad_id}_{safe_name}.wav")
            export_pcm, export_sr = process_sample_audio(
                slot.audio,
                slot.sample_rate,
                SampleEditParams(),
            )
            save_wav_file(out_wav, export_pcm, export_sr)
            written.append(out_wav)

    return written


def resolve_sd_card_paths(chosen_dir: str, machine: str = "TR-8S") -> Dict[str, str]:
    """Resolve or initialize the standard Roland SD card folder hierarchy inside `chosen_dir`.

    Standard Roland SD Card layout:
      <SD_ROOT>/ROLAND/TR-8S/KIT/
      <SD_ROOT>/ROLAND/TR-8S/SAMPLE/
      <SD_ROOT>/ROLAND/TR-8S/BACKUP/
    or for TR-6S:
      <SD_ROOT>/ROLAND/TR-6S/KIT/
      <SD_ROOT>/ROLAND/TR-6S/SAMPLE/
      <SD_ROOT>/ROLAND/TR-6S/BACKUP/
    """
    dev_folder = "TR-6S" if "6" in machine.upper() else "TR-8S"
    norm = os.path.abspath(chosen_dir)
    base_upper = os.path.basename(norm).upper()

    if base_upper in ("TR-8S", "TR-6S"):
        device_root = norm
    elif base_upper == "ROLAND":
        device_root = os.path.join(norm, dev_folder)
    elif base_upper in ("KIT", "SAMPLE", "BACKUP", "PATTERN"):
        device_root = os.path.dirname(norm)
    else:
        device_root = os.path.join(norm, "ROLAND", dev_folder)

    kit_dir = os.path.join(device_root, "KIT")
    sample_dir = os.path.join(device_root, "SAMPLE")
    backup_dir = os.path.join(device_root, "BACKUP")
    pattern_dir = os.path.join(device_root, "PATTERN")

    for d in (kit_dir, sample_dir, backup_dir, pattern_dir):
        os.makedirs(d, exist_ok=True)

    return {
        "device_root": device_root,
        "kit_dir": kit_dir,
        "sample_dir": sample_dir,
        "backup_dir": backup_dir,
        "pattern_dir": pattern_dir,
    }


def export_pattern_to_sd_card(sd_dir: str, pattern: PatternData) -> Dict[str, object]:
    """Export a PatternData directly to a TR-8S or TR-6S SD card PATTERN folder."""
    paths = resolve_sd_card_paths(sd_dir, pattern.machine)
    safe_name = re.sub(r'[<>:"/\\|?*\s]+', "_", pattern.name.strip() or "USER_PTN")
    pattern_name = safe_name
    suffix = 2
    ptn_path = os.path.join(paths["pattern_dir"], f"{pattern_name}{pattern.extension}")
    txt_path = os.path.splitext(ptn_path)[0] + ".txt"
    while os.path.exists(ptn_path) or os.path.exists(txt_path):
        pattern_name = f"{safe_name}_{suffix}"
        ptn_path = os.path.join(paths["pattern_dir"], f"{pattern_name}{pattern.extension}")
        txt_path = os.path.splitext(ptn_path)[0] + ".txt"
        suffix += 1
    written_ptn, written_txt = write_pattern_file(ptn_path, pattern, write_companion_txt=True)
    return {
        "pattern_path": written_ptn,
        "txt_path": written_txt,
        "sd_paths": paths,
    }


def export_pattern_sd_zip(output_zip_path: str, pattern: PatternData) -> Dict[str, object]:
    """Package a PatternData into a ready-to-extract SD card ZIP archive."""
    safe_name = re.sub(r'[<>:"/\\|?*\s]+', "_", pattern.name.strip() or "USER_PTN")
    machine_dir = "TR-6S" if pattern.machine == "TR-6S" else "TR-8S"
    prefix = f"ROLAND/{machine_dir}/PATTERN"
    ptn_bytes, comp_txt = serialize_pattern(pattern)

    entries = [(f"{prefix}/{safe_name}{pattern.extension}", ptn_bytes)]
    if comp_txt:
        entries.append((f"{prefix}/{safe_name}.txt", comp_txt.encode("utf-8")))
    atomic_write_zip(output_zip_path, entries)

    return {
        "zip_path": output_zip_path,
        "pattern_name": safe_name,
        "machine": pattern.machine,
    }


def export_kit_to_sd_card(
    sd_dir: str,
    kit: KitData,
    also_export_wav_samples: bool = False,
) -> Dict[str, object]:
    """Export a KitData directly to a TR-8S or TR-6S SD card folder structure."""
    if not kit.is_complete:
        raise ValueError(
            f"A {kit.extension} kit requires samples on all "
            f"{kit.pad_count} pads ({kit.user_sample_count} loaded)."
        )
    serialize_kit(kit)
    paths = resolve_sd_card_paths(sd_dir, kit.machine)
    safe_kit_name = _safe_export_name(kit.name, "USER_KIT", 16)
    kit_name = safe_kit_name
    suffix = 2
    kit_file_path = os.path.join(paths["kit_dir"], f"{kit_name}{kit.extension}")
    kit_txt_path = os.path.splitext(kit_file_path)[0] + ".txt"
    while os.path.exists(kit_file_path) or os.path.exists(kit_txt_path):
        kit_name = _suffixed_export_name(safe_kit_name, suffix, 16)
        kit_file_path = os.path.join(paths["kit_dir"], f"{kit_name}{kit.extension}")
        kit_txt_path = os.path.splitext(kit_file_path)[0] + ".txt"
        suffix += 1
    written_kit, written_txt = write_kit_file(kit_file_path, kit, write_companion_txt=True)

    exported_wavs: List[str] = []
    if also_export_wav_samples:
        used_names = {
            f.casefold()
            for f in os.listdir(paths["sample_dir"])
            if f.lower().endswith(SUPPORTED_AUDIO_EXTENSIONS)
        }
        for slot in kit.slots[: kit.pad_count]:
            if slot.is_user_sample:
                if len(used_names) >= SD_SAMPLE_FOLDER_LIMIT:
                    break
                safe_sname = _safe_export_name(slot.name, slot.pad_id, 16)
                base_name = f"{slot.pad_id}_{safe_sname}".strip("_")
                base_name = base_name[:16].rstrip("._ ")
                wav_name = f"{base_name}.wav"
                suffix = 2
                while wav_name.casefold() in used_names:
                    wav_name = f"{_suffixed_export_name(base_name, suffix, 16)}.wav"
                    suffix += 1
                wav_path = os.path.join(paths["sample_dir"], wav_name)
                export_pcm, export_sr = process_sample_audio(
                    slot.audio,
                    slot.sample_rate,
                    SampleEditParams(),
                )
                save_wav_file(wav_path, export_pcm, export_sr)
                used_names.add(wav_name.casefold())
                exported_wavs.append(wav_path)

    return {
        "kit_path": written_kit,
        "txt_path": written_txt,
        "wav_paths": exported_wavs,
        "sd_paths": paths,
    }


def export_sd_card_ready_zip(
    output_zip_path: str,
    kit: KitData,
    also_export_wav_samples: bool = True,
) -> Dict[str, object]:
    """Export a kit packaged as a ready-to-extract SD card ZIP archive.

    Structure inside archive:
    ROLAND/
      TR-8S/  (or TR-6S/)
        KIT/
          <KitName>.t8k
          <KitName>.txt
        SAMPLE/
          01_BD_<SampleName>.wav
          ...
    """
    if not kit.is_complete:
        raise ValueError(
            f"A {kit.extension} kit requires samples on all "
            f"{kit.pad_count} pads ({kit.user_sample_count} loaded)."
        )
    safe_kit_name = _safe_export_name(kit.name, "USER_KIT", 16)
    machine_dir = "TR-6S" if kit.machine == "TR-6S" else "TR-8S"
    kit_archive_prefix = f"ROLAND/{machine_dir}/KIT"
    sample_archive_prefix = f"ROLAND/{machine_dir}/SAMPLE"

    # Serialize kit bytes
    kit_bytes, comp_txt = serialize_kit(kit)

    exported_wavs = []
    entries = [(f"{kit_archive_prefix}/{safe_kit_name}{kit.extension}", kit_bytes)]
    if comp_txt:
        entries.append((f"{kit_archive_prefix}/{safe_kit_name}.txt", comp_txt.encode("utf-8")))
    if also_export_wav_samples:
        for idx, slot in enumerate(kit.slots[: kit.pad_count]):
            if slot.is_user_sample:
                if len(exported_wavs) >= SD_SAMPLE_FOLDER_LIMIT:
                    break
                safe_sname = _safe_export_name(slot.name, slot.pad_id, 16)
                wav_filename = f"{idx + 1:02d}_{slot.pad_id}_{safe_sname}.wav"
                export_pcm, export_sr = process_sample_audio(
                    slot.audio,
                    slot.sample_rate,
                    SampleEditParams(),
                )
                wav_bytes = encode_wav_bytes(export_pcm, export_sr)
                entries.append((f"{sample_archive_prefix}/{wav_filename}", wav_bytes))
                exported_wavs.append(wav_filename)
    atomic_write_zip(output_zip_path, entries)

    return {
        "zip_path": output_zip_path,
        "kit_name": safe_kit_name,
        "machine": kit.machine,
        "wav_count": len(exported_wavs),
        "exported_wavs": exported_wavs,
    }


def get_app_config_dir() -> str:
    """Return cross-platform user configuration directory (macOS, Windows, Linux)."""
    sys_name = platform.system()
    if sys_name == "Windows":
        base = os.environ.get("APPDATA", os.path.expanduser("~"))
        path = os.path.join(base, "TR6S-TR8S-Sample-Kits-Manager")
    elif sys_name == "Darwin":
        path = os.path.expanduser("~/Library/Application Support/TR6S-TR8S-Sample-Kits-Manager")
    else:
        base = os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config"))
        path = os.path.join(base, "tr6s-tr8s-sample-kits-manager")
    os.makedirs(path, exist_ok=True)
    return path


def load_app_settings() -> dict:
    """Load persisted user settings (library roots, last machine, SD folder)."""
    cfg_file = os.path.join(get_app_config_dir(), "settings.json")
    if os.path.isfile(cfg_file):
        try:
            with open(cfg_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
            try:
                os.replace(cfg_file, cfg_file + ".corrupt")
            except OSError:
                pass
            from .diagnostics import log_exception
            log_exception("app_settings_read_failed", exc, settings_path=cfg_file)
    return {"machine": "TR-8S", "library_roots": [], "sd_path": ""}


def save_app_settings(settings: dict) -> None:
    """Save user settings atomically."""
    cfg_file = os.path.join(get_app_config_dir(), "settings.json")
    try:
        atomic_write_json(cfg_file, settings)
    except (OSError, TypeError, ValueError) as exc:
        from .diagnostics import log_exception
        log_exception("app_settings_write_failed", exc, settings_path=cfg_file)


# ============================================================================
# SD Card Full Backup & Restore Manager
# ============================================================================

def backup_sd_card(
    sd_dir: str,
    target_backup_dir: Optional[str] = None,
    machine: str = "TR-8S",
) -> Dict[str, object]:
    """Archive the entire ROLAND/TR-8S or ROLAND/TR-6S folder hierarchy into a timestamped zip.

    Saves a clean archive with manifest, summary, all kit files (.t8k/.t6k), patterns, and user WAVs.
    Returns:
        dict with 'archive_path', 'archive_filename', 'manifest', 'file_count', 'total_bytes',
        'kit_count', 'sample_count'.
    """
    paths = resolve_sd_card_paths(sd_dir, machine)
    device_root = paths["device_root"]
    dev_name = os.path.basename(device_root)  # "TR-8S" or "TR-6S"

    if target_backup_dir is None:
        target_backup_dir = paths["backup_dir"]
    os.makedirs(target_backup_dir, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_dev = dev_name.replace("-", "")
    while True:
        unique = uuid.uuid4().hex[:8]
        zip_filename = f"{safe_dev}_SD_Backup_{timestamp}_{unique}.zip"
        archive_path = os.path.join(target_backup_dir, zip_filename)
        try:
            reserve_fd = os.open(archive_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(reserve_fd)
            break
        except FileExistsError:
            continue

    files_to_pack: List[Tuple[str, str]] = []
    total_bytes = 0
    kit_count = 0
    sample_count = 0

    norm_target_backup = os.path.normcase(os.path.abspath(target_backup_dir))

    for root, dirs, files in os.walk(device_root):
        norm_root = os.path.normcase(os.path.abspath(root))
        dirs.sort()
        for f in sorted(files):
            if f.startswith(".") or f.startswith("._") or f in ("BACKUP_MANIFEST.json", "BACKUP_SUMMARY.txt"):
                continue
            abs_f = os.path.join(root, f)
            # Avoid re-packing existing backup zip files
            if f.lower().endswith(".zip") and (
                norm_root.startswith(norm_target_backup) or "backup" in norm_root.lower()
            ):
                continue
            rel_arc = os.path.relpath(abs_f, device_root)
            arc_name = f"ROLAND/{dev_name}/{rel_arc}".replace("\\", "/")
            files_to_pack.append((abs_f, arc_name))
            try:
                total_bytes += os.path.getsize(abs_f)
            except Exception:
                pass
            f_lower = f.lower()
            if f_lower.endswith((".t8k", ".t6k")):
                kit_count += 1
            elif f_lower.endswith(SUPPORTED_AUDIO_EXTENSIONS):
                sample_count += 1

    manifest = {
        "machine": dev_name,
        "timestamp": timestamp,
        "created_at": datetime.now().isoformat(),
        "archive_name": zip_filename,
        "file_count": len(files_to_pack),
        "total_uncompressed_bytes": total_bytes,
        "kit_count": kit_count,
        "sample_count": sample_count,
    }

    manifest_bytes = json.dumps(manifest, indent=2).encode("utf-8")
    summary_text = (
        f"ROLAND {dev_name} SD CARD BACKUP\n"
        f"=================================\n"
        f"Generated:   {manifest['created_at']}\n"
        f"Archive:     {zip_filename}\n"
        f"Machine:     {dev_name}\n"
        f"Kit Files:   {kit_count}\n"
        f"WAV Samples: {sample_count}\n"
        f"Total Files: {len(files_to_pack)}\n"
        f"Total Size:  {total_bytes / (1024 * 1024):.2f} MB\n"
    ).encode("utf-8")

    try:
        atomic_write_zip_sources(
            archive_path,
            [(arc_name, abs_path) for abs_path, arc_name in files_to_pack],
            inline_entries=[
                (f"ROLAND/{dev_name}/BACKUP_MANIFEST.json", manifest_bytes),
                (f"ROLAND/{dev_name}/BACKUP_SUMMARY.txt", summary_text),
            ],
        )
    except Exception:
        try:
            os.unlink(archive_path)
        except OSError:
            pass
        raise

    return {
        "archive_path": archive_path,
        "archive_filename": zip_filename,
        "manifest": manifest,
        "file_count": len(files_to_pack),
        "total_bytes": total_bytes,
        "kit_count": kit_count,
        "sample_count": sample_count,
    }


def restore_sd_card(
    backup_zip_path: str,
    sd_dir: str,
    target_machine: Optional[str] = None,
) -> Dict[str, object]:
    """Restore a Roland SD card backup zip archive into the target SD card directory structure.

    Safely extracts all kit files (.t8k/.t6k), audio samples, patterns, and system settings,
    protecting against Zip Slip directory traversal vulnerabilities.
    """
    if not os.path.isfile(backup_zip_path):
        raise FileNotFoundError(f"Backup zip archive not found: {backup_zip_path}")

    with zipfile.ZipFile(backup_zip_path, "r") as zf:
        namelist = zf.namelist()
        if len(namelist) > 10000:
            raise ValueError("Backup archive contains too many files.")
        total_uncompressed = sum(info.file_size for info in zf.infolist())
        if total_uncompressed > 2 * 1024 * 1024 * 1024:
            raise ValueError("Backup archive exceeds the 2 GB safety limit.")
        for info in zf.infolist():
            if info.file_size > 64 * 1024 * 1024:
                raise ValueError(f"Archive member exceeds the 64 MB safety limit: {info.filename}")
        manifest_data: Optional[dict] = None
        for name in namelist:
            if name.endswith("BACKUP_MANIFEST.json"):
                try:
                    manifest_data = json.loads(zf.read(name).decode("utf-8"))
                    break
                except Exception:
                    pass

        detected_machine = target_machine
        if not detected_machine:
            if manifest_data and "machine" in manifest_data:
                detected_machine = manifest_data["machine"]
            elif any("TR-6S" in n for n in namelist):
                detected_machine = "TR-6S"
            else:
                detected_machine = "TR-8S"

        paths = resolve_sd_card_paths(sd_dir, detected_machine)
        device_root = paths["device_root"]
        sd_root = os.path.dirname(os.path.dirname(device_root))

        restored_files: List[str] = []
        restored_kits: List[str] = []
        restored_samples: List[str] = []

        abs_sd_root = os.path.abspath(sd_root)
        abs_device_root = os.path.abspath(device_root)
        staged_plan: List[Tuple[str, str]] = []

        with tempfile.TemporaryDirectory(prefix="tr_restore_", dir=os.path.abspath(sd_dir)) as staging_dir:
            for index, member in enumerate(zf.infolist()):
                filename = member.filename.replace("\\", "/")
                if member.file_size > 64 * 1024 * 1024:
                    raise ValueError(f"Archive member exceeds the 64 MB safety limit: {member.filename}")
                drive_prefix, _ = os.path.splitdrive(filename)
                if drive_prefix or filename.startswith("/") or ".." in filename.split("/"):
                    raise ValueError(f"Malicious path in backup archive (Zip Slip): {member.filename}")
                if member.is_dir():
                    continue

                if filename.upper().startswith("ROLAND/"):
                    base_root = abs_sd_root
                    target_dest = os.path.abspath(os.path.normpath(os.path.join(sd_root, filename)))
                else:
                    base_root = abs_device_root
                    target_dest = os.path.abspath(os.path.normpath(os.path.join(device_root, filename)))

                try:
                    if os.path.commonpath([base_root, target_dest]) != base_root:
                        raise ValueError(f"Destination path escapes base directory: {member.filename}")
                    if os.path.commonpath([
                        os.path.realpath(base_root),
                        os.path.realpath(target_dest),
                    ]) != os.path.realpath(base_root):
                        raise ValueError(f"Destination path escapes base directory through a symlink: {member.filename}")
                except ValueError:
                    raise ValueError(f"Destination path escapes base directory: {member.filename}")

                staged_path = os.path.join(staging_dir, f"{index:06d}.restore")
                with zf.open(member) as src:
                    atomic_write_bytes(staged_path, src.read())
                staged_plan.append((target_dest, staged_path))

            snapshot_dir = os.path.join(staging_dir, "rollback")
            os.makedirs(snapshot_dir, exist_ok=True)
            snapshots: Dict[str, str] = {}
            snapshot_targets: set[str] = set()
            committed_targets: set[str] = set()
            staged_by_target: Dict[str, str] = {}
            for target_dest, staged_path in staged_plan:
                staged_by_target[target_dest] = staged_path

            try:
                for target_dest in staged_by_target:
                    if os.path.isfile(target_dest) or os.path.islink(target_dest):
                        snapshot_path = os.path.join(snapshot_dir, str(len(snapshots)))
                        shutil.copy2(target_dest, snapshot_path, follow_symlinks=False)
                        snapshots[target_dest] = snapshot_path
                        snapshot_targets.add(target_dest)

                for target_dest, staged_path in staged_by_target.items():
                    os.makedirs(os.path.dirname(target_dest), exist_ok=True)
                    with open(staged_path, "rb") as staged:
                        atomic_write_bytes(target_dest, staged.read())
                    committed_targets.add(target_dest)
            except Exception:
                for target_dest in committed_targets:
                    try:
                        if target_dest in snapshots:
                            shutil.copy2(snapshots[target_dest], target_dest, follow_symlinks=False)
                        else:
                            os.unlink(target_dest)
                    except OSError:
                        pass
                raise

        for target_dest in staged_by_target:
            restored_files.append(target_dest)
            f_lower = target_dest.lower()
            if f_lower.endswith((".t8k", ".t6k")):
                restored_kits.append(target_dest)
            elif f_lower.endswith(SUPPORTED_AUDIO_EXTENSIONS):
                restored_samples.append(target_dest)

    return {
        "restored_count": len(restored_files),
        "restored_files": restored_files,
        "restored_kits": restored_kits,
        "restored_samples": restored_samples,
        "manifest": manifest_data,
        "device_root": device_root,
        "machine": detected_machine,
    }


# ============================================================================
# Smart Kit Generator (Auto-Assemble Balanced Kits by Genre)
# ============================================================================

GENRE_PRESETS: Dict[str, Dict[str, object]] = {
    "Techno / Acid": {
        "name_prefix": "TECHNO",
        "keywords": ["techno", "acid", "909", "dark", "raw", "industrial", "punchy", "club", "berlin"],
        "pad_priority": {
            "BD": ["Kick"],
            "SD": ["Snare", "Clap"],
            "LT": ["Bass", "Tom"],
            "MT": ["Tom", "Perc", "Synth"],
            "HT": ["Tom", "Perc", "Synth"],
            "RS": ["Rim", "Perc"],
            "HC": ["Clap", "Rim"],
            "CH": ["Closed Hat"],
            "OH": ["Open Hat"],
            "CC": ["Cymbal"],
            "RC": ["Ride", "Cymbal", "FX"],
        },
    },
    "808 Trap / Hip-Hop": {
        "name_prefix": "808 TRAP",
        "keywords": ["trap", "808", "hiphop", "hip-hop", "drill", "sub", "boom", "atlant", "urban"],
        "pad_priority": {
            "BD": ["Kick", "Bass"],
            "SD": ["Snare"],
            "LT": ["Bass", "Tom"],
            "MT": ["Perc", "Tom"],
            "HT": ["Perc", "Rim"],
            "RS": ["Rim", "Perc"],
            "HC": ["Clap"],
            "CH": ["Closed Hat"],
            "OH": ["Open Hat"],
            "CC": ["Cymbal"],
            "RC": ["Voice", "FX", "Cymbal"],
        },
    },
    "House / 909": {
        "name_prefix": "HOUSE",
        "keywords": ["house", "deep", "funky", "disco", "garage", "groove", "909", "soul"],
        "pad_priority": {
            "BD": ["Kick"],
            "SD": ["Snare"],
            "LT": ["Tom", "Bass"],
            "MT": ["Tom", "Perc"],
            "HT": ["Tom", "Perc"],
            "RS": ["Rim", "Perc"],
            "HC": ["Clap"],
            "CH": ["Closed Hat"],
            "OH": ["Open Hat"],
            "CC": ["Cymbal"],
            "RC": ["Cymbal", "Perc"],
        },
    },
    "Lo-Fi / Chillhop": {
        "name_prefix": "LO-FI",
        "keywords": ["lofi", "lo-fi", "chill", "dusty", "warm", "tape", "vinyl", "jazz"],
        "pad_priority": {
            "BD": ["Kick"],
            "SD": ["Snare", "Rim"],
            "LT": ["Tom", "Bass"],
            "MT": ["Perc", "Tom"],
            "HT": ["Perc", "Rim"],
            "RS": ["Rim", "Perc"],
            "HC": ["Clap", "Rim"],
            "CH": ["Closed Hat"],
            "OH": ["Open Hat"],
            "CC": ["Cymbal", "FX"],
            "RC": ["FX", "Cymbal"],
        },
    },
    "Electro / Breaks": {
        "name_prefix": "ELECTRO",
        "keywords": ["electro", "break", "breaks", "breakbeat", "808", "funk", "robot", "miami"],
        "pad_priority": {
            "BD": ["Kick"],
            "SD": ["Snare"],
            "LT": ["Tom", "Bass"],
            "MT": ["Perc", "Synth"],
            "HT": ["Synth", "Perc"],
            "RS": ["Rim"],
            "HC": ["Clap"],
            "CH": ["Closed Hat"],
            "OH": ["Open Hat"],
            "CC": ["Cymbal"],
            "RC": ["Cymbal", "FX"],
        },
    },
}

GENRE_CHOICES = list(GENRE_PRESETS.keys())


def generate_smart_kit(
    items: List[LibraryItem],
    genre: str = "Techno / Acid",
    machine: str = "TR-8S",
    random_seed: Optional[int] = None,
) -> KitData:
    """Auto-assemble a cohesive, balanced TR-8S or TR-6S drum kit for a chosen genre.

    Selects matching Kick, Snare, Hats, Claps, Toms, and Percussion from scanned library samples.
    Pads without a direct match reuse an imported library sample; no synthesized tones are added.
    """
    preset = GENRE_PRESETS.get(genre, GENRE_PRESETS["Techno / Acid"])
    rng = random.Random(random_seed)
    keywords: List[str] = preset.get("keywords", [])
    priorities: Dict[str, List[str]] = preset.get("pad_priority", {})

    pad_defs = TR6S_PADS if "6" in machine.upper() else TR8S_PADS
    slots: List[PadSlot] = []

    # Filter available audio items (exclude kit files)
    audio_items = [it for it in items if not it.is_kit_file and os.path.isfile(it.path)]
    if not audio_items:
        raise ValueError(
            "No imported WAV/AIFF/FLAC/MP3/OGG/Opus/M4A/AAC/WMA samples are available."
        )

    # Map category_label to list of items
    cat_to_items: Dict[str, List[LibraryItem]] = {}
    for it in audio_items:
        cat_to_items.setdefault(it.category_label, []).append(it)

    used_paths = set()

    for idx, pdef in enumerate(pad_defs):
        pid = pdef[0]
        desired_cats = priorities.get(pid, [pdef[1]])
        chosen_item: Optional[LibraryItem] = None

        # Gather candidate items from desired categories
        candidates: List[LibraryItem] = []
        for cat in desired_cats:
            for it in cat_to_items.get(cat, []):
                if it.path not in used_paths:
                    candidates.append(it)

        if candidates:
            def score_item(it: LibraryItem) -> int:
                text = (it.name + " " + it.rel_path).lower()
                return sum(2 for kw in keywords if kw in text)

            scored = [(score_item(it), it) for it in candidates]
            max_score = max(s for s, _ in scored)
            top_candidates = [it for s, it in scored if s == max_score]
            chosen_item = rng.choice(top_candidates)
            used_paths.add(chosen_item.path)
        elif audio_items:
            chosen_item = rng.choice(audio_items)

        loaded_audio = False
        if chosen_item:
            try:
                pcm, sr = load_audio_file(chosen_item.path, target_rate=STANDARD_RATE)
                name = chosen_item.name[:16]
                slot = PadSlot(
                    pad_id=pid,
                    name=name,
                    audio=pcm,
                    sample_rate=sr,
                    category=chosen_item.roland_category,
                    color=idx % 12,
                )
                loaded_audio = True
            except Exception:
                loaded_audio = False

        if not loaded_audio:
            slot = PadSlot(
                pad_id=pid,
                name="",
                audio=None,
                sample_rate=STANDARD_RATE,
                category=0,
                color=pdef[4],
            )
        slots.append(slot)

    kit_name = f"{preset.get('name_prefix', 'SMART')} {machine.replace('-', '')}"
    empty_pads = [i + 1 for i, slot in enumerate(slots) if not slot.is_user_sample]
    if empty_pads:
        raise ValueError(
            f"Could not load imported samples for pads {', '.join(str(i) for i in empty_pads)}."
        )
    return KitData(name=kit_name, machine="TR-6S" if "6" in machine.upper() else "TR-8S", slots=slots)

