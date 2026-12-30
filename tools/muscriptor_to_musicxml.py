#!/usr/bin/env python3
"""
Convert a multi-track MuScriptor MIDI file into a Singphony/MuseScore-ready MusicXML 4.0 score:
- Auto-detects BPM & 4/4 grid from the MIDI tempo track
- Computes accurate symbolic chords from bass + guitar + strings + piano tracks
- Extracts monophonic lead vocal (skyline default) from the `voice` track
- Saves overlapping harmony candidates to `<output>.candidates.json` so
  `tools/score_editor.py` lets you click & LISTEN to pick the true lead pitch
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import mido

from listening.musicxml_builder import write_musicxml
from listening.transcription import (
    ChordEvent,
    NoteEvent,
    TranscriptionResult,
    detect_key_from_chroma,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
PC_NAMES_FLAT = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
_FIFTHS_TO_MAJOR_PC = {0: 0, 1: 7, 2: 2, 3: 9, 4: 4, 5: 11, 6: 6, -1: 5, -2: 10, -3: 3, -4: 8, -5: 1, -6: 6}


def midi_to_label(midi: int, use_flats: bool = True) -> str:
    pc = midi % 12
    octv = (midi // 12) - 1
    if use_flats:
        return f"{PC_NAMES_FLAT[pc]}{octv}"
    sharps = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
    return f"{sharps[pc]}{octv}"


def read_track_notes_beats(tr: mido.MidiTrack, tpb: int) -> list[tuple[float, float, int]]:
    """Return sorted (start_beat, end_beat, midi) for a MIDI track."""
    tick = 0
    active: dict[int, list[int]] = {}
    out: list[tuple[float, float, int]] = []
    for msg in tr:
        tick += msg.time
        if msg.type == "note_on" and msg.velocity > 0:
            active.setdefault(msg.note, []).append(tick)
        elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
            if active.get(msg.note):
                st = active[msg.note].pop(0)
                if tick > st:
                    out.append((st / tpb, tick / tpb, int(msg.note)))
    out.sort(key=lambda x: (x[0], -x[2]))
    return out


def compute_symbolic_chords(
    harm_notes: list[tuple[float, float, int]],
    bass_notes: list[tuple[float, float, int]],
    total_beats: float,
    bpm: float,
    tonic_pc: int,
    beats_per_window: int = 2,
) -> list[ChordEvent]:
    """Infer clean diatonic/pop chords from symbolic MIDI harmony + bass root."""
    spb = 60.0 / bpm
    diatonic = {
        (tonic_pc + 0) % 12: "major",
        (tonic_pc + 2) % 12: "minor",
        (tonic_pc + 4) % 12: "minor",
        (tonic_pc + 5) % 12: "major",
        (tonic_pc + 7) % 12: "major",
        (tonic_pc + 9) % 12: "minor",
    }
    templates: list[tuple[int, str, list[float], float]] = []
    for root in range(12):
        for qual, ivs in [("major", (0, 4, 7)), ("minor", (0, 3, 7))]:
            vec = [0.0] * 12
            for iv in ivs:
                vec[(root + iv) % 12] = 1.0
            norm = math.sqrt(sum(v * v for v in vec))
            prior = 1.15 if diatonic.get(root) == qual else 0.88
            templates.append((root, qual, [v / norm for v in vec], prior))

    chords: list[ChordEvent] = []
    n_windows = max(1, int(math.ceil(total_beats / beats_per_window)))
    for wi in range(n_windows):
        b0 = wi * beats_per_window
        b1 = min(total_beats, b0 + beats_per_window)
        pc_w = [0.0] * 12
        for st, en, midi in harm_notes:
            ov = min(en, b1) - max(st, b0)
            if ov > 0:
                pc_w[midi % 12] += ov
        bass_w = Counter()
        for st, en, midi in bass_notes:
            ov = min(en, b1) - max(st, b0)
            if ov > 0:
                bass_w[midi % 12] += ov
        norm = math.sqrt(sum(v * v for v in pc_w))
        if norm < 1e-6 and not bass_w:
            continue
        vec = [v / norm for v in pc_w] if norm >= 1e-6 else [0.0] * 12
        top_bass = bass_w.most_common(1)[0][0] if bass_w else -1

        best_score = -1.0
        best_r, best_q = tonic_pc, "major"
        for root, qual, tmpl, prior in templates:
            dot = sum(a * b for a, b in zip(vec, tmpl))
            bass_bonus = 0.25 if root == top_bass else 0.0
            score = (dot + bass_bonus) * prior
            if score > best_score:
                best_score = score
                best_r, best_q = root, qual

        ts, te = b0 * spb, b1 * spb
        if chords and (chords[-1].root_pc, chords[-1].quality) == (best_r, best_q):
            chords[-1].end = te
        else:
            chords.append(ChordEvent(start=ts, end=te, root_pc=best_r, quality=best_q))

    # Remove short A-B-A blips (<= 1.2s)
    smoothed: list[ChordEvent] = []
    for i, ch in enumerate(chords):
        if 0 < i < len(chords) - 1:
            prev_c, next_c = smoothed[-1], chords[i + 1]
            if (prev_c.root_pc, prev_c.quality) == (next_c.root_pc, next_c.quality) and (ch.end - ch.start) <= 1.2:
                prev_c.end = ch.end
                continue
        if smoothed and (smoothed[-1].root_pc, smoothed[-1].quality) == (ch.root_pc, ch.quality):
            smoothed[-1].end = ch.end
        else:
            smoothed.append(ch)
    return smoothed


def extract_voice_with_candidates(
    voice_notes: list[tuple[float, float, int]],
    bpm: float,
    use_flats: bool = True,
    cluster_beats: float = 0.18,
    beats_per_bar: int = 4,
) -> tuple[list[NoteEvent], dict[str, list[dict]]]:
    """Group simultaneous voice notes into single melody notes (skyline default) + candidate lists."""
    if not voice_notes:
        return [], {}
    spb = 60.0 / bpm
    sorted_v = sorted(voice_notes, key=lambda x: (x[0], -x[2]))

    groups: list[list[tuple[float, float, int]]] = []
    for n in sorted_v:
        if groups and abs(n[0] - groups[-1][0][0]) <= cluster_beats:
            groups[-1].append(n)
        else:
            groups.append([n])

    notes: list[NoteEvent] = []
    # Map "M<bar_idx>:<quantized_16th_offset>" -> list of candidate pitches
    candidates_map: dict[str, list[dict]] = {}
    for g_idx, grp in enumerate(groups):
        # Snap group start to 16th-note grid (0.25 beat)
        st_b = max(0.0, round(grp[0][0] * 4) / 4)
        # Default lead pick = highest pitch (skyline)
        unique_midis = sorted({n[2] for n in grp}, reverse=True)
        lead_midi = unique_midis[0]
        # Duration ends at max note end in group, clipped cleanly to next group onset
        en_b = max(n[1] for n in grp)
        if g_idx + 1 < len(groups):
            next_st_b = round(groups[g_idx + 1][0][0] * 4) / 4
            if next_st_b > st_b:
                en_b = min(en_b, next_st_b)
        en_b = max(st_b + 0.25, round(en_b * 4) / 4)
        notes.append(NoteEvent(start=st_b * spb, end=en_b * spb, midi=lead_midi))

        if len(unique_midis) > 1:
            bar_idx = int(st_b // beats_per_bar)
            off_b = round((st_b - bar_idx * beats_per_bar) * 4) / 4
            key = f"{bar_idx}:{off_b:.2f}"
            candidates_map[key] = [
                {"midi": m, "label": midi_to_label(m, use_flats=use_flats)}
                for m in unique_midis
            ]
    return notes, candidates_map


def main() -> int:
    parser = argparse.ArgumentParser(description="Convert MuScriptor multi-track MIDI to MusicXML + candidates")
    parser.add_argument("midi", type=Path, help="Input MuScriptor .mid file")
    parser.add_argument("-o", "--output", type=Path, required=True, help="Output .musicxml path")
    parser.add_argument("--title", help="Score title")
    parser.add_argument("--key-fifths", type=int, help="Override key signature fifths (e.g. -1 for F major)")
    parser.add_argument("--key-mode", choices=["major", "minor"], default="major", help="Mode when --key-fifths is set")
    parser.add_argument("--voice-track", help="Substring to match vocal track name (default: 'voice')")
    parser.add_argument("--pdf", action="store_true", help="Also export PDF via MuseScore")
    args = parser.parse_args()

    mid = mido.MidiFile(str(args.midi))
    tpb = mid.ticks_per_beat
    bpm = 120.0
    for tr in mid.tracks:
        for msg in tr:
            if msg.type == "set_tempo":
                bpm = round(mido.tempo2bpm(msg.tempo), 2)
                break
        if bpm != 120.0:
            break

    voice_kw = (args.voice_track or "voice").lower()
    voice_notes: list[tuple[float, float, int]] = []
    bass_notes: list[tuple[float, float, int]] = []
    harm_notes: list[tuple[float, float, int]] = []
    total_beats = 0.0

    for idx, tr in enumerate(mid.tracks):
        t_name = " ".join(m.name for m in tr if m.type == "track_name").lower()
        notes_b = read_track_notes_beats(tr, tpb)
        if not notes_b:
            continue
        total_beats = max(total_beats, max(n[1] for n in notes_b))
        if voice_kw in t_name:
            voice_notes.extend(notes_b)
        elif "drum" in t_name or "perc" in t_name:
            continue
        else:
            harm_notes.extend(notes_b)
            if "bass" in t_name:
                bass_notes.extend(notes_b)

    # Detect or apply key
    if args.key_fifths is not None:
        key_fifths, key_mode = int(args.key_fifths), args.key_mode
    else:
        chroma = [0.0] * 12
        for st, en, midi in harm_notes:
            chroma[midi % 12] += max(0.0, en - st)
        key_fifths, key_mode = detect_key_from_chroma(chroma)
    tonic_pc = _FIFTHS_TO_MAJOR_PC.get(key_fifths, 0)
    use_flats = key_fifths < 0

    chords = compute_symbolic_chords(harm_notes, bass_notes, total_beats, bpm, tonic_pc, beats_per_window=2)
    lead_notes, candidates_map = extract_voice_with_candidates(voice_notes, bpm, use_flats=use_flats)

    title = args.title or args.midi.stem
    spb = 60.0 / bpm
    res = TranscriptionResult(
        bpm=bpm,
        key_fifths=key_fifths,
        key_mode=key_mode,
        duration=total_beats * spb,
        notes=lead_notes,
        chords=chords,
        lyrics=[],
    )
    out_xml = write_musicxml(res, args.output, title=title, divisions=4)

    cand_path = out_xml.with_suffix(".candidates.json")
    cand_path.write_text(
        json.dumps(
            {
                "bpm": bpm,
                "keyFifths": key_fifths,
                "candidates": candidates_map,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(
        f"DONE | BPM={bpm} | Key={PC_NAMES_FLAT[tonic_pc]} {key_mode} (fifths={key_fifths}) | "
        f"Notes={len(lead_notes)} | HarmonySlots={len(candidates_map)} | Chords={len(chords)}"
    )
    print(f"  MusicXML:   {out_xml}")
    print(f"  Candidates: {cand_path}")

    if args.pdf:
        mscore = shutil.which("mscore") or shutil.which("musescore")
        if mscore:
            pdf_path = out_xml.with_suffix(".pdf")
            subprocess.run([mscore, "-o", str(pdf_path), str(out_xml)], check=True)
            print(f"  PDF:        {pdf_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
