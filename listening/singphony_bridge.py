"""Bridge to open generated MusicXML drafts directly in Singphony's tuner."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

DEFAULT_SINGPHONY_DIR = Path(__file__).resolve().parent.parent.parent / "singphony"


def open_in_singphony_tuner(
    musicxml_path: Path,
    singphony_dir: Path | None = None,
) -> None:
    """Launch Singphony's `tools/tune_song.py` against the generated MusicXML file."""
    base_dir = (singphony_dir or DEFAULT_SINGPHONY_DIR).resolve()
    tuner = base_dir / "tools" / "tune_song.py"
    if not tuner.exists():
        raise FileNotFoundError(f"找不到 Singphony 微調工具：{tuner}")

    print(f"🎼 開啟 Singphony 微調工具：{tuner}")
    subprocess.run([sys.executable, str(tuner), str(musicxml_path.resolve())], check=True)
