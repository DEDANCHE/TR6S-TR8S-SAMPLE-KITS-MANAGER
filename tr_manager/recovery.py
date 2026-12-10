"""Recovery snapshots and recent-project persistence for the desktop GUI."""

from __future__ import annotations

import base64
import binascii
import json
import os
import time
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

from .library import get_app_config_dir


def _safe_json(value: Any) -> Any:
    if isinstance(value, bytes):
        return {"__bytes__": base64.b64encode(value).decode("ascii")}
    if is_dataclass(value):
        return _safe_json(asdict(value))
    if hasattr(value, "tolist"):
        return value.tolist()
    if isinstance(value, (list, tuple)):
        return [_safe_json(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _safe_json(v) for k, v in value.items()}
    return value


def _encode_kit_for_recovery(kit: Any) -> dict[str, Any]:
    """Encode an all-user-sample kit for recovery."""
    if kit.user_sample_count != kit.pad_count:
        raise ValueError("Recovery snapshots require every kit pad to contain an imported user sample.")
    slots = []
    for slot in kit.slots:
        audio = None
        if slot.audio is not None:
            arr = slot.audio
            if hasattr(arr, "astype"):
                arr16 = arr.astype("<i2", copy=False)
                audio = {
                    "shape": list(arr16.shape),
                    "bytes": base64.b64encode(arr16.tobytes()).decode("ascii"),
                }
        slots.append({
            "pad_id": slot.pad_id,
            "name": slot.name,
            "audio": audio,
            "sample_rate": int(slot.sample_rate),
            "category": int(slot.category),
            "color": int(slot.color),
            "level": int(slot.level),
            "pan": int(slot.pan),
            "tune": int(slot.tune),
            "decay": int(slot.decay),
        })
    kit_body = kit.kit_body
    return {
        "format": "tr-manager-kit-recovery-v1",
        "machine": kit.machine,
        "name": kit.name,
        "slots": slots,
        "kit_body": base64.b64encode(kit_body).decode("ascii") if kit_body is not None else None,
        "devid": base64.b64encode(kit.devid).decode("ascii"),
        "base_address": int(kit.base_address),
    }


def _decode_kit_from_recovery(payload: dict[str, Any]) -> Any | None:
    try:
        import numpy as np
        from .format_t8k_t6k import KitData, PadSlot

        slots = []
        for item in payload["slots"]:
            audio = None
            encoded_audio = item.get("audio")
            if encoded_audio is not None:
                shape = tuple(int(v) for v in encoded_audio["shape"])
                raw = base64.b64decode(encoded_audio["bytes"], validate=True)
                audio = np.frombuffer(raw, dtype="<i2").reshape(shape)
            slots.append(PadSlot(
                pad_id=item["pad_id"],
                name=item["name"],
                audio=audio,
                sample_rate=int(item["sample_rate"]),
                category=int(item["category"]),
                color=int(item["color"]),
                level=int(item["level"]),
                pan=int(item["pan"]),
                tune=int(item["tune"]),
                decay=int(item["decay"]),
            ))
        kit_body = base64.b64decode(payload["kit_body"], validate=True) if payload.get("kit_body") else None
        devid = base64.b64decode(payload["devid"], validate=True)
        kit = KitData(
            machine=payload["machine"],
            name=payload["name"],
            slots=slots,
            kit_body=kit_body,
            devid=devid,
            base_address=int(payload["base_address"]),
        )
        if kit.user_sample_count != kit.pad_count:
            raise ValueError("Recovery data contains an empty kit pad.")
        return kit
    except (OSError, json.JSONDecodeError) as exc:
        try:
            from .diagnostics import log_exception
            log_exception("recovery_load_failed", exc)
        except Exception:
            pass
        return None


class ProjectRecovery:
    def __init__(self, interval_seconds: float = 30.0) -> None:
        self.interval_seconds = interval_seconds
        self.enabled = True
        self.recovery_dir = Path(get_app_config_dir()) / "recovery"
        try:
            self.recovery_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            self.enabled = False
        self._last_save = 0.0

    def save_snapshot(self, kit: Any = None, pattern: Any = None, extra: dict[str, Any] | None = None) -> str | None:
        if not self.enabled:
            return None
        now = time.monotonic()
        if now - self._last_save < self.interval_seconds:
            return None
        kit_payload: Any = None
        pattern_payload: Any = None
        if kit is not None:
            try:
                from .format_t8k_t6k import serialize_kit
                try:
                    kit_payload = {"binary": base64.b64encode(serialize_kit(kit)[0]).decode("ascii")}
                except ValueError:
                    kit_payload = _encode_kit_for_recovery(kit)
            except (ValueError, OSError, binascii.Error) as exc:
                try:
                    from .diagnostics import log_exception
                    log_exception("recovery_kit_encode_failed", exc)
                except Exception:
                    pass
                kit_payload = _safe_json(kit)
        if pattern is not None:
            try:
                from .format_t8p_t6p import serialize_pattern
                pattern_payload = {"binary": base64.b64encode(serialize_pattern(pattern)[0]).decode("ascii")}
            except (ValueError, OSError, binascii.Error) as exc:
                try:
                    from .diagnostics import log_exception
                    log_exception("recovery_pattern_encode_failed", exc)
                except Exception:
                    pass
                pattern_payload = _safe_json(pattern)
        payload = {
            "saved_at": time.time(),
            "kit": kit_payload,
            "pattern": pattern_payload,
            "extra": _safe_json(extra or {}),
        }
        path = self.recovery_dir / "latest.json"
        tmp = path.with_suffix(".json.tmp")
        try:
            tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass
            return None
        self._last_save = now
        return str(path)

    def force_snapshot(self, kit: Any = None, pattern: Any = None, extra: dict[str, Any] | None = None) -> str:
        self._last_save = 0.0
        result = self.save_snapshot(kit, pattern, extra)
        return result or str(self.recovery_dir / "latest.json")

    def load_latest(self) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        path = self.recovery_dir / "latest.json"
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
            try:
                from .diagnostics import log_exception
                log_exception("recovery_payload_read_failed", exc)
            except Exception:
                pass
            return None

    def clear(self) -> None:
        if not self.enabled:
            return
        path = self.recovery_dir / "latest.json"
        try:
            path.unlink()
        except (FileNotFoundError, OSError):
            pass

    def decode_kit(self, payload: dict[str, Any] | None) -> Any | None:
        if not payload:
            return None
        if payload.get("format") == "tr-manager-kit-recovery-v1":
            return _decode_kit_from_recovery(payload)
        if "binary" not in payload:
            return None
        try:
            from .format_t8k_t6k import read_kit_bytes
            return read_kit_bytes(base64.b64decode(payload["binary"], validate=True))
        except (binascii.Error, OSError, ValueError) as exc:
            try:
                from .diagnostics import log_exception
                log_exception("recovery_kit_decode_failed", exc)
            except Exception:
                pass
            return None

    def decode_pattern(self, payload: dict[str, Any] | None) -> Any | None:
        if not payload or "binary" not in payload:
            return None
        try:
            from .format_t8p_t6p import read_pattern_bytes
            return read_pattern_bytes(base64.b64decode(payload["binary"], validate=True))
        except (binascii.Error, OSError, ValueError) as exc:
            try:
                from .diagnostics import log_exception
                log_exception("recovery_pattern_decode_failed", exc)
            except Exception:
                pass
            return None


def update_recent_projects(settings: dict[str, Any], path: str, limit: int = 12) -> dict[str, Any]:
    normalized = os.path.abspath(path)
    recent = [str(p) for p in settings.get("recent_projects", []) if str(p) != normalized]
    recent.insert(0, normalized)
    settings["recent_projects"] = recent[:limit]
    return settings
