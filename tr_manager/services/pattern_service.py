"""Pattern file operations."""

from __future__ import annotations

from typing import Dict

from ..format_t8p_t6p import (
    PatternData,
    convert_pattern_machine,
    read_pattern_file,
    write_pattern_file,
)
from ..library import export_pattern_to_sd_card, export_pattern_sd_zip


class PatternService:
    def open(self, path: str) -> PatternData:
        return read_pattern_file(path)

    def save(self, path: str, pattern: PatternData) -> tuple[str, str]:
        if not path.lower().endswith((".t8p", ".t6p")):
            path += pattern.extension
        return write_pattern_file(path, pattern)

    def convert(self, pattern: PatternData, target_machine: str) -> PatternData:
        return convert_pattern_machine(pattern, target_machine)

    def create(self, machine: str = "TR-8S", name: str = "USER PTN") -> PatternData:
        return PatternData(machine=machine, name=name[:16])

    def export_to_sd(self, sd_dir: str, pattern: PatternData) -> Dict[str, object]:
        return export_pattern_to_sd_card(sd_dir, pattern)

    def export_zip(self, output_zip_path: str, pattern: PatternData) -> Dict[str, object]:
        return export_pattern_sd_zip(output_zip_path, pattern)
