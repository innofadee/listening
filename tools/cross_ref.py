#!/usr/bin/env python3
"""
Cross-reference three sources per bar to spot harmony conflicts, verify pitches,
compensate MuScriptor vocal gaps with GAME, and leverage repetition mappings:
  1. GAME MusicXML (monophonic Cantonese vocal draft)
  2. MuScriptor MIDI `voice` track (polyphonic rhythm + harmony candidates)
  3. `*-bars.json` (aligned BPM, key, per-bar chords, lyrics, repeatOf map)

Outputs:
  <prefix>.xref.json
  <prefix>.xref.md
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import mido

ROOT_DIR = Path(__file__).resolve().parent.parent
PC_NAMES_FLAT = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
STEP_TO_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
FIFTHS_TO_MAJOR_PC = {
    0: 0, 1: 7, 2: 2, 3: 9, 4: 4, 5: 11, 6: 6,
    -1: 5, -2: 10, -3: 3, -4: 8, -5: 1, -6: 6,
}
MAJOR_SCALE = {0, 2, 4, 5, 7, 9, 11}
NAME_TO_PC = {
    "C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4,
    "F": 5, "F#": 6, "Gb": 6, "G": 7, "G#": 8, "Ab": 8, "A": 9,
    "A#": 10, "Bb": 10, "B": 11,
}


def midi_label(m: int) -> str:
    return f"{PC_NAMES_FLAT[m % 12]}{(m // 12) - 1}"


def parse_chord_pcs(chord_str: str) -> set[int]:
    pcs: set[int] = set()
    for tok in re.split(r"[/\s]+", chord_str or ""):
        tok = tok.strip()
        m = re.match(r"^([A-G][#b]?)(m?)", tok)
        if not m:
            continue
        root = NAME_TO_PC.get(m.group(1))
        if root is None:
            continue
        ivs = (0, 3, 7) if m.group(2) == "m" else (0, 4, 7)
        for iv in ivs:
            pcs.add((root + iv) % 12)
    return pcs


def read_musicxml_notes_by_bar(xml_path: Path, start_bar: int = 1) -> tuple[dict[int, list[dict]], int]:
    """Return ({song_bar: [{midi, beat, dur, lyric}]}, key_fifths)."""
    tree = ET.parse(xml_path)
    root = tree.getroot()
    divisions = 1
    key_fifths = 0
    by_bar: dict[int, list[dict]] = {}

    part = root.find("part")
    if part is None:
        return by_bar, key_fifths

    for idx, meas in enumerate(part.findall("measure")):
        song_bar = start_bar + idx
        attrs = meas.find("attributes")
        if attrs is not None:
            div_el = attrs.find("divisions")
            if div_el is not None and div_el.text:
                divisions = max(1, int(div_el.text))
            key_el = attrs.find("key/fifths")
            if key_el is not None and key_el.text:
                key_fifths = int(key_el.text)
        beat = 0.0
        notes: list[dict] = []
        for el in meas:
            if el.tag == "backup":
                d = int(el.findtext("duration") or "0")
                beat -= d / divisions
                continue
            if el.tag == "forward":
                d = int(el.findtext("duration") or "0")
                beat += d / divisions
                continue
            if el.tag != "note":
                continue
            dur = int(el.findtext("duration") or "0") / divisions
            is_chord = el.find("chord") is not None
            pitch_el = el.find("pitch")
            if pitch_el is not None:
                step = pitch_el.findtext("step") or "C"
                alter = int(round(float(pitch_el.findtext("alter") or "0")))
                octave = int(pitch_el.findtext("octave") or "4")
                midi = (octave + 1) * 12 + STEP_TO_PC.get(step, 0) + alter
                lyric = (el.findtext("lyric/text") or "").strip()
                notes.append({
                    "midi": midi,
                    "beat": round(beat, 3),
                    "dur": round(dur, 3),
                    "lyric": lyric,
                })
            if not is_chord:
                beat += dur
        by_bar[song_bar] = notes
    return by_bar, key_fifths


def read_muscriptor_voice_by_bar(mid_path: Path, beats_per_bar: int = 4) -> dict[int, list[dict]]:
    mid = mido.MidiFile(str(mid_path))
    tpb = mid.ticks_per_beat
    by_bar: dict[int, list[dict]] = {}
    for tr in mid.tracks:
        t_name = " ".join(m.name for m in tr if m.type == "track_name").lower()
        if "voice" not in t_name and "vocal" not in t_name:
            continue
        tick = 0
        active: dict[int, list[int]] = {}
        for msg in tr:
            tick += msg.time
            if msg.type == "note_on" and msg.velocity > 0:
                active.setdefault(msg.note, []).append(tick)
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                if active.get(msg.note):
                    st = active[msg.note].pop(0)
                    st_b = st / tpb
                    en_b = tick / tpb
                    if en_b <= st_b:
                        continue
                    bar_num = int(st_b // beats_per_bar) + 1
                    by_bar.setdefault(bar_num, []).append({
                        "midi": int(msg.note),
                        "beat": round(st_b - (bar_num - 1) * beats_per_bar, 3),
                        "dur": round(en_b - st_b, 3),
                    })
    for bar_num in by_bar:
        by_bar[bar_num].sort(key=lambda x: (x["beat"], -x["midi"]))
    return by_bar


def main() -> int:
    parser = argparse.ArgumentParser(description="Cross-reference GAME MusicXML vs MuScriptor MIDI vs bars JSON")
    parser.add_argument("--game-xml", type=Path, required=True)
    parser.add_argument("--midi", type=Path, required=True)
    parser.add_argument("--bars-json", type=Path, required=True)
    parser.add_argument("--start-bar", type=int, default=13, help="Song bar number corresponding to measure 1 of GAME MusicXML")
    parser.add_argument("-o", "--output", type=Path, required=True, help="Output prefix (writes .xref.json and .xref.md)")
    args = parser.parse_args()

    bars_data = json.loads(args.bars_json.read_text(encoding="utf-8"))
    bars_by_num = {int(b["bar"]): b for b in bars_data.get("bars") or []}

    # Build bar -> repeatOf source bar lookup from sections
    repeat_src_by_bar: dict[int, tuple[int, float]] = {}
    for sec in bars_data.get("sections") or []:
        rep = sec.get("repeatOf")
        if not rep:
            continue
        s0, s1 = int(sec["startBar"]), int(sec["endBar"])
        src0 = int(rep["srcStartBar"])
        sim = float(rep.get("similarity") or 0.0)
        for bn in range(s0, s1 + 1):
            repeat_src_by_bar[bn] = (src0 + (bn - s0), sim)

    game_by_bar, key_fifths = read_musicxml_notes_by_bar(args.game_xml, start_bar=args.start_bar)
    musc_by_bar = read_muscriptor_voice_by_bar(args.midi, beats_per_bar=4)

    tonic_pc = FIFTHS_TO_MAJOR_PC.get(key_fifths, 5)
    diatonic_pcs = {(tonic_pc + iv) % 12 for iv in MAJOR_SCALE}

    all_bars = sorted(set(game_by_bar.keys()) | set(musc_by_bar.keys()) | {bn for bn in bars_by_num if bn >= args.start_bar})
    rows: list[dict] = []
    status_counts: Counter = Counter()

    for bn in all_bars:
        binfo = bars_by_num.get(bn) or {}
        chord_str = str(binfo.get("chord") or "")
        lyric_str = str(binfo.get("lyric") or "").strip()
        chord_pcs = parse_chord_pcs(chord_str)

        g_notes = game_by_bar.get(bn) or []
        m_notes = musc_by_bar.get(bn) or []

        g_midis = [n["midi"] for n in g_notes]
        m_midis = [n["midi"] for n in m_notes]
        m_pcs = {m % 12 for m in m_midis}

        # Check key / chord fit for GAME notes
        out_of_key = [midi_label(m) for m in g_midis if (m % 12) not in diatonic_pcs]
        in_chord_ratio = (
            round(sum(1 for m in g_midis if (m % 12) in chord_pcs) / len(g_midis), 2)
            if (g_midis and chord_pcs) else None
        )

        # Cross-reference GAME vs MuScriptor voice pitch sets (pitch-class & exact)
        match_ratio = None
        if g_midis and m_midis:
            hits = 0
            for gm in g_midis:
                if (gm % 12) in m_pcs or any(abs(gm - mm) <= 1 for mm in m_midis):
                    hits += 1
            match_ratio = round(hits / len(g_midis), 2)
            if match_ratio >= 0.65:
                status = "agree"
            else:
                status = "conflict"
        elif g_midis and not m_midis:
            status = "game_only"
        elif m_midis and not g_midis:
            status = "muscriptor_only"
        else:
            status = "empty"

        # Flag out-of-key notes for extra attention
        needs_review = (status == "conflict") or (len(out_of_key) >= 2)
        rep_info = repeat_src_by_bar.get(bn)
        status_counts[status] += 1

        rows.append({
            "bar": bn,
            "chord": chord_str,
            "lyric": lyric_str,
            "status": status,
            "needsReview": needs_review,
            "gameCount": len(g_midis),
            "muscriptorCount": len(m_midis),
            "gamePitches": [midi_label(m) for m in g_midis],
            "muscriptorPitches": sorted({midi_label(m) for m in m_midis}),
            "matchRatio": match_ratio,
            "chordFit": in_chord_ratio,
            "outOfKey": out_of_key,
            "repeatOfBar": rep_info[0] if rep_info else None,
            "repeatSim": rep_info[1] if rep_info else None,
        })

    summary = {
        "totalBars": len(rows),
        "counts": dict(status_counts),
        "reviewBars": [r["bar"] for r in rows if r["needsReview"]],
        "copyableFromRepeat": sum(1 for r in rows if r["repeatOfBar"] is not None),
        "keyFifths": key_fifths,
    }

    out_json = args.output.with_suffix(".xref.json")
    out_md = args.output.with_suffix(".xref.md")
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(
        json.dumps({"summary": summary, "bars": rows}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # Markdown report
    lines = [
        "# 交叉比對報告：GAME vs MuScriptor vs 和弦/重複表",
        "",
        "## 1. 總覽",
        f"- 涵蓋小節：`M{all_bars[0]:03d}–M{all_bars[-1]:03d}`（共 `{len(rows)}` 小節）",
        f"- ✅ **一致 (`agree`)**：`{status_counts['agree']}` 小節",
        f"- ⚠️ **衝突 (`conflict`)**：`{status_counts['conflict']}` 小節（兩邊音高不同，疑似跳和聲，優先試聽）",
        f"- 🟢 **僅 GAME (`game_only`)**：`{status_counts['game_only']}` 小節（MuScriptor 漏抓，已由 GAME 補上）",
        f"- 🔵 **僅 MuScriptor (`muscriptor_only`)**：`{status_counts['muscriptor_only']}` 小節",
        f"- 🔁 **可由重複段複製**：`{summary['copyableFromRepeat']}` 小節",
        f"- 🎯 **建議優先試聽修正**：`{len(summary['reviewBars'])}` 小節",
        "",
        "## 2. 優先試聽清單（衝突 / ≥2 個調外音）",
        "| 小節 | 和弦 | 歌詞 | 狀態 | GAME 音高 | MuScriptor 候選 | 調外音 | 重複來源 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        if not r["needsReview"]:
            continue
        rep_txt = f"M{r['repeatOfBar']:03d}" if r["repeatOfBar"] else "–"
        ook = " ".join(r["outOfKey"]) if r["outOfKey"] else "–"
        lines.append(
            f"| M{r['bar']:03d} | `{r['chord']}` | {r['lyric'][:18]} | `{r['status']}` | "
            f"`{' '.join(r['gamePitches'])}` | `{' '.join(r['muscriptorPitches'])}` | `{ook}` | {rep_txt} |"
        )
    lines.append("")

    lines.append("## 3. 逐小節完整對照表")
    lines.append("| 小節 | 和弦 | 狀態 | GAME | MuSc | 一致度 | 和弦吻合 | 重複來源 |")
    lines.append("| --- | --- | :---: | ---: | ---: | ---: | ---: | :---: |")
    for r in rows:
        mr = f"{int(r['matchRatio']*100)}%" if r["matchRatio"] is not None else "–"
        cf = f"{int(r['chordFit']*100)}%" if r["chordFit"] is not None else "–"
        rep_txt = f"M{r['repeatOfBar']:03d}" if r["repeatOfBar"] else "–"
        lines.append(
            f"| M{r['bar']:03d} | `{r['chord']}` | `{r['status']}` | "
            f"{r['gameCount']} | {r['muscriptorCount']} | {mr} | {cf} | {rep_txt} |"
        )
    lines.append("")

    out_md.write_text("\n".join(lines), encoding="utf-8")
    print(
        f"DONE | agree={status_counts['agree']} conflict={status_counts['conflict']} "
        f"game_only={status_counts['game_only']} review={len(summary['reviewBars'])} "
        f"copyable={summary['copyableFromRepeat']}"
    )
    print(f"  JSON:     {out_json}")
    print(f"  Markdown: {out_md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
