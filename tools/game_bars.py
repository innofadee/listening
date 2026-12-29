#!/usr/bin/env python3
"""
Convert a bar-aligned sheet (`*-bars.json` from `tools/bar_sheet.py`) + vocal audio
into a clean MusicXML 4.0 score using GAME v1.0.3 (ONNX, native Cantonese `yue`),
and optionally export directly to PDF via MuseScore (`mscore`).
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
from pathlib import Path

from listening.musicxml_builder import write_musicxml
from listening.transcription import (
    ChordEvent,
    NoteEvent,
    TranscriptionResult,
    split_word_to_syllables,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_GAME_DIR = ROOT_DIR / "_work" / "GAME" / "models" / "GAME-1.0.3-large-onnx"

NAME_TO_PC = {
    "C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4,
    "F": 5, "F#": 6, "Gb": 6, "G": 7, "G#": 8, "Ab": 8, "A": 9,
    "A#": 10, "Bb": 10, "B": 11,
}
KEY_NAME_TO_FIFTHS = {
    "C major": 0, "G major": 1, "D major": 2, "A major": 3, "E major": 4, "B major": 5, "F# major": 6,
    "F major": -1, "Bb major": -2, "Eb major": -3, "Ab major": -4, "Db major": -5,
    "A minor": 0, "E minor": 1, "B minor": 2, "F# minor": 3, "C# minor": 4,
    "D minor": -1, "G minor": -2, "C minor": -3, "F minor": -4,
}


def parse_bar_chords(chord_str: str, b_start: float, b_end: float, origin: float) -> list[ChordEvent]:
    toks = [t.strip() for t in (chord_str or "").split() if t.strip()]
    if not toks:
        return []
    seg = (b_end - b_start) / len(toks)
    out: list[ChordEvent] = []
    for i, tok in enumerate(toks):
        m = re.match(r"^([A-G][#b]?)(m?)(maj7|m7|7)?", tok)
        if not m:
            continue
        root_pc = NAME_TO_PC.get(m.group(1), 5)
        is_min = m.group(2) == "m"
        ext = m.group(3) or ""
        if ext == "maj7":
            qual = "major-seventh"
        elif ext == "m7":
            qual = "minor-seventh"
        elif ext == "7":
            qual = "dominant"
        else:
            qual = "minor" if is_min else "major"
        out.append(
            ChordEvent(
                start=b_start - origin + i * seg,
                end=b_start - origin + (i + 1) * seg,
                root_pc=root_pc,
                quality=qual,
            )
        )
    return out


def tokenize_bar_lyrics(text: str) -> list[str]:
    text = (text or "").replace("十x", "十").strip()
    units: list[str] = []
    for part in text.split():
        for tok in split_word_to_syllables(part, 0.0, 1.0):
            cleaned = tok.text.strip("，。、！？,.!?;:；：\"'「」『』()（）[]")
            if cleaned:
                units.append(cleaned)
    return units


def run_game_onnx(
    vocals_wav: Path,
    bars: list[dict],
    t_origin: float,
    model_dir: Path,
    lang: str = "yue",
    chunk_bars: int = 6,
    n_steps: int = 8,
    threshold: float = 0.2,
) -> list[NoteEvent]:
    import librosa
    import numpy as np
    import onnxruntime as ort

    cfg = json.loads((model_dir / "config.json").read_text(encoding="utf-8"))
    sr = int(cfg["samplerate"])
    lang_id = int(cfg["languages"].get(lang, 0))

    opts = ort.SessionOptions()
    opts.inter_op_num_threads = 4
    opts.intra_op_num_threads = 8
    prov = ["CPUExecutionProvider"]

    enc = ort.InferenceSession(str(model_dir / "encoder.onnx"), opts, providers=prov)
    seg = ort.InferenceSession(str(model_dir / "segmenter.onnx"), opts, providers=prov)
    est = ort.InferenceSession(str(model_dir / "estimator.onnx"), opts, providers=prov)
    bd2dur = ort.InferenceSession(str(model_dir / "bd2dur.onnx"), opts, providers=prov)

    y_all, _ = librosa.load(str(vocals_wav), sr=sr, mono=True, offset=t_origin)
    total_dur = len(y_all) / sr
    raw_notes: list[NoteEvent] = []

    for ci in range(0, len(bars), chunk_bars):
        grp = bars[ci : ci + chunk_bars]
        cs = grp[0]["start"] - t_origin
        ce = min(total_dur, grp[-1]["end"] - t_origin)
        if ce - cs < 0.4:
            continue
        wav = y_all[int(cs * sr) : int(ce * sr)].astype(np.float32)
        if float(np.sqrt(np.mean(wav ** 2))) < 0.004:
            continue

        x_seg, x_est, maskT = enc.run(
            None,
            {"waveform": wav[None, :], "duration": np.array([len(wav) / sr], dtype=np.float32)},
        )
        B, T = x_seg.shape[0], x_seg.shape[1]
        known_bd = np.zeros((B, T), dtype=bool)
        prev_bd = known_bd.copy()
        for step in range(n_steps):
            prev_bd = seg.run(
                None,
                {
                    "x_seg": x_seg,
                    "known_boundaries": known_bd,
                    "prev_boundaries": prev_bd,
                    "maskT": maskT,
                    "language": np.array([lang_id], dtype=np.int64),
                    "threshold": np.array(threshold, dtype=np.float32),
                    "radius": np.array(2, dtype=np.int64),
                    "t": np.array([step / n_steps], dtype=np.float32),
                },
            )[0]

        durations, maskN = bd2dur.run(None, {"boundaries": prev_bd, "maskT": maskT})
        presence, scores = est.run(
            None,
            {
                "x_est": x_est,
                "boundaries": prev_bd,
                "maskT": maskT,
                "maskN": maskN,
                "threshold": np.array(threshold, dtype=np.float32),
            },
        )
        t_cur = cs
        added = 0
        for d, p, ok in zip(durations[0], scores[0], presence[0]):
            d_f = float(d)
            if bool(ok) and d_f >= 0.05 and float(p) > 0:
                raw_notes.append(NoteEvent(start=t_cur, end=t_cur + d_f, midi=int(round(float(p)))))
                added += 1
            t_cur += d_f
        print(f"  GAME M{grp[0]['bar']:03d}-M{grp[-1]['bar']:03d}: +{added} notes")

    raw_notes.sort(key=lambda n: n.start)
    return raw_notes


def export_pdf_musescore(musicxml_path: Path, pdf_path: Path) -> Path:
    mscore = shutil.which("mscore") or shutil.which("musescore")
    if not mscore:
        raise RuntimeError("找不到 `mscore` / `musescore`，請先安裝 MuseScore。")
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([mscore, "-o", str(pdf_path), str(musicxml_path)], check=True)
    return pdf_path


def main() -> int:
    parser = argparse.ArgumentParser(description="GAME v1.0.3 (ONNX) + bar sheet -> MusicXML / PDF")
    parser.add_argument("bars_json", type=Path, help="Path to *-bars.json")
    parser.add_argument("--start-bar", type=int, default=1)
    parser.add_argument("--end-bar", type=int, default=0, help="0 = last bar")
    parser.add_argument("--lang", default="yue", help="GAME language code (yue/zh/en/ja)")
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_GAME_DIR)
    parser.add_argument("-o", "--output", type=Path, required=True, help="Output .musicxml path")
    parser.add_argument("--pdf", action="store_true", help="Also export .pdf via MuseScore")
    args = parser.parse_args()

    data = json.loads(args.bars_json.read_text(encoding="utf-8"))
    bpm = float(data.get("bpm") or 120.0)
    key_name = str(data.get("key") or "C major").strip()
    key_fifths = KEY_NAME_TO_FIFTHS.get(key_name, 0)
    key_mode = "minor" if "minor" in key_name.lower() else "major"

    all_bars = data.get("bars") or []
    end_bar = args.end_bar if args.end_bar > 0 else max(b["bar"] for b in all_bars)
    bars = [b for b in all_bars if args.start_bar <= b["bar"] <= end_bar]
    if not bars:
        raise SystemExit("找不到指定範圍的小節。")

    t_origin = float(bars[0]["start"])
    t_end = float(bars[-1]["end"])
    voc_rel = (data.get("audio") or {}).get("vocals") or (data.get("audio") or {}).get("mix")
    vocals_wav = (ROOT_DIR / voc_rel).resolve()

    print(f"Running GAME ({args.lang}) on M{bars[0]['bar']:03d}-M{bars[-1]['bar']:03d} ({t_origin:.2f}s-{t_end:.2f}s)...")
    notes = run_game_onnx(vocals_wav, bars, t_origin, args.model_dir, lang=args.lang)

    all_chords: list[ChordEvent] = []
    total_units, placed = 0, 0
    for b in bars:
        bs, be = b["start"] - t_origin, b["end"] - t_origin
        all_chords.extend(parse_bar_chords(b.get("chord"), b["start"], b["end"], t_origin))
        units = tokenize_bar_lyrics(b.get("lyric"))
        total_units += len(units)
        if not units:
            continue
        in_bar = [n for n in notes if bs - 0.05 <= n.start < be - 0.05]
        if in_bar:
            if len(in_bar) >= len(units):
                for ui, u in enumerate(units):
                    ni = int(round(ui * (len(in_bar) - 1) / max(1, len(units) - 1))) if len(units) > 1 else 0
                    if in_bar[ni].lyric is None:
                        in_bar[ni].lyric = u
                        placed += 1
                    else:
                        for k in range(ni + 1, len(in_bar)):
                            if in_bar[k].lyric is None:
                                in_bar[k].lyric = u
                                placed += 1
                                break
            else:
                for ui, n in enumerate(in_bar):
                    n.lyric = units[ui]
                    placed += 1

    title = data.get("title") or args.bars_json.stem
    res = TranscriptionResult(
        bpm=bpm,
        key_fifths=key_fifths,
        key_mode=key_mode,
        duration=t_end - t_origin,
        notes=notes,
        chords=all_chords,
        lyrics=[],
    )
    out_xml = write_musicxml(res, args.output, title=title, divisions=4)
    print(f"Saved MusicXML: {out_xml} | Notes={len(notes)} | Placed={placed}/{total_units} | Chords={len(all_chords)}")

    if args.pdf:
        pdf_path = out_xml.with_suffix(".pdf")
        export_pdf_musescore(out_xml, pdf_path)
        print(f"Exported PDF:   {pdf_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
