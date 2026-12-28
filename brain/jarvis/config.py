"""Load the one config.toml used by both processes."""

import os
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def _expand(value):
    if isinstance(value, str):
        return os.path.expanduser(os.path.expandvars(value))
    if isinstance(value, list):
        return [_expand(item) for item in value]
    if isinstance(value, dict):
        return {key: _expand(item) for key, item in value.items()}
    return value


def load(path=None):
    config_path = Path(path) if path else ROOT / "config.toml"
    with config_path.open("rb") as handle:
        data = tomllib.load(handle)
    return _expand(data)


def folder_map(config):
    folders = config.get("folders", {})
    platform = "windows" if os.name == "nt" else "linux"
    merged = dict(folders)
    merged.update(folders.get(platform, {}))
    return {
        key: value
        for key, value in merged.items()
        if isinstance(value, str) and not key.startswith(platform)
    }
