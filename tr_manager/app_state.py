"""Shared application state primitives."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .format_t8k_t6k import KitData
from .format_t8p_t6p import PatternData


@dataclass
class AppSettings:
    machine: str = "TR-8S"
    library_roots: List[str] = field(default_factory=list)
    sd_path: str = ""
    theme: str = "ASCII Dark"
    favorite_samples: List[str] = field(default_factory=list)
    library_tags: Dict[str, List[str]] = field(default_factory=dict)
    auto_recovery: bool = True
    auto_rescan: bool = True
    confirm_usb_transfer: bool = True
    interface_scale: int = 100
    high_contrast: bool = False
    recent_projects: List[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, value: Dict[str, object]) -> "AppSettings":
        configured_roots = (
            [
                str(v)
                for v in value.get("library_roots", [])
                if isinstance(v, str) and str(v).strip()
            ]
            if isinstance(value.get("library_roots", []), list)
            else []
        )
        library_roots = configured_roots[-1:] if configured_roots else []
        return cls(
            machine=str(value.get("machine", "TR-8S")),
            library_roots=library_roots,
            sd_path=str(value.get("sd_path", "") or ""),
            theme=str(value.get("theme", "ASCII Dark")),
            favorite_samples=[
                str(v) for v in value.get("favorite_samples", []) if isinstance(v, str)
            ],
            library_tags={
                str(path): [str(tag) for tag in tags]
                for path, tags in value.get("library_tags", {}).items()
                if isinstance(tags, list)
            }
            if isinstance(value.get("library_tags", {}), dict)
            else {},
            auto_recovery=bool(value.get("auto_recovery", True)),
            auto_rescan=bool(value.get("auto_rescan", True)),
            confirm_usb_transfer=bool(value.get("confirm_usb_transfer", True)),
            interface_scale=max(75, min(150, int(value.get("interface_scale", 100)))),
            high_contrast=bool(value.get("high_contrast", False)),
            recent_projects=[
                str(v) for v in value.get("recent_projects", []) if isinstance(v, str)
            ],
        )

    def to_dict(self) -> Dict[str, object]:
        configured_roots = [
            str(path)
            for path in self.library_roots
            if isinstance(path, str) and str(path).strip()
        ]
        library_roots = configured_roots[-1:]
        return {
            "machine": self.machine,
            "library_roots": library_roots,
            "sd_path": self.sd_path,
            "theme": self.theme,
            "favorite_samples": self.favorite_samples,
            "library_tags": self.library_tags,
            "auto_recovery": self.auto_recovery,
            "auto_rescan": self.auto_rescan,
            "confirm_usb_transfer": self.confirm_usb_transfer,
            "interface_scale": self.interface_scale,
            "high_contrast": self.high_contrast,
            "recent_projects": self.recent_projects,
        }


@dataclass
class ProjectState:
    kit: KitData
    pattern: PatternData
    active_project_path: Optional[str] = None
    active_kit_path: Optional[str] = None
    active_pattern_path: Optional[str] = None
    kit_dirty: bool = False
    pattern_dirty: bool = False
    selected_pad: int = 0
