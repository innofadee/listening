#!/usr/bin/env python3
"""
Auto-refine a MusicXML draft (from GAME / MuScriptor / F0) without manual editing:
  1. Applies duration/ghost-note cleanup & vocal-range octave folding
  2. Runs lightweight Viterbi smoothing guided by key signature and `*-bars.json` chords
  3. Optionally applies cross-occurrence majority voting using `sections[].repeatOf`
  4. Writes a cleaned MusicXML and prints a concise summary of changes made
"""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from listening.musicxml_builder import write_musicxml
from listening.postprocess import (
    apply_repeat_consensus,
    clean_melody_notes,
)
from listening.transcription import ChordEvent, NoteEvent, TranscriptionResult
import re
from tools.eval_score import parse_musicxml_notes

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


def build_repeat_map(bars_data: dict) -> dict[int, int]:
    """Build {dst_bar: src_bar} lookup from `sections[].repeatOf`."""
    rep_map: dict[int, int] = {}
    for sec in bars_data.get("sections") or []:
        rep = sec.get("repeatOf")
        if not rep:
            continue
        s0, s1 = int(sec["startBar"]), int(sec["endBar"])
        src0 = int(rep["srcStartBar"])
        for bn in range(s0, s1 + 1):
            rep_map[bn] = src0 + (bn - s0)
    return rep_map


def _detect_key_from_xml(xml_path: Path) -> tuple[int, str]:
    tree = ET.parse(xml_path)
    key_el = tree.getroot().find(".//attributes/key")
    if key_el is None:
        return 0, "major"
    fifths = int(key_el.findtext("fifths") or "0")
    mode = (key_el.findtext("mode") or "major").strip().lower()
    return fifths, mode


def main() -> int:
    parser = argparse.ArgumentParser(description="Auto-fuse & clean MusicXML using repeats + music theory")
    parser.add_argument("input_xml", type=Path, help="Input .musicxml draft")
    parser.add_argument("--bars-json", type=Path, help="Optional *-bars.json for chords, BPM, key, and repeat map")
    parser.add_argument("--start-bar", type=int, default=1, help="Song bar number of measure 1 in input_xml")
    parser.add_argument("--min-dur", type=float, default=0.08, help="Minimum note duration in seconds (default 0.08)")
    parser.add_argument("--no-repeat-consensus", action="store_true", help="Disable cross-repeat majority voting")
    parser.add_argument("--no-viterbi", action="store_true", help="Disable Viterbi pitch smoothing")
    parser.add_argument("-o", "--output", type=Path, required=True, help="Output cleaned .musicxml path")
    args = parser.parse_args()

    notes_by_bar = parse_musicxml_notes(args.input_xml, start_bar=args.start_bar)
    if not notes_by_bar:
        raise SystemExit("輸入 MusicXML 沒有可處理的音符。")

    bpm = 120.0
    key_fifths, key_mode = _detect_key_from_xml(args.input_xml)
    title = args.input_xml.stem
    chords: list[ChordEvent] = []
    rep_map: dict[int, int] = {}
    bar_starts: dict[int, float] = {}
    bar_ends: dict[int, float] = {}

    if args.bars_json and args.bars_json.exists():
        bdata = json.loads(args.bars_json.read_text(encoding="utf-8"))
        bpm = float(bdata.get("bpm") or bpm)
        key_name = str(bdata.get("key") or "").strip()
        if key_name in KEY_NAME_TO_FIFTHS:
            key_fifths = KEY_NAME_TO_FIFTHS[key_name]
            key_mode = "minor" if "minor" in key_name.lower() else "major"
        title = str(bdata.get("title") or title)
        rep_map = build_repeat_map(bdata)
        all_bars = bdata.get("bars") or []
        origin = float(all_bars[0]["start"]) if all_bars else 0.0
        for b in all_bars:
            bn = int(b["bar"])
            if bn < args.start_bar:
                continue
            bs = float(b["start"]) - origin
            be = float(b["end"]) - origin
            bar_starts[bn] = bs
            bar_ends[bn] = be
            chords.extend(parse_bar_chords(b.get("chord"), float(b["start"]), float(b["end"]), origin))

    rep_changed = 0
    if rep_map and not args.no_repeat_consensus:
        notes_by_bar, rep_changed = apply_repeat_consensus(notes_by_bar, rep_map)

    spb = 60.0 / max(1.0, bpm)
    flat_notes: list[NoteEvent] = []
    for bn in sorted(notes_by_bar.keys()):
        b_start_sec = bar_starts.get(bn, (bn - args.start_bar) * 4.0 * spb)
        for n in notes_by_bar[bn]:
            st = b_start_sec + float(n["beat"]) * spb
            en = st + max(0.05, float(n["dur"]) * spb)
            flat_notes.append(NoteEvent(start=st, end=en, midi=int(n["midi"]), lyric=n.get("lyric") or None))

    orig_count = len(flat_notes)
    cleaned = clean_melody_notes(
        flat_notes,
        key_fifths=key_fifths,
        key_mode=key_mode,
        chords=chords or None,
        min_dur=args.min_dur,
        fold_octaves=True,
        viterbi=not args.no_viterbi,
    )
    pitch_changed = sum(
        1 for a, b in zip(flat_notes, cleaned) if abs(a.start - b.start) < 0.05 and a.midi != b.midi
    ) if len(flat_notes) == len(cleaned) else None

    duration = max((n.end for n in cleaned), default=4.0)
    if bar_ends:
        duration = max(duration, max(bar_ends.values()))

    res = TranscriptionResult(
        bpm=bpm,
        key_fifths=key_fifths,
        key_mode=key_mode,
        duration=duration,
        notes=cleaned,
        chords=chords,
        lyrics=[],
    )
    out_xml = write_musicxml(res, args.output, title=title, divisions=4)
    print(
        f"DONE | In={orig_count} -> Out={len(cleaned)} notes | "
        f"RepeatVotesChanged={rep_changed} | "
        f"PitchChanged={pitch_changed if pitch_changed is not None else 'n/a'} | "
        f"Output={out_xml}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
