"""Library discovery and duplicate/folder operations."""

from __future__ import annotations

from typing import Callable, Dict, List, Optional

from ..library import (
    LibraryItem,
    find_duplicate_library_items,
    scan_library_roots,
    smart_assign_files_to_pads,
    generate_smart_kit,
    extract_kit_samples_to_wav,
    export_kit_to_sd_card,
    export_sd_card_ready_zip,
    backup_sd_card,
    restore_sd_card,
)


class LibraryService:
    def scan(
        self,
        roots: List[str],
        tags_by_path: Optional[Dict[str, List[str]]] = None,
        *,
        progress: Callable[[str, int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> List[LibraryItem]:
        return scan_library_roots(
            roots, tags_by_path, progress=progress, is_cancelled=is_cancelled
        )

    def duplicates(self, items: List[LibraryItem]) -> List[LibraryItem]:
        return find_duplicate_library_items(items)

    def smart_assign(self, paths: List[str], machine: str = "TR-8S") -> Dict[int, str]:
        return smart_assign_files_to_pads(paths, machine)

    def generate_smart_kit(self, items: List[LibraryItem], genre: str, machine: str = "TR-8S", random_seed=None):
        return generate_smart_kit(items, genre=genre, machine=machine, random_seed=random_seed)

    def extract_kit_samples(self, kit_path: str, output_dir: str) -> List[str]:
        return extract_kit_samples_to_wav(kit_path, output_dir)

    def export_kit_to_sd(self, sd_dir: str, kit, also_export_wav_samples: bool = False) -> Dict[str, object]:
        return export_kit_to_sd_card(sd_dir, kit, also_export_wav_samples)

    def export_ready_zip(self, output_zip_path: str, kit, also_export_wav_samples: bool = True) -> Dict[str, object]:
        return export_sd_card_ready_zip(output_zip_path, kit, also_export_wav_samples)

    def backup_sd(self, sd_dir: str, target_backup_dir=None, machine: str = "TR-8S") -> Dict[str, object]:
        return backup_sd_card(sd_dir, target_backup_dir=target_backup_dir, machine=machine)

    def restore_sd(self, backup_zip: str, sd_dir: str, target_machine: str = "TR-8S") -> Dict[str, object]:
        return restore_sd_card(backup_zip, sd_dir, target_machine=target_machine)
