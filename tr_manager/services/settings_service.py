"""Application settings repository."""

from __future__ import annotations

from typing import Dict

from ..app_state import AppSettings
from ..library import load_app_settings, save_app_settings


class SettingsService:
    def load(self) -> AppSettings:
        return AppSettings.from_dict(load_app_settings())

    def save(self, settings: AppSettings) -> None:
        save_app_settings(settings.to_dict())

    def update(self, settings: AppSettings, values: Dict[str, object]) -> AppSettings:
        merged = settings.to_dict()
        merged.update(values)
        updated = AppSettings.from_dict(merged)
        self.save(updated)
        return updated
