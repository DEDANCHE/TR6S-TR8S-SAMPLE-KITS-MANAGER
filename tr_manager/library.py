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
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from .io_utils import atomic_write_bytes, atomic_write_json, atomic_write_zip, atomic_write_zip_sources

from .audio import (
    STANDARD_RATE,
    SUPPORTED_AUDIO_EXTENSIONS,
    get_audio_duration,
    load_audio_file,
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


def scan_library_roots(
    roots: List[str],
    tags_by_path: Optional[Dict[str, List[str]]] = None,
) -> List[LibraryItem]:
    """Scan a list of folders or files for audio samples and .t8k/.t6k kit files."""
    items: List[LibraryItem] = []
    seen_paths = set()
    cache_path = os.path.join(get_app_config_dir(), "library_index.json")
    cache: Dict[str, object] = {}
    if os.path.isfile(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as handle:
                cache = json.load(handle)
        except (json.JSONDecodeError, OSError) as exc:
            cache = {}
            try:
                os.replace(cache_path, cache_path + ".corrupt")
            except OSError:
                pass
            from .diagnostics import log_exception
            log_exception("library_cache_read_failed", exc, cache_path=cache_path)
    updated_cache: Dict[str, object] = {}

    for root in roots:
        if not os.path.exists(root):
            continue
        if os.path.isfile(root):
            walk_iter = [(os.path.dirname(root), [], [os.path.basename(root)])]
            base_dir = os.path.dirname(root)
        else:
            walk_iter = os.walk(root)
            base_dir = root

        for dirpath, dirnames, filenames in walk_iter:
            dirnames.sort()
            for fname in sorted(filenames):
                if fname.startswith("._") or fname.startswith("."):
                    continue
                full_path = os.path.abspath(os.path.join(dirpath, fname))
                norm_key = os.path.normcase(full_path)
                if norm_key in seen_paths:
                    continue
                ext = os.path.splitext(fname)[1].lower()
                rel = os.path.relpath(full_path, base_dir)

                if ext in SUPPORTED_AUDIO_EXTENSIONS:
                    seen_paths.add(norm_key)
                    label, roland_cat, _ = classify_sample_path(full_path)
                    try:
                        stat = os.stat(full_path)
                    except OSError:
                        continue
                    cache_key = norm_key
                    cached = cache.get(cache_key)
                    cache_identity = [stat.st_size, int(stat.st_mtime_ns)]
                    cache_hit_valid = False
                    if isinstance(cached, dict) and cached.get("identity") == cache_identity:
                        try:
                            with open(full_path, "rb") as handle:
                                opened_stat = os.fstat(handle.fileno())
                                opened_identity = [opened_stat.st_size, int(opened_stat.st_mtime_ns)]
                                opened_checksum = hashlib.sha256(
                                    handle.read()
                                ).hexdigest()
                                path_stat = os.stat(full_path)
                                path_identity = [path_stat.st_size, int(path_stat.st_mtime_ns)]
                            cache_hit_valid = (
                                opened_identity == cache_identity
                                and path_identity == cache_identity
                                and opened_checksum == str(cached.get("checksum", ""))
                            )
                            if cache_hit_valid:
                                dur = float(cached.get("duration_sec", 0.0))
                                checksum = str(cached.get("checksum", ""))
                        except (FileNotFoundError, OSError):
                            continue
                    if not cache_hit_valid:
                        try:
                            dur = get_audio_duration(full_path)
                            with open(full_path, "rb") as handle:
                                checksum = hashlib.sha256(handle.read()).hexdigest()
                            latest_stat = os.stat(full_path)
                            cache_identity = [
                                latest_stat.st_size,
                                int(latest_stat.st_mtime_ns),
                            ]
                        except (FileNotFoundError, OSError):
                            continue
                    updated_cache[cache_key] = {
                        "identity": cache_identity,
                        "duration_sec": dur,
                        "category_label": label,
                        "roland_category": roland_cat,
                        "checksum": checksum,
                    }
                    items.append(
                        LibraryItem(
                            path=full_path,
                            rel_path=rel,
                            name=os.path.splitext(fname)[0],
                            category_label=label,
                            roland_category=roland_cat,
                            duration_sec=dur,
                            is_kit_file=False,
                            checksum=checksum,
                            tags=tuple(sorted(set(tags_by_path.get(norm_key, []) if tags_by_path else []))),
                        )
                    )
                elif ext in (".t8k", ".t6k"):
                    seen_paths.add(norm_key)
                    try:
                        stat = os.stat(full_path)
                    except OSError:
                        continue
                    updated_cache[norm_key] = {
                        "identity": [stat.st_size, int(stat.st_mtime_ns)],
                        "category_label": "Kits (.t8k/.t6k)",
                        "duration_sec": 0.0,
                        "checksum": "",
                    }
                    items.append(
                        LibraryItem(
                            path=full_path,
                            rel_path=rel,
                            name=os.path.splitext(fname)[0],
                            category_label="Kits (.t8k/.t6k)",
                            roland_category=0,
                            duration_sec=0.0,
                            is_kit_file=True,
                        )
                    )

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
            save_wav_file(out_wav, slot.audio, slot.sample_rate)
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
    paths = resolve_sd_card_paths(sd_dir, kit.machine)
    safe_kit_name = re.sub(r'[<>:"/\\|?*\s]+', "_", kit.name.strip() or "USER_KIT")
    kit_name = safe_kit_name
    suffix = 2
    kit_file_path = os.path.join(paths["kit_dir"], f"{kit_name}{kit.extension}")
    kit_txt_path = os.path.splitext(kit_file_path)[0] + ".txt"
    while os.path.exists(kit_file_path) or os.path.exists(kit_txt_path):
        kit_name = f"{safe_kit_name}_{suffix}"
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
                safe_sname = re.sub(r'[<>:"/\\|?*]+', "_", slot.name.strip() or slot.pad_id)
                base_name = f"{slot.pad_id}_{safe_sname}".strip("_")
                wav_name = f"{base_name}.wav"
                suffix = 2
                while wav_name.casefold() in used_names:
                    wav_name = f"{base_name}_{suffix}.wav"
                    suffix += 1
                wav_path = os.path.join(paths["sample_dir"], wav_name)
                save_wav_file(wav_path, slot.audio, slot.sample_rate)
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
    safe_kit_name = re.sub(r'[<>:"/\\|?*\s]+', "_", kit.name.strip() or "USER_KIT")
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
                safe_sname = re.sub(r'[<>:"/\\|?*]+', "_", slot.name.strip() or slot.pad_id)
                wav_filename = f"{idx + 1:02d}_{slot.pad_id}_{safe_sname}.wav"
                wav_bytes = encode_wav_bytes(slot.audio, slot.sample_rate)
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
        raise ValueError("No imported WAV/AIFF/FLAC samples are available.")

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

