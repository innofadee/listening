#!/usr/bin/env python3
"""
Step 5 helper: Build a `*-bars.json` file for `tools/bar_sheet.py` directly from
a Step 3+4 `*.analysis.json` produced by `tools/analyze_skeleton.py`.
- Preserves beatMap timing, BPM, key, per-bar symbolic chords, sections, and
  shift-invariant repetition mappings.
- Optionally computes per-bar vocal RMS from the separated vocals stem (if present).
- Optionally copies existing lyrics from an older `*-bars.json` without overwriting it.
"""

from __future__ import annotations

import argparse
import array
import json
import math
import wave
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent


def compute_bar_vocal_rms(wav_path: Path, bars: list[dict]) -> list[float]:
    if not wav_path.exists():
        return [round(float(b.get("voiceCov") or 0.0), 4) for b in bars]
    with wave.open(str(wav_path), "rb") as wf:
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        n_frames = wf.getnframes()
        if sw != 2:
            return [round(float(b.get("voiceCov") or 0.0), 4) for b in bars]
        out: list[float] = []
        for b in bars:
            s_frame = max(0, min(n_frames, int(float(b["startSec"]) * sr)))
            e_frame = max(s_frame, min(n_frames, int(float(b["endSec"]) * sr)))
            length = e_frame - s_frame
            if length <= 0:
                out.append(0.0)
                continue
            wf.setpos(s_frame)
            raw = wf.readframes(length)
            samples = array.array("h")
            samples.frombytes(raw)
            # Stride sample for speed
            step = max(1, ch * 16)
            sub = samples[::step]
            if not sub:
                out.append(0.0)
                continue
            rms = math.sqrt(sum(s * s for s in sub) / len(sub)) / 32768.0
            out.append(round(rms, 4))
        return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Convert *.analysis.json to *-bars.json for bar_sheet.py")
    parser.add_argument("analysis_json", type=Path, help="Path to *.analysis.json")
    parser.add_argument("-o", "--output", type=Path, required=True, help="Output *-bars.json path")
    parser.add_argument("--title", help="Song title")
    parser.add_argument("--mix", default="_work/source.wav", help="Relative path to mix WAV")
    parser.add_argument("--vocals", default="_work/demucs/htdemucs_ft/source/vocals.wav", help="Relative path to vocals WAV")
    parser.add_argument("--accompaniment", default="_work/demucs/htdemucs_ft/source/no_vocals.wav", help="Relative path to accompaniment WAV")
    parser.add_argument("--seed-lyrics-from", type=Path, help="Optional older *-bars.json to copy existing lyrics from")
    args = parser.parse_args()

    analysis = json.loads(args.analysis_json.read_text(encoding="utf-8"))
    bars_in = analysis.get("bars") or []

    vocals_abs = (ROOT_DIR / args.vocals).resolve()
    rms_list = compute_bar_vocal_rms(vocals_abs, bars_in)

    seed_lyrics: dict[int, str] = {}
    if args.seed_lyrics_from and args.seed_lyrics_from.exists():
        old = json.loads(args.seed_lyrics_from.read_text(encoding="utf-8"))
        for ob in old.get("bars") or []:
            txt = (ob.get("lyric") or "").strip()
            if txt:
                seed_lyrics[int(ob["bar"])] = txt

    # Build a lookup from bar number -> section label / repeat hint
    bars_out: list[dict] = []
    beats_per_bar = int(analysis.get("beatsPerBar") or 4)
    for b, rms in zip(bars_in, rms_list):
        bar_num = int(b["bar"])
        chords = b.get("chords") or ([b["chord"]] if b.get("chord") else [])
        chord_str = " / ".join(c for c in chords if c)
        bars_out.append({
            "bar": bar_num,
            "beats": beats_per_bar,
            "start": round(float(b["startSec"]), 3),
            "end": round(float(b["endSec"]), 3),
            "chord": chord_str,
            "lyric": seed_lyrics.get(bar_num, ""),
            "vocalRms": rms,
            "voiceNotes": int(b.get("voiceNotes") or 0),
        })

    # Attach clean repeat hints onto each section (e.g. if a long shift-invariant repeat matches it)
    repeats = analysis.get("shiftInvariantRepeats") or []
    sections = analysis.get("sections") or []
    for sec in sections:
        s0, s1 = int(sec["startBar"]), int(sec["endBar"])
        sec["repeatOf"] = None
        for r in repeats:
            # If this section falls substantially inside B, point back to A
            b0, b1 = int(r["bStartBar"]), int(r["bEndBar"])
            a0, a1 = int(r["aStartBar"]), int(r["aEndBar"])
            ov = min(s1, b1) - max(s0, b0) + 1
            if ov >= max(2, int((s1 - s0 + 1) * 0.6)):
                shift = b0 - a0
                sec["repeatOf"] = {
                    "srcStartBar": max(a0, s0 - shift),
                    "srcEndBar": min(a1, s1 - shift),
                    "offsetBars": shift,
                    "similarity": r["similarity"],
                }
                break

    payload = {
        "title": args.title or Path(analysis.get("sourceMidi", "Song")).stem,
        "bpm": analysis.get("bpm", 120.0),
        "key": analysis.get("key", ""),
        "barOffsetSec": 0.0,
        "sourceAnalysis": str(args.analysis_json),
        "audio": {
            "mix": args.mix,
            "vocals": args.vocals,
            "accompaniment": args.accompaniment,
        },
        "sections": sections,
        "shiftInvariantRepeats": repeats,
        "bars": bars_out,
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"DONE | Bars={len(bars_out)} | Sections={len(sections)} | SeededLyrics={len(seed_lyrics)}")
    print(f"  Output: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
