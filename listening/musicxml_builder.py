"""Quantize detected notes, chords, and lyrics into Singphony-compatible MusicXML 4.0."""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path

from .transcription import ChordEvent, NoteEvent, TranscriptionResult

# Step & alter tables (use flats when key signature < 0, sharps otherwise)
_SHARP_SPELLINGS = [
    ("C", 0), ("C", 1), ("D", 0), ("D", 1), ("E", 0), ("F", 0),
    ("F", 1), ("G", 0), ("G", 1), ("A", 0), ("A", 1), ("B", 0),
]
_FLAT_SPELLINGS = [
    ("C", 0), ("D", -1), ("D", 0), ("E", -1), ("E", 0), ("F", 0),
    ("G", -1), ("G", 0), ("A", -1), ("A", 0), ("B", -1), ("B", 0),
]

# Map duration ticks -> (type, dots) for each supported grid resolution
_DURATION_TABLES: dict[int, list[tuple[int, str, int]]] = {
    4: [
        (16, "whole", 0),
        (12, "half", 1),
        (8, "half", 0),
        (6, "quarter", 1),
        (4, "quarter", 0),
        (3, "eighth", 1),
        (2, "eighth", 0),
        (1, "16th", 0),
    ],
    2: [
        (8, "whole", 0),
        (6, "half", 1),
        (4, "half", 0),
        (3, "quarter", 1),
        (2, "quarter", 0),
        (1, "eighth", 0),
    ],
}


