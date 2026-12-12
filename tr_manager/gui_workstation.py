"""Combined workstation GUI mixin facade."""

from __future__ import annotations

from .gui_kit import KitGuiMixin
from .gui_library import LibraryGuiMixin
from .gui_sample_editor import SampleEditorGuiMixin
from .gui_workstation_view import WorkstationViewMixin


class WorkstationGuiMixin(
    KitGuiMixin,
    SampleEditorGuiMixin,
    LibraryGuiMixin,
    WorkstationViewMixin,
):
    pass
