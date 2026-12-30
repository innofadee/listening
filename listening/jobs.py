"""Shared background job runner and song project status helpers."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import threading
from pathlib import Path

from listening.paths import get_data_dir


class JobRunner:
    """Run a single background CLI job at a time with live log capture and cancellation."""

    def __init__(self, root_dir: Path | None = None) -> None:
        self.root_dir = root_dir or Path(__file__).resolve().parent.parent
        self.lock = threading.Lock()
        self.running = False
        self.label = ""
        self.log = ""
        self.last_error = False
        self.current_proc: subprocess.Popen | None = None
        self.cancelled = False

    def start_background(self, label: str, cmd: list[str]) -> tuple[bool, str]:
        with self.lock:
            if self.running:
                return False, f"目前正在執行：{self.label}"
            self.running = True
            self.cancelled = False
            self.label = label
            self.last_error = False
            self.log = f"$ {' '.join(cmd)}\n"

        def _worker() -> None:
            try:
                run_cwd = self.root_dir
                if str(run_cwd).startswith("/nix/store/"):
                    run_cwd = get_data_dir(self.root_dir)
                    run_cwd.mkdir(parents=True, exist_ok=True)
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    errors="replace",
                    cwd=str(run_cwd),
                    start_new_session=True,
                )
                with self.lock:
                    self.current_proc = proc
                assert proc.stdout is not None
                for line in proc.stdout:
                    with self.lock:
                        self.log = (self.log + line)[-16000:]
                rc = proc.wait()
                with self.lock:
                    if self.cancelled:
                        self.log += "\n--- 已取消 ---\n"
                        self.last_error = False
                    else:
                        self.log += f"\n--- 結束 (exit code {rc}) ---\n"
                        self.last_error = rc != 0
            except Exception as exc:
                with self.lock:
                    self.log += f"\n錯誤：{exc}\n"
                    self.last_error = True
            finally:
                with self.lock:
                    self.current_proc = None
                    self.running = False

        threading.Thread(target=_worker, daemon=True).start()
        return True, "started"

    def cancel(self) -> bool:
        with self.lock:
            proc = self.current_proc
            if not self.running or proc is None:
                return False
            self.cancelled = True
            self.log += "\n正在取消工作...\n"
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass
        return True

    def _parse_progress(self, log: str, label: str) -> tuple[int | None, str]:
        pct: int | None = None
        text = f"正在執行：{label}"
        m_stage = re.findall(r"===\s*\[(\d+)/(\d+)\]\s*([^=]+)===", log)
        if m_stage:
            cur, tot, msg = int(m_stage[-1][0]), int(m_stage[-1][1]), m_stage[-1][2].strip()
            pct = int(round(((cur - 0.5) / max(1, tot)) * 100))
            text = f"階段 {cur}/{tot}：{msg}"
        m_pct = re.findall(r"(\d{1,3}(?:\.\d+)?)%", log[-800:])
        if m_pct and not m_stage:
            pct = max(0, min(100, int(float(m_pct[-1]))))
        return pct, text

    def snapshot(self) -> dict:
        with self.lock:
            pct, ptxt = self._parse_progress(self.log, self.label) if self.running else (None, "")
            return {
                "running": self.running,
                "label": self.label,
                "log": self.log,
                "lastError": self.last_error,
                "progressPct": pct,
                "progressText": ptxt,
            }


def list_songs(songs_dir: Path) -> list[str]:
    """Return sorted song project slugs under `songs_dir`."""
    if not songs_dir.exists():
        return []
    return sorted(p.name for p in songs_dir.iterdir() if p.is_dir())


def step_status(songs_dir: Path, slug: str) -> dict[str, bool]:
    """Return completion flags for each pipeline artifact of `slug`."""
    if not slug:
        return {}
    base = songs_dir / slug
    return {
        "fetch": (base / "source.wav").exists(),
        "muscriptor": (base / "muscriptor.mid").exists(),
        "analyze": (base / f"{slug}.analysis.json").exists(),
        "separate": (base / "demucs" / "htdemucs_ft" / "source" / "vocals.wav").exists(),
        "bars": (base / f"{slug}-bars.json").exists(),
        "roll": (base / f"{slug}-pianoroll.json").exists(),
    }