def midi_to_pitch(midi: int, use_flats: bool = False) -> tuple[str, int, int]:
    """Return (step, alter, octave) for a MIDI note number."""
    pc = midi % 12
    octave = (midi // 12) - 1
    table = _FLAT_SPELLINGS if use_flats else _SHARP_SPELLINGS
    step, alter = table[pc]
    return step, alter, octave


def decompose_duration(ticks: int, divisions: int = 4) -> list[tuple[int, str, int]]:
    """Split an integer number of grid ticks into valid MusicXML note durations."""
    table = _DURATION_TABLES.get(divisions, _DURATION_TABLES[4])
    remaining = max(1, ticks)
    parts: list[tuple[int, str, int]] = []
    while remaining > 0:
        for size, ntype, dots in table:
            if size <= remaining:
                parts.append((size, ntype, dots))
                remaining -= size
                break
    return parts


def _build_harmony_el(chord: ChordEvent, offset_ticks: int, use_flats: bool) -> ET.Element:
    table = _FLAT_SPELLINGS if use_flats else _SHARP_SPELLINGS
    root_step, root_alter = table[chord.root_pc % 12]

    harmony = ET.Element("harmony")
    root = ET.SubElement(harmony, "root")
    rs = ET.SubElement(root, "root-step")
    rs.text = root_step
    if root_alter != 0:
        ra = ET.SubElement(root, "root-alter")
        ra.text = str(root_alter)

    kind = ET.SubElement(harmony, "kind")
    kind.text = chord.quality or "major"

    if offset_ticks > 0:
        off = ET.SubElement(harmony, "offset")
        off.text = str(offset_ticks)
    return harmony


def _build_note_el(
    midi: int | None,
    duration: int,
    ntype: str,
    dots: int,
    *,
    use_flats: bool = False,
    lyric: str | None = None,
    tie_start: bool = False,
    tie_stop: bool = False,
) -> ET.Element:
    note_el = ET.Element("note")
    if midi is None:
        ET.SubElement(note_el, "rest")
    else:
        step, alter, octave = midi_to_pitch(midi, use_flats=use_flats)
        pitch_el = ET.SubElement(note_el, "pitch")
        ET.SubElement(pitch_el, "step").text = step
        if alter != 0:
            ET.SubElement(pitch_el, "alter").text = str(alter)
        ET.SubElement(pitch_el, "octave").text = str(octave)

    ET.SubElement(note_el, "duration").text = str(duration)
    if tie_stop:
        ET.SubElement(note_el, "tie", {"type": "stop"})
    if tie_start:
        ET.SubElement(note_el, "tie", {"type": "start"})
    ET.SubElement(note_el, "voice").text = "1"
    ET.SubElement(note_el, "type").text = ntype
    for _ in range(dots):
        ET.SubElement(note_el, "dot")
    ET.SubElement(note_el, "staff").text = "1"

    if tie_start or tie_stop:
        notations = ET.SubElement(note_el, "notations")
        if tie_stop:
            ET.SubElement(notations, "tied", {"type": "stop"})
        if tie_start:
            ET.SubElement(notations, "tied", {"type": "start"})

    if lyric:
        lyric_el = ET.SubElement(note_el, "lyric", {"number": "1"})
        ET.SubElement(lyric_el, "syllabic").text = "single"
        ET.SubElement(lyric_el, "text").text = lyric
    return note_el


def build_musicxml(
    result: TranscriptionResult,
    title: str,
    beats_per_measure: int = 4,
    beat_type: int = 4,
    divisions: int = 4,
) -> str:
    """Build a MusicXML 4.0 document compatible with Singphony.

    Use `divisions=4` for a 16th-note grid or `divisions=2` for a cleaner 8th-note grid.
    """
    ticks_per_beat = max(1, divisions * (4 // beat_type))
    measure_ticks = ticks_per_beat * beats_per_measure
    sec_per_tick = 60.0 / max(1.0, result.bpm) / ticks_per_beat
    use_flats = result.key_fifths < 0

    total_ticks = max(
        measure_ticks,
        int(math.ceil(result.duration / sec_per_tick)) if result.duration > 0 else measure_ticks,
    )
    if result.notes:
        total_ticks = max(total_ticks, int(math.ceil(max(n.end for n in result.notes) / sec_per_tick)))
    n_measures = max(1, int(math.ceil(total_ticks / measure_ticks)))
    grid_len = n_measures * measure_ticks

    # Quantize monophonic melody onto 16th-note grid
    grid_midi: list[int | None] = [None] * grid_len
    grid_onset: list[bool] = [False] * grid_len
    grid_lyric: list[str | None] = [None] * grid_len

    for note in sorted(result.notes, key=lambda n: n.start):
        s_tick = max(0, min(grid_len - 1, int(round(note.start / sec_per_tick))))
        e_tick = max(s_tick + 1, min(grid_len, int(round(note.end / sec_per_tick))))
        grid_onset[s_tick] = True
        if note.lyric:
            grid_lyric[s_tick] = note.lyric
        for t in range(s_tick, e_tick):
            grid_midi[t] = note.midi

    # Group chords by measure
    chords_by_measure: dict[int, list[tuple[int, ChordEvent]]] = {}
    for ch in sorted(result.chords, key=lambda c: c.start):
        s_tick = max(0, min(grid_len - 1, int(round(ch.start / sec_per_tick))))
        m_idx = s_tick // measure_ticks
        m_offset = s_tick % measure_ticks
        chords_by_measure.setdefault(m_idx, []).append((m_offset, ch))

    score = ET.Element("score-partwise", {"version": "4.0"})
    work = ET.SubElement(score, "work")
    ET.SubElement(work, "work-title").text = title

    ident = ET.SubElement(score, "identification")
    enc = ET.SubElement(ident, "encoding")
    ET.SubElement(enc, "software").text = "listening"

    part_list = ET.SubElement(score, "part-list")
    sp = ET.SubElement(part_list, "score-part", {"id": "P1"})
    ET.SubElement(sp, "part-name").text = "主唱旋律 (Voice)"
    si = ET.SubElement(sp, "score-instrument", {"id": "P1-I1"})
    ET.SubElement(si, "instrument-name").text = "Voice"
    ET.SubElement(si, "instrument-sound").text = "voice"
    mi = ET.SubElement(sp, "midi-instrument", {"id": "P1-I1"})
    ET.SubElement(mi, "midi-channel").text = "1"
    ET.SubElement(mi, "midi-program").text = "54"
    ET.SubElement(mi, "volume").text = "100"
    ET.SubElement(mi, "pan").text = "0"

    part = ET.SubElement(score, "part", {"id": "P1"})

    prev_tie_open = False
    for m_idx in range(n_measures):
        measure = ET.SubElement(part, "measure", {"number": str(m_idx + 1)})
        if m_idx == 0:
            ET.SubElement(measure, "sound", {"tempo": str(int(round(result.bpm)))})
            attrs = ET.SubElement(measure, "attributes")
            ET.SubElement(attrs, "divisions").text = str(divisions)
            key_el = ET.SubElement(attrs, "key")
            ET.SubElement(key_el, "fifths").text = str(result.key_fifths)
            ET.SubElement(key_el, "mode").text = result.key_mode
            time_el = ET.SubElement(attrs, "time")
            ET.SubElement(time_el, "beats").text = str(beats_per_measure)
            ET.SubElement(time_el, "beat-type").text = str(beat_type)
            clef = ET.SubElement(attrs, "clef", {"number": "1"})
            ET.SubElement(clef, "sign").text = "G"
            ET.SubElement(clef, "line").text = "2"

        # Insert harmonies for this measure
        seen_offsets: set[int] = set()
        for offset, ch in chords_by_measure.get(m_idx, []):
            if offset in seen_offsets:
                continue
            seen_offsets.add(offset)
            measure.append(_build_harmony_el(ch, offset, use_flats=use_flats))

        # Segment notes/rests within the measure
        m_start = m_idx * measure_ticks
        m_end = m_start + measure_ticks
        t = m_start
        while t < m_end:
            midi = grid_midi[t]
            lyric = grid_lyric[t]
            run_end = t + 1
            while run_end < m_end and grid_midi[run_end] == midi and not grid_onset[run_end]:
                run_end += 1

            total_run = run_end - t
            tied_from_prev = prev_tie_open and midi is not None and not grid_onset[t]
            continues_next = (
                run_end == m_end
                and m_end < grid_len
                and midi is not None
                and grid_midi[m_end] == midi
                and not grid_onset[m_end]
            )

            chunks = decompose_duration(total_run, divisions=divisions)
            for c_idx, (c_dur, c_type, c_dots) in enumerate(chunks):
                is_first = c_idx == 0
                is_last = c_idx == len(chunks) - 1
                tie_stop = midi is not None and ((is_first and tied_from_prev) or not is_first)
                tie_start = midi is not None and ((is_last and continues_next) or not is_last)
                measure.append(
                    _build_note_el(
                        midi,
                        c_dur,
                        c_type,
                        c_dots,
                        use_flats=use_flats,
                        lyric=lyric if is_first else None,
                        tie_start=tie_start,
                        tie_stop=tie_stop,
                    )
                )

            prev_tie_open = continues_next
            t = run_end

        if m_idx == n_measures - 1:
            bar = ET.SubElement(measure, "barline", {"location": "right"})
            ET.SubElement(bar, "bar-style").text = "light-heavy"

    ET.indent(score, space="  ")
    return "<?xml version='1.0' encoding='utf-8'?>\n" + ET.tostring(score, encoding="unicode") + "\n"


def write_musicxml(
    result: TranscriptionResult,
    output_path: Path,
    title: str,
    beats_per_measure: int = 4,
    beat_type: int = 4,
    divisions: int = 4,
) -> Path:
    """Serialize MusicXML output to disk."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    xml_text = build_musicxml(
        result,
        title=title,
        beats_per_measure=beats_per_measure,
        beat_type=beat_type,
        divisions=divisions,
    )
    output_path.write_text(xml_text, encoding="utf-8")
    return output_path
