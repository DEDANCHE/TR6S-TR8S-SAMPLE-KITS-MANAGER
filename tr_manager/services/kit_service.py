"""Kit file and in-memory kit operations."""

from __future__ import annotations

import os
from typing import Optional

from ..format_t8k_t6k import (
    KitData,
    convert_kit_machine,
    read_kit_file,
    write_kit_file,
)
from ..audio import (
    STANDARD_RATE,
    SUPPORTED_AUDIO_EXTENSIONS,
    SampleEditParams,
    load_audio_file,
    process_sample_audio,
)
from ..library import classify_sample_path, smart_assign_files_to_pads


class KitService:
    def open(self, path: str) -> KitData:
        return read_kit_file(path)

    def save(self, path: str, kit: KitData) -> tuple[str, Optional[str]]:
        if not kit.is_complete:
            raise ValueError(
                f"A {kit.extension} kit requires samples on all "
                f"{kit.pad_count} pads ({kit.user_sample_count} loaded)."
            )
        actual_extension = os.path.splitext(path)[1].lower()
        if actual_extension in (".t8k", ".t6k") and actual_extension != kit.extension:
            raise ValueError(
                f"Cannot save a {kit.machine} kit with the '{actual_extension}' extension; "
                f"use {kit.extension}."
            )
        if not path.lower().endswith((".t8k", ".t6k")):
            path += kit.extension
        return write_kit_file(path, kit, write_companion_txt=True)

    def convert(
        self,
        kit: KitData,
        target_machine: str,
        allow_partial: bool = False,
    ) -> KitData:
        return convert_kit_machine(
            kit, target_machine, allow_partial=allow_partial
        )

    def create(self, machine: str = "TR-8S", name: str = "USER KIT") -> KitData:
        return KitData(machine=machine, name=name[:16])

    def fill_empty_pads(self, kit: KitData, source_audio) -> int:
        """Fill empty pads with a caller-provided PadSlot-like source."""
        filled = 0
        for slot in kit.slots[: kit.pad_count]:
            if slot.is_user_sample:
                continue
            slot.name = source_audio.name
            slot.audio = source_audio.audio.copy()
            slot.sample_rate = source_audio.sample_rate
            slot.category = source_audio.category
            slot.color = source_audio.color
            filled += 1
        return filled

    @staticmethod
    def companion_path(path: str) -> str:
        return os.path.splitext(path)[0] + ".txt"

    def build_from_folder(
        self,
        folder: str,
        machine: str = "TR-8S",
        name: str = "USER KIT",
        mono: bool = False,
        fit_one_block: bool = False,
        normalize: bool = False,
    ) -> KitData:
        if not os.path.isdir(folder):
            raise FileNotFoundError(f"Folder not found: {folder}")
        files = [
            os.path.join(folder, f)
            for f in sorted(os.listdir(folder))
            if os.path.splitext(f)[1].lower() in SUPPORTED_AUDIO_EXTENSIONS
            and not f.startswith("._")
        ]
        if not files:
            raise ValueError(
                "No WAV/AIFF/FLAC/MP3/OGG/Opus/M4A/AAC/WMA files found in "
                f"{folder}"
            )

        kit = self.create(machine, name)
        mapping = smart_assign_files_to_pads(files, machine)
        params = SampleEditParams(
            mono=mono,
            fit_one_block=fit_one_block,
            normalize=normalize,
        )

        for pad_idx, file_path in mapping.items():
            arr, sr = load_audio_file(file_path, target_rate=STANDARD_RATE)
            pcm, out_sr = process_sample_audio(arr, sr, params)
            _, roland_cat, _ = classify_sample_path(file_path)
            slot = kit.slots[pad_idx]
            slot.name = os.path.splitext(os.path.basename(file_path))[0][:16]
            slot.audio = pcm
            slot.sample_rate = out_sr
            slot.category = roland_cat

        populated = [slot for slot in kit.slots if slot.is_user_sample]
        if populated:
            for pad_idx, slot in enumerate(kit.slots):
                if not slot.is_user_sample:
                    source = populated[pad_idx % len(populated)]
                    slot.name = source.name
                    slot.audio = source.audio.copy()
                    slot.sample_rate = source.sample_rate
                    slot.category = source.category
        return kit
