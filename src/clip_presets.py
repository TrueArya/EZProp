"""Local named presets for source settings (never publishing settings)."""

import json
import re
from dataclasses import asdict
from pathlib import Path

from filelock import FileLock, Timeout

from pipeline import ASPECT_RATIOS, ClipSettings, ExportSettings, RESOLUTIONS, SOURCE_FRAMINGS, write_json

MAX_PRESETS = 24
MAX_BYTES = 32768
# Source-level choices only. Per-clip export layouts and output paths don't belong here.
FRAMINGS = SOURCE_FRAMINGS


def normalize_name(value):
    if not isinstance(value, str):
        raise ValueError("Enter a preset name.")
    label = " ".join(value.split())
    if not 1 <= len(label) <= 40 or not any(c.isalnum() for c in label) or not all(
        c.isalnum() or c in " -_" for c in label
    ):
        raise ValueError("Use 1 to 40 letters, numbers, spaces, hyphens or underscores.")
    return label


def normalize_settings(value):
    if not isinstance(value, dict) or not all(isinstance(value.get(k), dict) for k in ("clips", "export")):
        raise ValueError("Preset settings are incomplete.")
    try:
        clip = ClipSettings(**value["clips"])
        export = ExportSettings.from_saved(value["export"])
    except (TypeError, ValueError) as exc:
        raise ValueError("Preset settings are invalid.") from exc
    if (
        type(clip.minimum) is not int or type(clip.maximum) is not int
        or not 5 <= clip.minimum < clip.maximum <= 120
        or type(clip.count) is not int or not 1 <= clip.count <= 20
        or not isinstance(clip.ideology, str)
    ):
        raise ValueError("Choose a clip length range with two different limits and a valid clip count.")
    if (
        not isinstance(export.resolution, str) or export.resolution not in RESOLUTIONS
        or not isinstance(export.aspect, str) or export.aspect not in ASPECT_RATIOS
        or export.framing not in FRAMINGS
        or type(export.font_size) is not int or not 32 <= export.font_size <= 72
        or type(export.bottom_margin) is not int or not 5 <= round(export.bottom_margin / 12.8) <= 45
        or any(type(flag) is not bool for flag in (export.captions, export.speaker_colors, export.auto_speaker_colors))
        or not all(isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", color) for color in (
            export.text_color, export.highlight_color, export.first_speaker_color, export.second_speaker_color
        ))
    ):
        raise ValueError("Preset picture or caption settings are invalid.")
    return {"clips": asdict(clip), "export": asdict(export)}


def preset_path():
    from workspace import storage

    return storage() / "clip-presets.json"


def read_presets(path):
    path = Path(path)
    if not path.exists() and not path.is_symlink():
        return {}
    try:
        if path.is_symlink() or not path.is_file():
            raise ValueError
        with path.open(encoding="utf-8") as stream:
            raw = stream.read(MAX_BYTES + 1)
        value = json.loads(raw) if len(raw) <= MAX_BYTES else None
        if not isinstance(value, dict) or len(value) > MAX_PRESETS:
            raise ValueError
        normalized = {}
        for label, settings in value.items():
            name = normalize_name(label)
            if name != label or name.casefold() in normalized:
                raise ValueError
            normalized[name.casefold()] = {"name": name, **normalize_settings(settings)}
        return normalized
    except (OSError, ValueError) as exc:
        raise ValueError("Saved presets could not be read. They have not been changed.") from exc


def change_preset(path, operation, name, settings=None, *, expected=None):
    """Atomically update a named preset without overwriting a concurrent edit."""
    label = normalize_name(name)
    key = label.casefold()
    if operation not in {"create", "replace", "delete"}:
        raise ValueError("Unknown preset action.")
    values = normalize_settings(settings) if operation != "delete" else None
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(path.with_suffix(".lock"))).acquire(timeout=2):
            presets = read_presets(path)
            current = presets.get(key)
            if operation == "create":
                if current is not None:
                    raise ValueError("That name is already used. Choose another name, or replace the existing preset.")
                if len(presets) >= MAX_PRESETS:
                    raise ValueError(f"Delete a preset before saving more than {MAX_PRESETS}.")
                presets[key] = {"name": label, **values}
            elif current is None or current != expected:
                raise ValueError("This preset changed. Review the current version before trying again.")
            elif operation == "replace":
                presets[key] = {"name": current["name"], **values}
            else:
                del presets[key]
            saved = {item["name"]: {k: item[k] for k in ("clips", "export")}
                     for _, item in sorted(presets.items())}
            write_json(path, saved)
    except Timeout as exc:
        raise ValueError("Presets are busy. Try again.") from exc
    except OSError as exc:
        raise ValueError("EZProp could not save the presets.") from exc
