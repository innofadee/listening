"""CLI entry point for Listening."""

from __future__ import annotations

import argparse
import re
from datetime import datetime
from pathlib import Path

from .audio_io import prepare_audio
from .musicxml_builder import write_musicxml
from .singphony_bridge import open_in_singphony_tuner
from .transcription import analyze_audio


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "-", text).strip("-")
    return slug[:48] or f"song-{datetime.now().strftime('%Y%m%d%H%M%S')}"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="listening",
        description="將音檔或 YouTube MV 連結轉成 MusicXML 草稿（可接續用 Singphony 微調）",
    )
    parser.add_argument("source", help="本機音訊/影片檔路徑，或 YouTube 連結")
    parser.add_argument("-o", "--output", type=Path, help="輸出 .musicxml 路徑")
    parser.add_argument("--title", help="樂譜標題（預設從檔名或影片標題取得）")
    parser.add_argument("--work-dir", type=Path, default=Path("_work"), help="暫存音軌目錄")
    parser.add_argument("--bpm", type=float, help="手動指定 BPM（略過自動偵測）")
    parser.add_argument("--beats", type=int, default=4, help="每小節拍數（預設 4）")
    parser.add_argument("--beat-type", type=int, default=4, help="拍號分母（預設 4）")
    parser.add_argument(
        "--beats-per-chord",
        type=int,
        default=2,
        help="每個和弦視窗拍數（預設 2，即 4/4 的每半小節）",
    )
    parser.add_argument(
        "--melody-backend",
        default="crepe",
        choices=["crepe", "pyin"],
        help="主旋律音高辨識引擎（預設 crepe，或傳統 pyin）",
    )
    parser.add_argument("--lang", default="yue", help="歌詞語言代碼（預設 yue，或 auto/zh/en）")
    parser.add_argument("--lyrics-file", type=Path, help="現成歌詞 .txt/.md 檔（取代 Whisper 雜字，直接對齊到旋律音符）")
    parser.add_argument("--whisper-model", default="large-v3-turbo", help="faster-whisper 模型名稱")
    parser.add_argument("--prompt", help="自訂 Whisper initial_prompt（改善廣東話／專有名詞）")
    parser.add_argument("--demucs-model", default="htdemucs", help="Demucs 分離模型名稱")
    parser.add_argument(
        "--device",
        default="auto",
        choices=["auto", "cuda", "cpu"],
        help="推論裝置（預設 auto）",
    )
    parser.add_argument("--no-separate", action="store_true", help="跳過 Demucs 人聲分離")
    parser.add_argument("--no-lyrics", action="store_true", help="跳過 Whisper 歌詞辨識")
    parser.add_argument("--tune", action="store_true", help="完成後直接啟動 Singphony tune_song.py 微調")
    parser.add_argument("--singphony-dir", type=Path, help="自訂 Singphony 專案目錄路徑")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    print("1/4 準備音訊與分離人聲...")
    prepared = prepare_audio(
        args.source,
        work_dir=args.work_dir,
        title_override=args.title,
        separate=not args.no_separate,
        demucs_model=args.demucs_model,
        device=args.device,
    )
    print(f"    標題：{prepared.title}")

    print("2/4 分析 BPM、調號、主旋律、和弦與歌詞...")
    result = analyze_audio(
        prepared.vocals_wav,
        prepared.accompaniment_wav,
        bpm_override=args.bpm,
        beats_per_chord=args.beats_per_chord,
        melody_backend=args.melody_backend,
        with_lyrics=not args.no_lyrics,
        lyrics_file=args.lyrics_file,
        language=args.lang,
        whisper_model=args.whisper_model,
        whisper_prompt=args.prompt,
        device=args.device,
    )
    print(
        f"    BPM: {result.bpm} | Key fifths: {result.key_fifths} ({result.key_mode}) | "
        f"Notes: {len(result.notes)} | Chords: {len(result.chords)} | Lyrics: {len(result.lyrics)}"
    )

    output_path = args.output
    if output_path is None:
        output_path = Path("output") / f"{_slugify(prepared.title)}.musicxml"

    print(f"3/4 輸出 MusicXML：{output_path}")
    write_musicxml(
        result,
        output_path=output_path,
        title=prepared.title,
        beats_per_measure=args.beats,
        beat_type=args.beat_type,
    )

    if args.tune:
        print("4/4 啟動 Singphony 微調...")
        open_in_singphony_tuner(output_path, singphony_dir=args.singphony_dir)
    else:
        print(f"4/4 完成！你可以接著用 Singphony 微調：\n    python3 ../singphony/tools/tune_song.py {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
