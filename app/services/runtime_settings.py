import json
from pathlib import Path
from typing import Any

from app.config import settings

SETTINGS_FILENAME = "settings.json"
EDITABLE_FIELDS = {
    "processor_driver",
    "whisper_model",
    "force_cpu",
    "gotify_url",
    "gotify_token",
    "modal_endpoint_url",
    "modal_auth_token",
    "gemini_api_key",
    "auto_promote_min_score",
}
SECRET_FIELDS = {"gotify_token", "modal_auth_token", "gemini_api_key"}


def _settings_path() -> Path:
    return settings.config_dir / SETTINGS_FILENAME


def _legacy_settings_path() -> Path:
    return settings.staging_dir / SETTINGS_FILENAME


def load_runtime_settings() -> None:
    """Apply persisted settings.json overrides onto the global settings object."""
    path = _settings_path()
    legacy = _legacy_settings_path()
    if not path.is_file() and legacy.is_file():
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(legacy.read_text(encoding="utf-8"), encoding="utf-8")
            path.chmod(0o600)
            legacy.unlink()
        except OSError:
            path = legacy

    if not path.is_file():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return
    for key, val in data.items():
        if key in EDITABLE_FIELDS and hasattr(settings, key):
            setattr(settings, key, val)


def save_runtime_settings(updates: dict[str, Any]) -> None:
    """Persist runtime overrides to staging_dir/settings.json and apply in memory."""
    path = _settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    current: dict[str, Any] = {}
    if path.is_file():
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            current = {}

    for key, val in updates.items():
        if key not in EDITABLE_FIELDS:
            continue
        if key in SECRET_FIELDS and (val is None or str(val).strip() == ""):
            continue
        current[key] = val
        setattr(settings, key, val)

    path.write_text(json.dumps(current, indent=2), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass


def get_public_settings() -> dict[str, Any]:
    """Return current settings with secret tokens masked."""
    return {
        "processor_driver": settings.processor_driver,
        "whisper_model": settings.whisper_model,
        "force_cpu": settings.force_cpu,
        "gotify_url": settings.gotify_url,
        "gotify_token_set": bool(settings.gotify_token.strip()),
        "modal_endpoint_url": settings.modal_endpoint_url,
        "modal_auth_token_set": bool(settings.modal_auth_token.strip()),
        "gemini_api_key_set": bool(settings.gemini_api_key.strip()),
        "auto_promote_min_score": settings.auto_promote_min_score,
    }
