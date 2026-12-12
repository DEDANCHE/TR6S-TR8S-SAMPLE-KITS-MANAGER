"""Combined pattern GUI facade."""

from __future__ import annotations

from .gui_pattern_controller import PatternControllerMixin
from .gui_pattern_view import PatternViewMixin


class PatternGuiMixin(PatternControllerMixin, PatternViewMixin):
    pass
