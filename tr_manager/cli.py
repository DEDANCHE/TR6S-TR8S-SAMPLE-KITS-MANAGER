"""Command-line interface and launcher for Roland TR-6S & TR-8S Sample & Kits Manager."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List, Optional

from .format_t8k_t6k import (
    CATEGORIES,
)
from .library import (
    GENRE_CHOICES,
)
from .usb_midi import TRHardwareError, list_midi_ports
from .services import KitService, LibraryService, PatternService, UsbService


_KIT_SERVICE = KitService()
_PATTERN_SERVICE = PatternService()
_LIBRARY_SERVICE = LibraryService()
_USB_SERVICE = UsbService()


def hardware_slot_number(value: str) -> int:
    try:
        slot = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("slot must be an integer from 1 to 128") from exc
    if not 1 <= slot <= 128:
        raise argparse.ArgumentTypeError("slot must be between 1 and 128")
    return slot


def cmd_info(args: argparse.Namespace) -> int:
    kit = _KIT_SERVICE.open(args.kit_file)
    if getattr(args, "json", False):
        print(json.dumps({
            "file": args.kit_file,
            "machine": kit.machine,
            "name": kit.name,
            "extension": kit.extension,
            "pad_count": kit.pad_count,
            "user_samples": kit.user_sample_count,
            "total_allocated_bytes": kit.total_allocated_bytes,
            "total_allocated_blocks": kit.total_allocated_blocks,
            "pads": [
                {
                    "index": i,
                    "pad_id": slot.pad_id,
                    "name": slot.name,
                    "user_sample": slot.is_user_sample,
                    "sample_rate": slot.sample_rate,
                    "channels": slot.channels,
                    "duration_seconds": slot.duration_seconds,
                    "allocated_blocks": slot.allocated_blocks,
                }
                for i, slot in enumerate(kit.slots[: kit.pad_count])
            ],
        }, indent=2, ensure_ascii=False))
        return 0
    print(f"File:         {args.kit_file}")
    print(f"Machine:      {kit.machine} ({kit.extension})")
    print(f"Kit Name:     {kit.name}")
    print(f"User Samples: {kit.user_sample_count} / {kit.pad_count}")
    print(
        f"Total Memory: {kit.total_allocated_blocks} block(s) "
        f"({kit.total_allocated_bytes // 1024} KB / {kit.total_allocated_bytes / (1024 * 1024):.2f} MB)"
    )
    print("-" * 72)
    print(f"{'#':<3} {'Pad':<4} {'Type':<6} {'Name':<18} {'Rate':<8} {'Ch':<6} {'Duration':<9} {'Memory'}")
    print("-" * 72)
    for i, s in enumerate(kit.slots[: kit.pad_count]):
        if s.is_user_sample:
            cat_str = CATEGORIES[max(0, min(len(CATEGORIES) - 1, s.category))]
            print(
                f"{i + 1:<3} {s.pad_id:<4} {'USER':<6} {s.name:<18} {s.sample_rate:<8} "
                f"{s.channels:<6} {s.duration_seconds:>6.2f}s   {s.allocated_blocks} blk ({s.allocated_bytes // 1024} KB) [{cat_str}]"
            )
        else:
            print(f"{i + 1:<3} {s.pad_id:<4} {'EMPTY':<6} {'':<18} {'-':<8} {'-':<6} {'-':<9} 0 blk")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    machine = "TR-6S" if "6" in args.machine.upper() else "TR-8S"
    try:
        kit = _KIT_SERVICE.build_from_folder(
            args.folder,
            machine=machine,
            name=args.name or "USER KIT",
            mono=bool(args.mono),
            rate_22k=bool(args.rate_22k),
            fit_one_block=bool(args.fit_1block),
            normalize=bool(args.normalize),
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    out_path = args.output
    if not out_path:
        out_path = f"{kit.name.strip().replace(' ', '_')}{kit.extension}"
    elif not out_path.lower().endswith((".t8k", ".t6k")):
        out_path += kit.extension

    k_path, t_path = _KIT_SERVICE.save(out_path, kit)
    print(f"Built {kit.machine} kit: {k_path}")
    print(f"Companion manifest:   {t_path}")
    print(
        f"Loaded {kit.user_sample_count} sample(s) using {kit.total_allocated_blocks} block(s) "
        f"({kit.total_allocated_bytes / (1024 * 1024):.2f} MB)."
    )
    return 0


def cmd_extract(args: argparse.Namespace) -> int:
    out_dir = args.output or (os.path.splitext(args.kit_file)[0] + "_WAVS")
    wavs = _LIBRARY_SERVICE.extract_kit_samples(args.kit_file, out_dir)
    print(f"Extracted {len(wavs)} WAV file(s) to {out_dir}:")
    for w in wavs:
        print(f"  - {w}")
    return 0


def cmd_convert(args: argparse.Namespace) -> int:
    input_items = args.input_file if isinstance(args.input_file, list) else [args.input_file]
    files_to_convert: List[str] = []

    for item in input_items:
        if os.path.isdir(item):
            for fname in sorted(os.listdir(item)):
                if fname.lower().endswith((".t8k", ".t6k")) and not fname.startswith("._"):
                    files_to_convert.append(os.path.join(item, fname))
        elif os.path.isfile(item):
            files_to_convert.append(item)
        else:
            print(f"Error: File or directory not found: {item}", file=sys.stderr)
            return 1

    if not files_to_convert:
        print("Error: No .t8k or .t6k kit files found to convert.", file=sys.stderr)
        return 1

    is_batch = len(files_to_convert) > 1 or (len(input_items) == 1 and os.path.isdir(input_items[0]))
    out_dir: Optional[str] = None
    if is_batch and args.output:
        out_dir = args.output
        os.makedirs(out_dir, exist_ok=True)

    for in_path in files_to_convert:
        src = _KIT_SERVICE.open(in_path)
        target = "TR-6S" if src.machine == "TR-8S" else "TR-8S"
        if args.machine:
            target = "TR-6S" if "6" in args.machine.upper() else "TR-8S"
        converted = _KIT_SERVICE.convert(src, target)

        if is_batch and out_dir:
            base_name = os.path.splitext(os.path.basename(in_path))[0]
            out_file = os.path.join(out_dir, f"{base_name}{converted.extension}")
        elif is_batch:
            out_file = os.path.splitext(in_path)[0] + converted.extension
        else:
            out_file = args.output or (os.path.splitext(in_path)[0] + converted.extension)

        k_path, t_path = _KIT_SERVICE.save(out_file, converted)
        print(f"Converted {src.machine} ({src.extension}) -> {converted.machine} ({converted.extension}):")
        print(f"  - {k_path}")
        print(f"  - {t_path}")
    return 0


def cmd_sd_export(args: argparse.Namespace) -> int:
    kit = _KIT_SERVICE.open(args.kit_file)
    res = _LIBRARY_SERVICE.export_kit_to_sd(
        args.sd_dir,
        kit,
        also_export_wav_samples=bool(args.export_wavs),
    )
    print(f"Exported {kit.machine} kit to SD card:")
    print(f"  - Kit File: {res['kit_path']}")
    print(f"  - Manifest: {res['txt_path']}")
    print(f"  - WAVs:     {len(res['wav_paths'])} file(s)")
    return 0


def cmd_sd_backup(args: argparse.Namespace) -> int:
    res = _LIBRARY_SERVICE.backup_sd(
        args.sd_dir,
        target_backup_dir=args.output_dir,
        machine=args.machine,
    )
    print(f"Backed up {res['manifest']['machine']} SD card:")
    print(f"  - Archive:     {res['archive_path']}")
    print(f"  - Kit Files:   {res['kit_count']}")
    print(f"  - WAV Samples: {res['sample_count']}")
    print(f"  - Total Files: {res['file_count']}")
    print(f"  - Total Size:  {res['total_bytes'] / (1024 * 1024):.2f} MB")
    return 0


def cmd_sd_restore(args: argparse.Namespace) -> int:
    res = _LIBRARY_SERVICE.restore_sd(
        args.backup_zip,
        args.sd_dir,
        target_machine=args.machine,
    )
    print(f"Restored SD card backup for {res['machine']} to {res['device_root']}:")
    print(f"  - Restored Files:   {res['restored_count']}")
    print(f"  - Kit Files:        {len(res['restored_kits'])}")
    print(f"  - WAV Samples:      {len(res['restored_samples'])}")
    return 0


def cmd_sd_zip(args: argparse.Namespace) -> int:
    kit = _KIT_SERVICE.open(args.kit_file)
    out_zip = args.output or f"{kit.name.strip().replace(' ', '_')}_SD.zip"
    res = _LIBRARY_SERVICE.export_ready_zip(
        out_zip,
        kit,
        also_export_wav_samples=not args.no_wavs,
    )
    print(f"Exported ready-to-extract SD card ZIP archive:")
    print(f"  - Archive:  {res['zip_path']}")
    print(f"  - Machine:  {res['machine']}")
    print(f"  - Samples:  {res['wav_count']} WAV file(s)")
    return 0


def cmd_smart_kit(args: argparse.Namespace) -> int:
    machine = "TR-6S" if "6" in args.machine.upper() else "TR-8S"
    items = []
    if args.folder and os.path.isdir(args.folder):
        items = _LIBRARY_SERVICE.scan([args.folder])
    kit = _LIBRARY_SERVICE.generate_smart_kit(
        items,
        genre=args.genre,
        machine=machine,
    )
    out_path = args.output
    if not out_path:
        out_path = f"{kit.name.strip().replace(' ', '_')}{kit.extension}"
    elif not out_path.lower().endswith((".t8k", ".t6k")):
        out_path += kit.extension

    try:
        k_path, t_path = _KIT_SERVICE.save(out_path, kit)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"Generated smart kit ({args.genre}) for {kit.machine}:")
    print(f"  - Kit File: {k_path}")
    print(f"  - Manifest: {t_path}")
    print(
        f"  - Samples:  {kit.user_sample_count} / {kit.pad_count} pads "
        f"({kit.total_allocated_blocks} blocks, {kit.total_allocated_bytes / (1024 * 1024):.2f} MB)"
    )
    return 0


def cmd_usb_ports(_args: argparse.Namespace) -> int:
    ports = list_midi_ports()
    if getattr(_args, "json", False):
        print(json.dumps(ports, indent=2, ensure_ascii=False))
        return 0
    print("MIDI Input Ports:")
    for p in ports["inputs"] or ["  (none)"]:
        print(f"  - {p}")
    print("MIDI Output Ports:")
    for p in ports["outputs"] or ["  (none)"]:
        print(f"  - {p}")
    return 0


def cmd_usb_send(args: argparse.Namespace) -> int:
    kit = _KIT_SERVICE.open(args.kit_file)
    slot_idx = int(args.slot) - 1
    try:
        if getattr(args, "dry_run", False):
            plan = _USB_SERVICE.preflight(kit, slot_idx)
            if getattr(args, "json", False):
                print(json.dumps({"dry_run": True, "preflight": plan}, indent=2, ensure_ascii=False))
            else:
                print(
                    "USB Upload Preflight:\n"
                    f"  Machine: {plan['machine']}\n"
                    f"  Destination: Slot {plan['slot_number']} ({plan['kit_name']})\n"
                    f"  New Samples: {', '.join(plan['uploaded_pads']) or '(none)'}\n"
                    f"  Reused Samples: {', '.join(plan['reused_pads']) or '(none)'}\n"
                    f"  New Sample Bytes: {plan['new_sample_bytes']:,}\n"
                    f"  Free Bytes: {plan['free_bytes']:,}\n"
                    f"  Largest Contiguous Block: {plan['longest_free']:,} bytes\n"
                    f"  Free Tone Slots: {plan['free_tones']}"
                )
            if not plan["sufficient_memory"] or not plan["sufficient_tone_slots"]:
                return 1
            return 0
        status_cb = None if getattr(args, "json", False) else lambda m: print(f"  {m}")
        res = _USB_SERVICE.upload(kit, slot_idx, status_cb=status_cb)
        if getattr(args, "json", False):
            print(json.dumps({
                "machine": kit.machine,
                "slot": slot_idx,
                "slot_number": slot_idx + 1,
                "kit_name": kit.name,
                "uploaded_samples": res["uploaded_samples"],
                "reused_samples": res["reused_samples"],
            }, indent=2, ensure_ascii=False))
            return 0
        print(
            f"Successfully uploaded '{kit.name}' to {kit.machine} slot {slot_idx + 1} "
            f"(new samples: {res['uploaded_samples']}, reused: {res['reused_samples']})."
        )
    except TRHardwareError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_pattern_info(args: argparse.Namespace) -> int:
    ptn = _PATTERN_SERVICE.open(args.pattern_file)
    if getattr(args, "json", False):
        print(json.dumps({
            "file": args.pattern_file,
            "machine": ptn.machine,
            "name": ptn.name,
            "extension": ptn.extension,
            "bpm": ptn.bpm,
            "shuffle": ptn.shuffle,
            "kit_index": ptn.kit_index,
            "active_steps": ptn.active_step_count,
        }, indent=2, ensure_ascii=False))
        return 0
    print(f"File:            {args.pattern_file}")
    print(f"Machine:         {ptn.machine} ({ptn.extension})")
    print(f"Pattern Name:    {ptn.name}")
    print(f"BPM / Shuffle:   {ptn.bpm:.1f} BPM / {ptn.shuffle:+d}")
    print(f"Kit Slot:        {ptn.kit_index + 1}")
    print(f"Active Triggers: {ptn.active_step_count}")
    return 0


def cmd_pattern_convert(args: argparse.Namespace) -> int:
    src = _PATTERN_SERVICE.open(args.pattern_file)
    target = "TR-6S" if src.machine == "TR-8S" else "TR-8S"
    if args.machine:
        target = "TR-6S" if "6" in args.machine.upper() else "TR-8S"
    converted = _PATTERN_SERVICE.convert(src, target)
    out_file = args.output or (os.path.splitext(args.pattern_file)[0] + converted.extension)
    p_path, t_path = _PATTERN_SERVICE.save(out_file, converted)
    print(f"Converted {src.machine} ({src.extension}) -> {converted.machine} ({converted.extension}):")
    print(f"  - {p_path}")
    print(f"  - {t_path}")
    return 0


def cmd_pattern_sd_export(args: argparse.Namespace) -> int:
    ptn = _PATTERN_SERVICE.open(args.pattern_file)
    res = _PATTERN_SERVICE.export_to_sd(args.sd_dir, ptn)
    print(f"Exported {ptn.machine} pattern to SD card:")
    print(f"  - Pattern:  {res['pattern_path']}")
    print(f"  - Manifest: {res['txt_path']}")
    return 0


def cmd_pattern_sd_zip(args: argparse.Namespace) -> int:
    ptn = _PATTERN_SERVICE.open(args.pattern_file)
    out_zip = args.output or f"{ptn.name.strip().replace(' ', '_')}_PTN_SD.zip"
    res = _PATTERN_SERVICE.export_zip(out_zip, ptn)
    print(f"Exported pattern SD card ZIP archive:")
    print(f"  - Archive: {res['zip_path']}")
    print(f"  - Machine: {res['machine']}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tr-manager",
        description="Roland TR-8S (.t8k) & TR-6S (.t6k) Sample & Kits Manager (macOS, Windows, Linux)",
    )
    sub = parser.add_subparsers(dest="command")

    p_gui = sub.add_parser("gui", help="Launch the desktop graphical interface (default)")
    p_gui.add_argument(
        "file",
        nargs="*",
        default=None,
        help="Optional .t8k/.t6k kit file, audio file(s), or sample folder to open on launch",
    )

    p_info = sub.add_parser("info", help="Inspect a .t8k or .t6k kit file")
    p_info.add_argument("kit_file", help="Path to .t8k or .t6k file")
    p_info.add_argument("--json", action="store_true", help="Emit machine-readable JSON")

    p_build = sub.add_parser("build", help="Build a .t8k or .t6k kit from a folder of audio samples")
    p_build.add_argument("--machine", default="TR-8S", choices=["TR-8S", "TR-6S", "tr-8s", "tr-6s"])
    p_build.add_argument("--name", default="USER KIT", help="Kit name (up to 16 ASCII chars)")
    p_build.add_argument("--folder", required=True, help="Folder containing WAV/AIFF/FLAC samples")
    p_build.add_argument("--output", help="Output .t8k or .t6k path")
    p_build.add_argument("--mono", action="store_true", help="Convert stereo samples to mono")
    p_build.add_argument("--rate-22k", action="store_true", help="Store samples at 22.05 kHz (halves size)")
    p_build.add_argument("--fit-1block", action="store_true", help="Fit samples into 1 hardware block (128 KB)")
    p_build.add_argument("--normalize", action="store_true", help="Peak-normalize samples to 0 dBFS")

    p_ext = sub.add_parser("extract", help="Extract embedded WAV samples from a .t8k or .t6k file")
    p_ext.add_argument("kit_file", help="Path to .t8k or .t6k file")
    p_ext.add_argument("--output", help="Directory to write extracted .wav files")

    p_conv = sub.add_parser("convert", help="Convert kit file(s) between TR-8S (.t8k) and TR-6S (.t6k)")
    p_conv.add_argument("input_file", nargs="+", help="Input .t8k/.t6k kit file(s) or folder")
    p_conv.add_argument("--machine", help="Target machine (TR-8S or TR-6S)")
    p_conv.add_argument("--output", help="Output file path (single file) or directory (batch mode)")

    p_sd = sub.add_parser("sd-export", help="Export a .t8k/.t6k kit to an SD card directory structure")
    p_sd.add_argument("kit_file", help="Input .t8k or .t6k file")
    p_sd.add_argument("sd_dir", help="SD card root directory")
    p_sd.add_argument("--export-wavs", action="store_true", help="Also copy 16-bit WAV samples into SAMPLE/")

    p_sdz = sub.add_parser("sd-zip", help="Package a kit into a ready-to-extract SD card ZIP archive")
    p_sdz.add_argument("kit_file", help="Input .t8k or .t6k file")
    p_sdz.add_argument("--output", help="Optional output .zip archive path")
    p_sdz.add_argument("--no-wavs", action="store_true", help="Do not include extracted WAV samples in SAMPLE/")

    p_sdb = sub.add_parser("sd-backup", help="Create a timestamped full backup archive of an SD card")
    p_sdb.add_argument("sd_dir", help="SD card root directory")
    p_sdb.add_argument("--output-dir", help="Optional directory to save the backup .zip file")
    p_sdb.add_argument("--machine", default="TR-8S", choices=["TR-8S", "TR-6S", "tr-8s", "tr-6s"])

    p_sdr = sub.add_parser("sd-restore", help="Restore a Roland SD card backup zip archive")
    p_sdr.add_argument("backup_zip", help="Path to .zip backup archive")
    p_sdr.add_argument("sd_dir", help="Destination SD card root directory")
    p_sdr.add_argument("--machine", choices=["TR-8S", "TR-6S", "tr-8s", "tr-6s"])

    p_sk = sub.add_parser("smart-kit", help="Auto-assemble a balanced drum kit for a genre")
    p_sk.add_argument("--genre", default="Techno / Acid", choices=GENRE_CHOICES)
    p_sk.add_argument("--machine", default="TR-8S", choices=["TR-8S", "TR-6S", "tr-8s", "tr-6s"])
    p_sk.add_argument("--folder", help="Optional sample folder to pull sounds from")
    p_sk.add_argument("--output", help="Output .t8k or .t6k path")

    p_usb_ports = sub.add_parser("usb-ports", help="List available USB MIDI input and output ports")
    p_usb_ports.add_argument("--json", action="store_true", help="Emit machine-readable JSON")

    p_usb = sub.add_parser("usb-send", help="Send a .t8k or .t6k kit to TR-8S or TR-6S over USB MIDI")
    p_usb.add_argument("kit_file", help="Path to .t8k or .t6k file")
    p_usb.add_argument(
        "--slot",
        type=hardware_slot_number,
        default=1,
        help="Destination kit slot (1..128)",
    )
    p_usb.add_argument("--dry-run", action="store_true", help="Check memory and sample reuse without modifying hardware")
    p_usb.add_argument("--json", action="store_true", help="Emit machine-readable JSON")

    p_pi = sub.add_parser("pattern-info", help="Inspect a .t8p or .t6p pattern file")
    p_pi.add_argument("pattern_file", help="Path to .t8p or .t6p file")
    p_pi.add_argument("--json", action="store_true", help="Emit machine-readable JSON")

    p_pc = sub.add_parser("pattern-convert", help="Convert a pattern between TR-8S (.t8p) and TR-6S (.t6p)")
    p_pc.add_argument("pattern_file", help="Input .t8p or .t6p file")
    p_pc.add_argument("--machine", help="Target machine (TR-8S or TR-6S)")
    p_pc.add_argument("--output", help="Output pattern path")

    p_psd = sub.add_parser("pattern-sd-export", help="Export a .t8p/.t6p pattern to an SD card directory")
    p_psd.add_argument("pattern_file", help="Input .t8p or .t6p file")
    p_psd.add_argument("sd_dir", help="SD card root directory")

    p_psdz = sub.add_parser("pattern-sd-zip", help="Package a pattern into a ready-to-extract SD card ZIP archive")
    p_psdz.add_argument("pattern_file", help="Input .t8p or .t6p file")
    p_psdz.add_argument("--output", help="Optional output .zip archive path")

    raw_argv = [a for a in (sys.argv[1:] if argv is None else argv) if not a.startswith("-psn_")]
    known_subcommands = {
        "gui",
        "info",
        "build",
        "extract",
        "convert",
        "sd-export",
        "sd-backup",
        "sd-restore",
        "sd-zip",
        "smart-kit",
        "usb-ports",
        "usb-send",
        "pattern-info",
        "pattern-convert",
        "pattern-sd-export",
        "pattern-sd-zip",
    }
    if raw_argv and raw_argv[0] not in known_subcommands and not raw_argv[0].startswith("-"):
        raw_argv = ["gui"] + raw_argv

    args = parser.parse_args(raw_argv)

    try:
        if args.command in (None, "gui"):
            raw_files = getattr(args, "file", None)
            if isinstance(raw_files, list):
                initial_arg = raw_files[0] if len(raw_files) == 1 else (raw_files if raw_files else None)
            else:
                initial_arg = raw_files
            try:
                from .gui_qt import launch_qt
                return launch_qt(initial_file=initial_arg)
            except ImportError:
                print("Error: PySide6 is required for the GUI. Install with: pip install '.[qt]'",
                      file=sys.stderr)
                return 1
        if args.command == "info":
            return cmd_info(args)
        if args.command == "build":
            return cmd_build(args)
        if args.command == "extract":
            return cmd_extract(args)
        if args.command == "convert":
            return cmd_convert(args)
        if args.command == "sd-export":
            return cmd_sd_export(args)
        if args.command == "sd-backup":
            return cmd_sd_backup(args)
        if args.command == "sd-restore":
            return cmd_sd_restore(args)
        if args.command == "sd-zip":
            return cmd_sd_zip(args)
        if args.command == "smart-kit":
            return cmd_smart_kit(args)
        if args.command == "usb-ports":
            return cmd_usb_ports(args)
        if args.command == "usb-send":
            return cmd_usb_send(args)
        if args.command == "pattern-info":
            return cmd_pattern_info(args)
        if args.command == "pattern-convert":
            return cmd_pattern_convert(args)
        if args.command == "pattern-sd-export":
            return cmd_pattern_sd_export(args)
        if args.command == "pattern-sd-zip":
            return cmd_pattern_sd_zip(args)
    except (ValueError, FileNotFoundError, OSError, TRHardwareError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
