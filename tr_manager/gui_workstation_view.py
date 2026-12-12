"""Combined workstation presentation facade."""

from __future__ import annotations

from .gui_pad_view import PadViewMixin
from .gui_workstation_builder import WorkstationBuilderMixin


class WorkstationViewMixin(WorkstationBuilderMixin, PadViewMixin):
    pass
