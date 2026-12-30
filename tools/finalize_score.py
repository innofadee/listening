#!/usr/bin/env python3
"""
Step 7 wrap-up & automation: Export a finalized Piano Roll state JSON into
a polished, polyphonic MuseScore-ready MusicXML 4.0 + PDF:
  1. Includes every note marked `isLead: true` OR carrying a non-empty `lyric`
     (so typed words are never accidentally dropped).
  2. Full simultaneous-note support:
     - `<chord/>` for stacked entry-cue chords (e.g. M012 / M013)
     - Dual-voice (`<voice>1</voice>` + `<backup>` + `<voice>2</voice>`) when
       two simultaneous notes carry different lyrics (e.g. M031 'To' + '斷')
  3. Restores original punctuation (，。、！？,!.;:) from `lyrics/*.md`.
  4. True repeat barlines (`||: ... :||`) + 1st/2nd Volta endings so repeated
     sections are NOT written out redundantly!
  5. Inserts clean Chinese section rehearsal marks and exports PDF via MuseScore.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

PUNCT_CHARS = set("，。、！？；：,.!?;:")
PC_TO_STEP_ALTER_FLAT = {
    0: ("C", 0), 1: ("D", -1), 2: ("D", 0), 3: ("E", -1), 4: ("E", 0), 5: ("F", 0),
    6: ("G", -1), 7: ("G", 0), 8: ("A", -1), 9: ("A", 0), 10: ("B", -1), 11: ("B", 0),
}
PC_TO_STEP_ALTER_SHARP = {
    0: ("C", 0), 1: ("C", 1), 2: ("D", 0), 3: ("D", 1), 4: ("E", 0), 5: ("F", 0),
    6: ("F", 1), 7: ("G", 0), 8: ("G", 1), 9: ("A", 0), 10: ("A", 1), 11: ("B", 0),
}
QUALITY_TO_KIND = {
    "major": ("major", ""),
    "minor": ("minor", "m"),
    "major-seventh": ("major-seventh", "maj7"),
    "minor-seventh": ("minor-seventh", "m7"),
    "dominant": ("dominant", "7"),
}


def build_punct_tokens(lyrics_md: Path) -> list[tuple[str, str]]:
    raw = lyrics_md.read_text(encoding="utf-8")
    raw_items = re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?|[\u4e00-\u9fff]|[，。、！？；：,.!?;:]", raw)
    tokens: list[tuple[str, str]] = []
    for item in raw_items:
        if item in PUNCT_CHARS:
            if tokens:
                prev_tok, prev_p = tokens[-1]
                tokens[-1] = (prev_tok, prev_p + item)
        else:
            tokens.append((item, ""))
    return tokens


def norm_tok(s: str) -> str:
    s = (s or "").strip().lower()
    for a, b in [("祢", "你"), ("盪", "燙"), ("擔", "膽"), ("去", "共")]:
        s = s.replace(a, b)
    return re.sub(r"[，。、！？；：,.!?;:\s\-]+", "", s)


def restore_punctuation_on_notes(notes: list[dict], lyrics_md: Path) -> int:
    if not lyrics_md.exists():
        return 0
    ref_tokens = build_punct_tokens(lyrics_md)
    if not ref_tokens:
        return 0
    ref_idx = 0
    added = 0
    for n in notes:
        lyr = (n.get("lyric") or "").strip()
        if not lyr or lyr[-1] in PUNCT_CHARS:
            continue
        key = norm_tok(lyr)
        if not key:
            continue
        match_i = -1
        for k in range(ref_idx, min(len(ref_tokens), ref_idx + 7)):
            rk = norm_tok(ref_tokens[k][0])
            if rk == key or (len(key) >= 2 and (rk in key or key in rk)):
                match_i = k
                break
        if match_i < 0:
            for k in range(len(ref_tokens)):
                rk = norm_tok(ref_tokens[k][0])
                if rk == key and ref_tokens[k][1]:
                    match_i = k
                    break
        if match_i >= 0:
            punct = ref_tokens[match_i][1]
            if punct:
                n["lyric"] = lyr + punct
                added += 1
            ref_idx = match_i + 1
    return added


def _emit_duration_chunks(dur_ticks: int) -> list[tuple[int, str, bool]]:
    """Decompose ticks (divisions=4 -> quarter=4) into clean writable notation units."""
    # (ticks, type_name, dotted)
    palette = [
        (16, "whole", False),
        (12, "half", True),
        (8, "half", False),
        (6, "quarter", True),
        (4, "quarter", False),
        (3, "eighth", True),
        (2, "eighth", False),
        (1, "16th", False),
    ]
    out: list[tuple[int, str, bool]] = []
    rem = max(0, dur_ticks)
    while rem > 0:
        for t, name, dot in palette:
            if rem >= t:
                out.append((t, name, dot))
                rem -= t
                break
    return out


def _pitch_el(midi: int, use_flats: bool) -> ET.Element:
    pc = midi % 12
    octave = (midi // 12) - 1
    step, alter = (PC_TO_STEP_ALTER_FLAT if use_flats else PC_TO_STEP_ALTER_SHARP)[pc]
    p = ET.Element("pitch")
    ET.SubElement(p, "step").text = step
    if alter != 0:
        ET.SubElement(p, "alter").text = str(alter)
    ET.SubElement(p, "octave").text = str(octave)
    return p


def _append_rest(meas: ET.Element, dur_ticks: int, voice: int) -> None:
    for t, name, dot in _emit_duration_chunks(dur_ticks):
        ne = ET.SubElement(meas, "note")
        ET.SubElement(ne, "rest")
        ET.SubElement(ne, "duration").text = str(t)
        ET.SubElement(ne, "voice").text = str(voice)
        ET.SubElement(ne, "type").text = name
        if dot:
            ET.SubElement(ne, "dot")


def _append_chord_symbol(meas: ET.Element, root_pc: int, quality: str, use_flats: bool) -> None:
    step, alter = (PC_TO_STEP_ALTER_FLAT if use_flats else PC_TO_STEP_ALTER_SHARP)[root_pc % 12]
    kind, _ = QUALITY_TO_KIND.get(quality, ("major", ""))
    harm = ET.SubElement(meas, "harmony")
    root_el = ET.SubElement(harm, "root")
    ET.SubElement(root_el, "root-step").text = step
    if alter != 0:
        ET.SubElement(root_el, "root-alter").text = str(alter)
    ET.SubElement(harm, "kind").text = kind


def _append_voice_stream(
    meas: ET.Element,
    bar_ticks: int,
    notes: list[dict],
    voice: int,
    use_flats: bool,
    bar_start_tick: int,
    chords_by_offset: dict[int, list[dict]] | None = None,
) -> None:
    """
    Write one voice inside a measure, preserving simultaneous stacked notes via `<chord/>`.
    """
    # Group notes by exact quantized start offset within the bar
    by_off: dict[int, list[dict]] = {}
    for n in notes:
        off = max(0, min(bar_ticks - 1, int(n["_st_tick"]) - bar_start_tick))
        by_off.setdefault(off, []).append(n)

    cursor = 0
    chord_offsets = sorted(chords_by_offset.keys()) if chords_by_offset else []
    ci = 0

    for off in sorted(by_off.keys()):
        # Emit any harmony symbols that fall before or at this note
        while ci < len(chord_offsets) and chord_offsets[ci] <= off:
            coff = chord_offsets[ci]
            if coff > cursor:
                _append_rest(meas, coff - cursor, voice)
                cursor = coff
            for ch in chords_by_offset[coff]:
                _append_chord_symbol(meas, int(ch["rootPc"]), str(ch["quality"]), use_flats)
            ci += 1

        if off > cursor:
            _append_rest(meas, off - cursor, voice)
            cursor = off
        elif off < cursor:
            # Overlapping continuation within the same voice: skip overlapping head rather than corrupt measure length
            continue

        grp = by_off[off]
        # Primary note determines group duration (clipped to next event or end of bar)
        next_offs = [k for k in sorted(by_off.keys()) if k > off]
        next_limit = next_offs[0] if next_offs else bar_ticks
        max_dur = max(1, min(bar_ticks - off, next_limit - off))
        grp_dur = max(1, min(max_dur, max(int(n["_en_tick"]) - int(n["_st_tick"]) for n in grp)))

        chunks = _emit_duration_chunks(grp_dur)
        # Sort highest to lowest so melody sits on top
        grp_sorted = sorted(grp, key=lambda x: -int(x["midi"]))

        for ch_idx, (t, tname, dot) in enumerate(chunks):
            for n_idx, n in enumerate(grp_sorted):
                ne = ET.SubElement(meas, "note")
                if n_idx > 0:
                    ET.SubElement(ne, "chord")
                ne.append(_pitch_el(int(n["midi"]), use_flats))
                ET.SubElement(ne, "duration").text = str(t)
                ET.SubElement(ne, "voice").text = str(voice)
                ET.SubElement(ne, "type").text = tname
                if dot:
                    ET.SubElement(ne, "dot")
                is_tie_stop = (ch_idx > 0) or (ch_idx == 0 and bool(n.get("_tie_stop")))
                is_tie_start = (ch_idx < len(chunks) - 1) or (ch_idx == len(chunks) - 1 and bool(n.get("_tie_start")))
                if is_tie_stop or is_tie_start:
                    if is_tie_stop:
                        ET.SubElement(ne, "tie", {"type": "stop"})
                    if is_tie_start:
                        ET.SubElement(ne, "tie", {"type": "start"})
                    notations = ET.SubElement(ne, "notations")
                    if is_tie_stop:
                        ET.SubElement(notations, "tied", {"type": "stop"})
                    if is_tie_start:
                        ET.SubElement(notations, "tied", {"type": "start"})
                # Attach lyric on first non-continuation chunk only
                if ch_idx == 0 and not n.get("_tie_stop"):
                    lyr = (n.get("lyric") or "").strip()
                    if lyr:
                        le = ET.SubElement(ne, "lyric", {"number": str(voice)})
                        ET.SubElement(le, "syllabic").text = "single"
                        ET.SubElement(le, "text").text = lyr
        cursor += grp_dur

    # Emit remaining chord symbols in this bar
    while ci < len(chord_offsets):
        coff = chord_offsets[ci]
        if coff > cursor:
            _append_rest(meas, coff - cursor, voice)
            cursor = coff
        for ch in chords_by_offset[coff]:
            _append_chord_symbol(meas, int(ch["rootPc"]), str(ch["quality"]), use_flats)
        ci += 1

    if cursor < bar_ticks:
        _append_rest(meas, bar_ticks - cursor, voice)


def write_polyphonic_musicxml(
    out_xml: Path,
    title: str,
    bpm: float,
    key_fifths: int,
    notes: list[dict],
    chords: list[dict],
    kept_song_bars: list[int],
    section_labels: dict[int, str],
    repeat_start: int | None,
    ending1_range: tuple[int, int] | None,
    ending2_start: int | None,
    divisions: int = 4,
) -> tuple[int, int]:
    """
    Write clean MusicXML 4.0 supporting `<chord/>`, dual-voice lyrics, and Volta repeats.
    Returns `(num_section_labels, num_repeat_markers)`.
    """
    bar_ticks = 4 * divisions
    use_flats = key_fifths < 0

    # Quantize & deduplicate exact (start_tick, midi) notes while preserving lyrics
    dedup_map: dict[tuple[int, int], dict] = {}
    for n in notes:
        st_t = max(0, int(round(float(n["startBeat"]) * divisions)))
        en_t = max(st_t + 1, int(round(float(n["endBeat"]) * divisions)))
        key = (st_t, int(n["midi"]))
        if key in dedup_map:
            if not dedup_map[key].get("lyric") and (n.get("lyric") or "").strip():
                dedup_map[key]["lyric"] = n["lyric"]
            if en_t > dedup_map[key]["_en_tick"]:
                dedup_map[key]["_en_tick"] = en_t
        else:
            cp = dict(n)
            cp["_st_tick"] = st_t
            cp["_en_tick"] = en_t
            dedup_map[key] = cp
    q_notes = sorted(dedup_map.values(), key=lambda x: (x["_st_tick"], -int(x["midi"])))

    # Bucket notes by 1-based song bar, splitting cross-bar notes into tied continuations
    notes_by_bar: dict[int, list[dict]] = {}
    for n in q_notes:
        cur_st = n["_st_tick"]
        total_en = n["_en_tick"]
        first_seg = True
        while cur_st < total_en:
            bnum = (cur_st // bar_ticks) + 1
            bar_end = bnum * bar_ticks
            seg_en = min(total_en, bar_end)
            seg = dict(n)
            seg["_st_tick"] = cur_st
            seg["_en_tick"] = seg_en
            seg["_tie_stop"] = not first_seg
            seg["_tie_start"] = seg_en < total_en
            if not first_seg:
                seg["lyric"] = ""
            notes_by_bar.setdefault(bnum, []).append(seg)
            cur_st = seg_en
            first_seg = False

    # Bucket chords by 1-based song bar -> tick offset within bar
    chords_by_bar: dict[int, dict[int, list[dict]]] = {}
    for ch in chords:
        ct = max(0, int(round(float(ch["startBeat"]) * divisions)))
        bnum = (ct // bar_ticks) + 1
        off = ct % bar_ticks
        chords_by_bar.setdefault(bnum, {}).setdefault(off, []).append(ch)

    score = ET.Element("score-partwise", {"version": "4.0"})
    work = ET.SubElement(score, "work")
    ET.SubElement(work, "work-title").text = title
    plist = ET.SubElement(score, "part-list")
    sp = ET.SubElement(plist, "score-part", {"id": "P1"})
    ET.SubElement(sp, "part-name").text = "主唱旋律 (Voice)"
    part = ET.SubElement(score, "part", {"id": "P1"})

    lbl_cnt = 0
    rep_cnt = 0

    for out_idx, orig_bar in enumerate(kept_song_bars, start=1):
        meas = ET.SubElement(part, "measure", {"number": str(out_idx)})

        # Left barline: forward repeat or ending start
        left_needs = (repeat_start == orig_bar) or (ending1_range and orig_bar == ending1_range[0]) or (ending2_start == orig_bar)
        if left_needs:
            bl = ET.SubElement(meas, "barline", {"location": "left"})
            if repeat_start == orig_bar:
                ET.SubElement(bl, "bar-style").text = "heavy-light"
                ET.SubElement(bl, "repeat", {"direction": "forward"})
                rep_cnt += 1
            if ending1_range and orig_bar == ending1_range[0]:
                ET.SubElement(bl, "ending", {"number": "1", "type": "start"}).text = "1."
                rep_cnt += 1
            if ending2_start == orig_bar:
                ET.SubElement(bl, "ending", {"number": "2", "type": "start"}).text = "2."
                rep_cnt += 1

        if out_idx == 1:
            attrs = ET.SubElement(meas, "attributes")
            ET.SubElement(attrs, "divisions").text = str(divisions)
            ke = ET.SubElement(attrs, "key")
            ET.SubElement(ke, "fifths").text = str(key_fifths)
            ET.SubElement(ke, "mode").text = "major"
            te = ET.SubElement(attrs, "time")
            ET.SubElement(te, "beats").text = "4"
            ET.SubElement(te, "beat-type").text = "4"
            cl = ET.SubElement(attrs, "clef")
            ET.SubElement(cl, "sign").text = "G"
            ET.SubElement(cl, "line").text = "2"

            direction = ET.SubElement(meas, "direction", {"placement": "above"})
            dt = ET.SubElement(direction, "direction-type")
            mm = ET.SubElement(dt, "metronome")
            ET.SubElement(mm, "beat-unit").text = "quarter"
            ET.SubElement(mm, "per-minute").text = str(int(round(bpm)))
            ET.SubElement(direction, "sound", {"tempo": str(round(bpm, 2))})

        if orig_bar in section_labels:
            direction = ET.SubElement(meas, "direction", {"placement": "above"})
            dt = ET.SubElement(direction, "direction-type")
            reh = ET.SubElement(dt, "rehearsal", {"font-weight": "bold", "enclosure": "rectangle"})
            reh.text = section_labels[orig_bar]
            lbl_cnt += 1

        bar_start_tick = (orig_bar - 1) * bar_ticks
        b_notes = notes_by_bar.get(orig_bar, [])

        # Split into Voice 1 & Voice 2 ONLY when simultaneous notes have different lyrics
        v1: list[dict] = []
        v2: list[dict] = []
        by_st: dict[int, list[dict]] = {}
        for n in b_notes:
            by_st.setdefault(n["_st_tick"], []).append(n)
        for st_t in sorted(by_st.keys()):
            grp = sorted(by_st[st_t], key=lambda x: -int(x["midi"]))
            lyr_set = {(n.get("lyric") or "").strip() for n in grp if (n.get("lyric") or "").strip()}
            if len(lyr_set) >= 2:
                v1.append(grp[0])
                v2.extend(grp[1:])
            else:
                v1.extend(grp)

        _append_voice_stream(meas, bar_ticks, v1, 1, use_flats, bar_start_tick, chords_by_bar.get(orig_bar))
        if v2:
            bk = ET.SubElement(meas, "backup")
            ET.SubElement(bk, "duration").text = str(bar_ticks)
            _append_voice_stream(meas, bar_ticks, v2, 2, use_flats, bar_start_tick, None)

        # Right barline: backward repeat at end of 1st ending, or discontinue 2nd ending
        right_end1 = ending1_range and orig_bar == ending1_range[1]
        right_end2 = ending2_start is not None and orig_bar == ending2_start + 1
        if right_end1 or right_end2:
            br = ET.SubElement(meas, "barline", {"location": "right"})
            if right_end1:
                ET.SubElement(br, "bar-style").text = "light-heavy"
                ET.SubElement(br, "ending", {"number": "1", "type": "stop"})
                ET.SubElement(br, "repeat", {"direction": "backward"})
                rep_cnt += 1
            elif right_end2:
                ET.SubElement(br, "ending", {"number": "2", "type": "discontinue"})
                rep_cnt += 1

    # Final barline on last measure
    last_m = part.findall("measure")[-1]
    br_end = ET.SubElement(last_m, "barline", {"location": "right"})
    ET.SubElement(br_end, "bar-style").text = "light-heavy"

    out_xml.parent.mkdir(parents=True, exist_ok=True)
    tree = ET.ElementTree(score)
    ET.indent(tree, space="  ")
    tree.write(out_xml, encoding="utf-8", xml_declaration=True)
    return lbl_cnt, rep_cnt


def main() -> int:
    parser = argparse.ArgumentParser(description="Finalize Piano Roll JSON -> polyphonic punctuated MusicXML + Volta repeats + PDF")
    parser.add_argument("state_json", type=Path)
    parser.add_argument("--lyrics-md", type=Path, default=ROOT_DIR / "lyrics" / "OnTheFrontline.md")
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--title", default="On The Frontline")
    parser.add_argument("--repeat-volta", action="store_true", help="Apply clean M022-M051 ||: 1.[M052-M056] :|| 2.[M087-M109] repeat")
    parser.add_argument("--pdf", action="store_true")
    args = parser.parse_args()

    data = json.loads(args.state_json.read_text(encoding="utf-8"))
    bpm = float(data.get("bpm") or 124.0)
    key_fifths = int(data.get("keyFifths") or -1)

    # IMPORTANT: Include every note marked isLead OR carrying a non-empty lyric!
    raw_notes = [
        dict(n)
        for n in data.get("notes", [])
        if n.get("isLead") or (n.get("lyric") or "").strip()
    ]
    raw_notes.sort(key=lambda x: (float(x["startBeat"]), -int(x["midi"])))

    punct_added = restore_punctuation_on_notes(raw_notes, args.lyrics_md)
    total_song_bars = max(
        int(math.ceil(max((float(n["endBeat"]) for n in raw_notes), default=4.0) / 4.0)),
        109,
    )

    if args.repeat_volta:
        # Option A: remove duplicate middle copy M057..M086 and use Volta 1./2.
        kept_bars = [b for b in range(1, total_song_bars + 1) if not (57 <= b <= 86)]
        repeat_start = 22
        ending1_range = (52, 56)
        ending2_start = 87
        section_labels = {
            6: "前奏",
            14: "正歌 1",
            22: "正歌 2",
            37: "副歌 1",
            53: "間奏",
            88: "副歌 2",
        }
    else:
        kept_bars = list(range(1, total_song_bars + 1))
        repeat_start = None
        ending1_range = None
        ending2_start = None
        section_labels = {
            6: "前奏",
            14: "正歌 1",
            22: "正歌 2",
            37: "副歌 1",
            53: "間奏",
            57: "正歌 3",
            72: "副歌 2",
            93: "副歌 2",
        }

    lbl_cnt, rep_cnt = write_polyphonic_musicxml(
        out_xml=args.output,
        title=args.title,
        bpm=bpm,
        key_fifths=key_fifths,
        notes=raw_notes,
        chords=data.get("chords", []),
        kept_song_bars=kept_bars,
        section_labels=section_labels,
        repeat_start=repeat_start,
        ending1_range=ending1_range,
        ending2_start=ending2_start,
        divisions=4,
    )

    print(
        f"DONE | Bars={len(kept_bars)} | Notes={len(raw_notes)} | "
        f"Lyrics={sum(1 for n in raw_notes if (n.get('lyric') or '').strip())} | "
        f"PunctRestored={punct_added} | SectionMarks={lbl_cnt} | RepeatMarkers={rep_cnt}"
    )
    print(f"  MusicXML: {args.output}")

    if args.pdf:
        mscore = shutil.which("mscore") or shutil.which("musescore")
        if mscore:
            pdf_path = args.output.with_suffix(".pdf")
            subprocess.run([mscore, "-o", str(pdf_path), str(args.output)], check=True)
            print(f"  PDF:      {pdf_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
