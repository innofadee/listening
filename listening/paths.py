"""Shared path resolution for writable user data (supports read-only Nix store)."""

from __future__ import annotations

import os
from pathlib import Path


def get_data_dir(root_dir: Path) -> Path:
    """Return writable data root (uses ~/.local/share/listening when root_dir is read-only)."""
    env_data = os.environ.get("LISTENING_DATA_DIR")
    if env_data:
        return Path(env_data).expanduser()
    if str(root_dir).startswith("/nix/store") or not os.access(root_dir, os.W_OK):
        return Path.home() / ".local" / "share" / "listening"
    return root_dir


def get_songs_dir(root_dir: Path) -> Path:
    """Return writable songs directory."""
    env_songs = os.environ.get("LISTENING_SONGS_DIR")
    if env_songs:
        return Path(env_songs).expanduser()
    return get_data_dir(root_dir) / "songs"


def resolve_audio_path(rel_or_abs: str, root_dir: Path, state_path: Path | None = None) -> Path:
    """Resolve an audio path stored in pianoroll.json against data_dir, state_path, or root_dir."""
    p = Path(rel_or_abs)
    if p.is_absolute():
        return p
    for base in (get_data_dir(root_dir), root_dir):
        cand = (base / p).resolve()
        if cand.exists():
            return cand
    if state_path is not None:
        cand = (state_path.parent / p.name).resolve()
        if cand.exists():
            return cand
    return (get_data_dir(root_dir) / p).resolve()
