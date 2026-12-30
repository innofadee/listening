"""Shared path resolution for writable user data (supports read-only Nix store)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path


def get_data_dir(root_dir: Path | None = None) -> Path:
    """Return writable user data root (defaults to ~/.local/share/listening, never the git repo)."""
    env_data = os.environ.get("LISTENING_DATA_DIR")
    if env_data:
        return Path(env_data).expanduser()
    xdg_data = os.environ.get("XDG_DATA_HOME")
    if xdg_data:
        return Path(xdg_data).expanduser() / "listening"
    return Path.home() / ".local" / "share" / "listening"


def get_songs_dir(root_dir: Path | None = None) -> Path:
    """Return writable songs directory."""
    env_songs = os.environ.get("LISTENING_SONGS_DIR")
    if env_songs:
        return Path(env_songs).expanduser()
    return get_data_dir(root_dir) / "songs"


def get_venv_dir(root_dir: Path) -> Path:
    """Return the ML virtualenv directory, checking user data dir and repo dir."""
    candidates: list[Path] = []
    for var in ("LISTENING_VENV_DIR", "VENV_DIR"):
        val = os.environ.get(var)
        if val:
            candidates.append(Path(val).expanduser())
    data_dir = get_data_dir(root_dir)
    candidates.extend([
        data_dir / "venv",
        data_dir / ".venv",
        root_dir / ".venv",
        root_dir / "venv",
    ])
    for cand in candidates:
        if (cand / "bin" / "python").exists():
            return cand
    return data_dir / "venv"


def open_folder_in_file_manager(target: Path) -> tuple[bool, str, str]:
    """Open a directory in luciole (falling back to xdg-open)."""
    opener = shutil.which("luciole") or shutil.which("xdg-open")
    if not opener:
        return False, "", "找不到 luciole 或 xdg-open"
    target.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(
        [opener, str(target)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return True, Path(opener).name, str(target.name)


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


def flake_ref(root_dir: Path) -> str:
    """Return a Nix flake reference for root_dir, handling /nix/store/<pkg>/... subpaths."""
    parts = root_dir.parts
    if len(parts) >= 4 and parts[1] == "nix" and parts[2] == "store":
        store_root = Path(*parts[:4])
        sub = root_dir.relative_to(store_root)
        if sub.parts:
            return f"path:{store_root}?dir={sub.as_posix()}"
    return f"path:{root_dir}"
