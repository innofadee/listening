"""Audio acquisition (local file / YouTube via yt-dlp) and Demucs stem separation."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse


@dataclass
class PreparedAudio:
    source_wav: Path
    vocals_wav: Path
    accompaniment_wav: Path
    title: str


def is_url(value: str) -> bool:
    parsed = urlparse(value.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _require_tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"找不到系統工具 `{name}`，請確認已安裝或先執行 `nix develop`。")
    return path


def download_youtube_audio(url: str, work_dir: Path) -> tuple[Path, str]:
    """Download audio from a YouTube (or yt-dlp supported) URL as 44.1kHz stereo WAV."""
    yt_dlp = _require_tool("yt-dlp")
    _require_tool("ffmpeg")
    work_dir.mkdir(parents=True, exist_ok=True)

    title_proc = subprocess.run(
        [yt_dlp, "--no-playlist", "--get-title", url],
        capture_output=True,
        text=True,
        check=False,
    )
    title = title_proc.stdout.strip().splitlines()[0] if title_proc.returncode == 0 and title_proc.stdout.strip() else "untitled"

    out_template = str(work_dir / "source.%(ext)s")
    subprocess.run(
        [
            yt_dlp,
            "--no-playlist",
            "-x",
            "--audio-format",
            "wav",
            "--postprocessor-args",
            "ffmpeg:-ar 44100 -ac 2",
            "-o",
            out_template,
            url,
        ],
        check=True,
    )
    wav_path = work_dir / "source.wav"
    if not wav_path.exists():
        candidates = sorted(work_dir.glob("source.*"))
        if not candidates:
            raise RuntimeError("yt-dlp 下載完成但找不到音訊輸出檔。")
        return convert_to_wav(candidates[0], wav_path), title
    return wav_path, title


def convert_to_wav(input_path: Path, output_wav: Path, sample_rate: int = 44100) -> Path:
    """Convert any audio/video file to PCM WAV using ffmpeg."""
    ffmpeg = _require_tool("ffmpeg")
    if not input_path.exists():
        raise FileNotFoundError(f"找不到音訊檔：{input_path}")
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-i",
            str(input_path),
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            str(sample_rate),
            "-ac",
            "2",
            str(output_wav),
        ],
        check=True,
        capture_output=True,
    )
    return output_wav


def separate_stems_demucs(
    source_wav: Path,
    work_dir: Path,
    model: str = "htdemucs",
    device: str = "auto",
) -> tuple[Path, Path]:
    """Separate vocals and accompaniment using Demucs (`--two-stems=vocals`)."""
    stems_root = work_dir / "demucs"
    stems_root.mkdir(parents=True, exist_ok=True)

    cmd = [
        "demucs",
        "--two-stems=vocals",
        "-n",
        model,
        "-o",
        str(stems_root),
    ]
    if device != "auto":
        cmd.extend(["-d", device])
    cmd.append(str(source_wav))

    if not shutil.which("demucs"):
        # Fallback to `python -m demucs`
        import sys

        cmd = [sys.executable, "-m", *cmd]

    subprocess.run(cmd, check=True)

    model_dir = stems_root / model / source_wav.stem
    vocals = model_dir / "vocals.wav"
    no_vocals = model_dir / "no_vocals.wav"
    if not vocals.exists() or not no_vocals.exists():
        raise RuntimeError(f"Demucs 完成，但找不到分離音軌：{model_dir}")
    return vocals, no_vocals


def prepare_audio(
    source: str,
    work_dir: Path,
    title_override: str | None = None,
    separate: bool = True,
    demucs_model: str = "htdemucs",
    device: str = "auto",
) -> PreparedAudio:
    """Acquire audio (local or URL) and optionally separate vocals/accompaniment."""
    work_dir.mkdir(parents=True, exist_ok=True)
    if is_url(source):
        source_wav, detected_title = download_youtube_audio(source, work_dir)
    else:
        input_path = Path(source).expanduser().resolve()
        detected_title = input_path.stem
        source_wav = convert_to_wav(input_path, work_dir / "source.wav")

    title = (title_override or "").strip() or detected_title

    if separate:
        vocals_wav, accompaniment_wav = separate_stems_demucs(
            source_wav,
            work_dir,
            model=demucs_model,
            device=device,
        )
    else:
        vocals_wav = source_wav
        accompaniment_wav = source_wav

    return PreparedAudio(
        source_wav=source_wav,
        vocals_wav=vocals_wav,
        accompaniment_wav=accompaniment_wav,
        title=title,
    )
