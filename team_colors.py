"""
Team color management.

Edit team_colors.json to add or change team colors.
Colors are hex strings like "#FF0000". Case-insensitive team name lookup.
Unknown teams fall back to gray (#888888).
"""

import json
import os

_JSON_PATH = os.path.join(os.path.dirname(__file__), "team_colors.json")
_PRESETS_DIR = os.path.join(os.path.dirname(__file__), "presets")

_DEFAULTS = {
    "OneTime": "#FF8C00",
    "Leviosso Sports Art": "#1E90FF",
    "StarGoat GP": "#00C850",
    "Flow Force": "#FF6400",
    "Rapid Motorsport": "#DC143C",
    "Scuderia Paracarro": "#00C8D2",
    "Mayhem Racing": "#B432C8",
    "Rykar Auto": "#F0C800",
    "Lynx Racing": "#E61E64",
}

_DEFAULT_COLOR = "#888888"
_colors_cache: dict[str, str] | None = None  # lowercased keys, invalidated on save


def _ensure_json():
    """Create team_colors.json with defaults if it doesn't exist."""
    if not os.path.exists(_JSON_PATH):
        with open(_JSON_PATH, "w", encoding="utf-8") as f:
            json.dump(_DEFAULTS, f, indent=2)
        print(f"Created default team_colors.json at {_JSON_PATH}")


def load_colors() -> dict[str, str]:
    """Return dict of {team_name_lower: hex_color}. Result is cached in memory."""
    global _colors_cache
    if _colors_cache is not None:
        return _colors_cache
    _ensure_json()
    with open(_JSON_PATH, "r", encoding="utf-8") as f:
        raw = json.load(f)
    _colors_cache = {k.lower(): v for k, v in raw.items()}
    return _colors_cache


def load_colors_raw() -> dict[str, str]:
    """Return the raw {TeamName: hex_color} dict preserving original case."""
    _ensure_json()
    with open(_JSON_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_colors(colors: dict[str, str]) -> None:
    """Write {TeamName: hex_color} dict to team_colors.json and invalidate cache."""
    global _colors_cache
    _colors_cache = None
    with open(_JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(colors, f, indent=2, ensure_ascii=False)


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    r, g, b = bytes.fromhex(hex_color.lstrip("#"))
    return (r, g, b)


def get_team_color(team_name: str) -> tuple[int, int, int]:
    """Return RGB tuple for the given team name."""
    colors = load_colors()
    hex_color = colors.get(team_name.lower().strip(), _DEFAULT_COLOR)
    return _hex_to_rgb(hex_color)


# ── Preset management ─────────────────────────────────────────────────────────

def list_presets() -> list[str]:
    """Return sorted list of saved preset names."""
    if not os.path.isdir(_PRESETS_DIR):
        return []
    return sorted(f.removesuffix(".json") for f in os.listdir(_PRESETS_DIR) if f.endswith(".json"))


def load_preset(name: str) -> dict[str, str]:
    """Load a preset by name and return its colors dict."""
    path = os.path.join(_PRESETS_DIR, name + ".json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_preset(name: str, colors: dict[str, str]) -> None:
    """Save colors dict as a named preset."""
    os.makedirs(_PRESETS_DIR, exist_ok=True)
    path = os.path.join(_PRESETS_DIR, name + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(colors, f, indent=2, ensure_ascii=False)
