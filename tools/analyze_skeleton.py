#!/usr/bin/env python3
"""
Step 3 + Step 4: Analyze a multi-track MuScriptor MIDI skeleton:
- Key, BPM, time signature, Beat Map (bar start times in seconds)
- Per-bar symbolic chord progression (from harmony + filtered bass tracks)
- Self-similarity repetition detection & heuristic section labels
  (Intro, Verse, Pre-Chorus, Chorus, Bridge, Instrumental, Outro)
- Outputs:
    <output>.analysis.json  (machine-readable for bar_sheet / piano_roll / MusicXML)
    <output>.analysis.md    (human-readable song map with chord progressions)
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

import mido

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from listening.paths import get_data_dir
from listening.transcription import detect_key_from_chroma

PC_NAMES_FLAT = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
_FIFTHS_TO_MAJOR_PC = {
    0: 0, 1: 7, 2: 2, 3: 9, 4: 4, 5: 11, 6: 6,
    -1: 5, -2: 10, -3: 3, -4: 8, -5: 1, -6: 6,
}


def pc_name(pc: int, use_flats: bool = True) -> str:
    if use_flats:
        return PC_NAMES_FLAT[pc % 12]
    sharps = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
    return sharps[pc % 12]


def chord_label(root_pc: int, quality: str, use_flats: bool = True) -> str:
    name = pc_name(root_pc, use_flats=use_flats)
    return f"{name}m" if quality == "minor" else name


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


def extract_tempo_and_meter(mid: mido.MidiFile) -> tuple[float, int, int]:
    bpm = 120.0
    num, den = 4, 4
    found_bpm = False
    found_sig = False
    for tr in mid.tracks:
        for msg in tr:
            if msg.type == "set_tempo" and not found_bpm:
                bpm = round(mido.tempo2bpm(msg.tempo), 2)
                found_bpm = True
            elif msg.type == "time_signature" and not found_sig:
                num, den = int(msg.numerator), int(msg.denominator)
                found_sig = True
        if found_bpm and found_sig:
            break
    return bpm, num, den


def format_mmss(sec: float) -> str:
    sec = max(0.0, sec)
    m = int(sec // 60)
    s = sec - m * 60
    return f"{m:02d}:{s:04.1f}"


def cosine_sim(a: list[float], b: list[float]) -> float:
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na < 1e-8 or nb < 1e-8:
        return 0.0
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


def infer_window_chord(
    harm_notes: list[tuple[float, float, int]],
    bass_notes: list[tuple[float, float, int]],
    b0: float,
    b1: float,
    templates: list[tuple[int, str, list[float], float]],
    use_flats: bool,
) -> tuple[str, int, str, float]:
    """Return (label, root_pc, quality, score) for beats [b0, b1)."""
    pc_w = [0.0] * 12
    for st, en, midi in harm_notes:
        if en <= b0 or st >= b1:
            continue
        ov = min(en, b1) - max(st, b0)
        if ov > 0:
            pc_w[midi % 12] += ov

    bass_w = Counter()
    for st, en, midi in bass_notes:
        if midi > 55:  # ignore spurious high-octave bass hallucinations
            continue
        if en <= b0 or st >= b1:
            continue
        ov = min(en, b1) - max(st, b0)
        if ov > 0:
            bass_w[midi % 12] += ov

    norm = math.sqrt(sum(v * v for v in pc_w))
    if norm < 1e-6 and not bass_w:
        return "", -1, "", 0.0
    vec = [v / norm for v in pc_w] if norm >= 1e-6 else [0.0] * 12
    top_bass = bass_w.most_common(1)[0][0] if bass_w else -1

    best_score = -1.0
    best_r, best_q = 0, "major"
    for root, qual, tmpl, prior in templates:
        dot = sum(a * b for a, b in zip(vec, tmpl))
        bass_bonus = 0.28 if root == top_bass else 0.0
        score = (dot + bass_bonus) * prior
        if score > best_score:
            best_score = score
            best_r, best_q = root, qual
    return chord_label(best_r, best_q, use_flats=use_flats), best_r, best_q, round(best_score, 3)


def build_chord_templates(tonic_pc: int) -> list[tuple[int, str, list[float], float]]:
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
    return templates


def bar_overlap_features(
    bars_count: int,
    beats_per_bar: int,
    harm_notes: list[tuple[float, float, int]],
    bass_notes: list[tuple[float, float, int]],
    voice_notes: list[tuple[float, float, int]],
    drum_notes: list[tuple[float, float, int]],
    templates: list[tuple[int, str, list[float], float]],
    bpm: float,
    use_flats: bool,
) -> list[dict]:
    spb = 60.0 / bpm
    bars: list[dict] = []
    for bi in range(bars_count):
        b0 = bi * beats_per_bar
        b1 = b0 + beats_per_bar
        half = beats_per_bar / 2.0

        chroma = [0.0] * 12
        harm_dur = 0.0
        for st, en, midi in harm_notes:
            if en <= b0 or st >= b1:
                continue
            ov = min(en, b1) - max(st, b0)
            if ov > 0:
                chroma[midi % 12] += ov
                harm_dur += ov

        bass_count = sum(1 for st, en, midi in bass_notes if midi <= 55 and en > b0 and st < b1)
        drum_count = sum(1 for st, _, _ in drum_notes if b0 <= st < b1)
        voice_ov = 0.0
        voice_cnt = 0
        voice_pitches: list[int] = []
        for st, en, midi in voice_notes:
            if en <= b0 or st >= b1:
                continue
            ov = min(en, b1) - max(st, b0)
            if ov > 0:
                voice_ov += ov
                voice_pitches.append(midi)
            if b0 <= st < b1:
                voice_cnt += 1

        c_lbl, _, _, c_score = infer_window_chord(harm_notes, bass_notes, b0, b1, templates, use_flats)
        c1, _, _, _ = infer_window_chord(harm_notes, bass_notes, b0, b0 + half, templates, use_flats)
        c2, _, _, _ = infer_window_chord(harm_notes, bass_notes, b0 + half, b1, templates, use_flats)
        chords_bar = [c1] if c1 == c2 or not c2 else [c1, c2]
        if not c1 and c2:
            chords_bar = [c2]

        # Normalize chroma
        c_norm = math.sqrt(sum(x * x for x in chroma))
        chroma_norm = [round(x / c_norm, 4) for x in chroma] if c_norm > 1e-6 else [0.0] * 12

        # Raw activity energy (weighted mix of harmony, bass, drums, voice)
        energy = harm_dur * 0.12 + bass_count * 0.25 + drum_count * 0.08 + voice_ov * 0.25

        bars.append({
            "bar": bi + 1,
            "startBeat": b0,
            "endBeat": b1,
            "startSec": round(b0 * spb, 3),
            "endSec": round(b1 * spb, 3),
            "chord": c_lbl,
            "chords": chords_bar,
            "chordScore": c_score,
            "chroma": chroma_norm,
            "harmDur": round(harm_dur, 2),
            "bassNotes": bass_count,
            "drumHits": drum_count,
            "voiceNotes": voice_cnt,
            "voiceCov": round(min(1.0, voice_ov / beats_per_bar), 3),
            "voicePitchAvg": round(sum(voice_pitches) / len(voice_pitches), 1) if voice_pitches else None,
            "energy": round(energy, 3),
        })
    return bars


def bar_similarity(a: dict, b: dict) -> float:
    cs = cosine_sim(a["chroma"], b["chroma"])
    # Penalize comparing a silent/very sparse bar to a loud bar
    ea, eb = a["energy"], b["energy"]
    e_ratio = min(ea, eb) / max(ea, eb) if max(ea, eb) > 0.1 else 1.0
    # Slight bonus if inferred primary chord matches
    chord_bonus = 0.08 if a["chord"] and a["chord"] == b["chord"] else 0.0
    return min(1.0, 0.78 * cs + 0.14 * e_ratio + chord_bonus)


def segment_sections(bars: list[dict], window: int = 4, min_sim: float = 0.76) -> tuple[list[dict], dict[str, list[dict]]]:
    """
    Partition the song into coherent multi-bar blocks (4/8 bars), cluster repeated blocks
    into groups (A, B, C...), and heuristically label them Intro/Verse/Pre-Chorus/Chorus/Bridge/Outro.
    """
    n = len(bars)
    if n == 0:
        return [], {}

    # 1. Build fixed-size windows (typically 4 bars) and compute pairwise window similarity
    def win_sim(i0: int, j0: int, w: int) -> float:
        vals = [bar_similarity(bars[i0 + k], bars[j0 + k]) for k in range(w)]
        return sum(vals) / len(vals)

    # 2. Identify coarse structural blocks aligned to 4-bar phrase grid using novelty
    step = window
    phrase_starts = list(range(0, n, step))
    # Compute energy/chroma change between consecutive 4-bar phrases
    phrases: list[dict] = []
    for p_idx, st in enumerate(phrase_starts):
        en = min(n, st + step)
        sl = bars[st:en]
        avg_e = sum(b["energy"] for b in sl) / len(sl)
        avg_d = sum(b["drumHits"] for b in sl) / len(sl)
        avg_v = sum(b["voiceCov"] for b in sl) / len(sl)
        avg_vn = sum(b["voiceNotes"] for b in sl) / len(sl)
        chords = [b["chord"] for b in sl]
        phrases.append({
            "idx": p_idx,
            "startIdx": st,
            "endIdx": en,
            "avgEnergy": avg_e,
            "avgDrums": avg_d,
            "avgVoiceCov": avg_v,
            "avgVoiceNotes": avg_vn,
            "chords": chords,
        })

    # Greedy clustering of 4-bar phrases into repeat letters (A, B, C, ...)
    group_reps: list[int] = []  # phrase index representative
    phrase_group: list[str] = []
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    for p in phrases:
        best_g = -1
        best_s = -1.0
        w = p["endIdx"] - p["startIdx"]
        for gi, rep_idx in enumerate(group_reps):
            rep = phrases[rep_idx]
            rw = rep["endIdx"] - rep["startIdx"]
            cmp_w = min(w, rw)
            if cmp_w < 2:
                continue
            s = win_sim(p["startIdx"], rep["startIdx"], cmp_w)
            if s > best_s:
                best_s = s
                best_g = gi
        if best_g >= 0 and best_s >= min_sim:
            phrase_group.append(letters[best_g % len(letters)])
        else:
            gid = len(group_reps)
            group_reps.append(p["idx"])
            phrase_group.append(letters[gid % len(letters)])

    # Merge adjacent phrases that share the same group letter OR are both vocal-empty / very similar
    # First: detect phrase-level sections by grouping exact same-letter or consecutive low-vocal edges
    # Actually keep 8-bar / 4-bar section pairs clean when two phrases repeat together later (e.g. A-B ... A-B -> one block)
    sections_raw: list[dict] = []
    for p, g in zip(phrases, phrase_group):
        p["group"] = g

    # Build contiguous bigram counts to merge repeated 8-bar units (e.g. G1,G2 appearing >=2 times)
    bigram_counts = Counter(
        (phrases[i]["group"], phrases[i + 1]["group"])
        for i in range(len(phrases) - 1)
    )

    i = 0
    while i < len(phrases):
        p = phrases[i]
        # Merge two consecutive identical groups (e.g., B B -> 8-bar B)
        if i + 1 < len(phrases) and phrases[i + 1]["group"] == p["group"]:
            j = i + 1
            while j + 1 < len(phrases) and phrases[j + 1]["group"] == p["group"]:
                j += 1
            sections_raw.append({
                "startIdx": p["startIdx"],
                "endIdx": phrases[j]["endIdx"],
                "groups": [p["group"]],
                "sig": f"{p['group']}",
            })
            i = j + 1
            continue
        # Merge a repeating bigram (e.g., A+B that appears >= 2 times)
        if (
            i + 1 < len(phrases)
            and bigram_counts[(p["group"], phrases[i + 1]["group"])] >= 2
            and p["group"] != phrases[i + 1]["group"]
        ):
            sig = f"{p['group']}-{phrases[i + 1]['group']}"
            sections_raw.append({
                "startIdx": p["startIdx"],
                "endIdx": phrases[i + 1]["endIdx"],
                "groups": [p["group"], phrases[i + 1]["group"]],
                "sig": sig,
            })
            i += 2
            continue
        sections_raw.append({
            "startIdx": p["startIdx"],
            "endIdx": p["endIdx"],
            "groups": [p["group"]],
            "sig": p["group"],
        })
        i += 1

    # Compute stats per raw section
    sig_counts = Counter(s["sig"] for s in sections_raw)
    for s in sections_raw:
        sl = bars[s["startIdx"]:s["endIdx"]]
        s["startBar"] = sl[0]["bar"]
        s["endBar"] = sl[-1]["bar"]
        s["barCount"] = len(sl)
        s["startSec"] = sl[0]["startSec"]
        s["endSec"] = sl[-1]["endSec"]
        s["avgEnergy"] = round(sum(b["energy"] for b in sl) / len(sl), 2)
        s["avgDrums"] = round(sum(b["drumHits"] for b in sl) / len(sl), 1)
        s["avgVoiceCov"] = round(sum(b["voiceCov"] for b in sl) / len(sl), 2)
        s["voiceBars"] = sum(1 for b in sl if b["voiceNotes"] > 0)
        s["chords"] = [b["chord"] for b in sl]
        s["repeatCount"] = sig_counts[s["sig"]]

    # Heuristic section labeling (Intro / Outro / Instrumental / Chorus / Verse / Pre-Chorus / Bridge)
    global_max_e = max((s["avgEnergy"] for s in sections_raw), default=1.0)
    # Candidate Chorus signature: repeated >= 2, has vocal coverage, highest energy
    vocal_repeated = [
        s for s in sections_raw if s["repeatCount"] >= 2 and s["avgVoiceCov"] >= 0.15
    ]
    chorus_sig = None
    if vocal_repeated:
        sig_stats: dict[str, tuple[float, int]] = {}
        for s in vocal_repeated:
            prev_e, cnt = sig_stats.get(s["sig"], (0.0, 0))
            sig_stats[s["sig"]] = (max(prev_e, s["avgEnergy"]), cnt + 1)
        chorus_sig = max(sig_stats.items(), key=lambda kv: kv[1][0] * (1.0 + 0.15 * kv[1][1]))[0]

    # Map each section to a human-readable label
    label_counters: Counter = Counter()
    for idx, s in enumerate(sections_raw):
        is_first = idx == 0
        is_last = idx == len(sections_raw) - 1
        has_vocal = s["avgVoiceCov"] >= 0.08 or s["voiceBars"] >= 2
        if is_first and not has_vocal:
            base = "Intro"
        elif is_last and not has_vocal:
            base = "Outro"
        elif not has_vocal:
            base = "Instrumental"
        elif chorus_sig and s["sig"] == chorus_sig:
            base = "Chorus"
        else:
            # Check if right before a Chorus and higher energy than previous -> Pre-Chorus
            next_is_chorus = (
                idx + 1 < len(sections_raw)
                and chorus_sig is not None
                and sections_raw[idx + 1]["sig"] == chorus_sig
            )
            if idx >= len(sections_raw) * 0.65 and s["repeatCount"] == 1:
                base = "Bridge"
            elif next_is_chorus and s["avgEnergy"] >= 0.55 * global_max_e and idx > 0:
                base = "Pre-Chorus"
            else:
                base = "Verse"
        label_counters[base] += 1
        s["label"] = base
        s["name"] = f"{base} {label_counters[base]}" if base not in ("Intro", "Outro") else base

    # Build repetition map keyed by signature for quick lookup
    rep_groups: dict[str, list[dict]] = defaultdict(list)
    for s in sections_raw:
        if s["repeatCount"] >= 2:
            rep_groups[s["sig"]].append({
                "name": s["name"],
                "bars": f"M{s['startBar']:03d}–M{s['endBar']:03d}",
                "time": f"{format_mmss(s['startSec'])}–{format_mmss(s['endSec'])}",
            })

    # Clean internal indices before export
    sections_out = []
    for s in sections_raw:
        sections_out.append({
            "name": s["name"],
            "label": s["label"],
            "group": s["sig"],
            "repeatCount": s["repeatCount"],
            "startBar": s["startBar"],
            "endBar": s["endBar"],
            "barCount": s["barCount"],
            "startSec": s["startSec"],
            "endSec": s["endSec"],
            "startTime": format_mmss(s["startSec"]),
            "endTime": format_mmss(s["endSec"]),
            "avgEnergy": s["avgEnergy"],
            "avgDrums": s["avgDrums"],
            "avgVoiceCov": s["avgVoiceCov"],
            "voiceBars": s["voiceBars"],
            "chords": s["chords"],
        })

    return sections_out, dict(rep_groups)


def find_shift_invariant_repeats(
    bars: list[dict],
    min_len: int = 8,
    min_sim: float = 0.78,
    max_results: int = 12,
) -> list[dict]:
    """
    Find long repeating bar progressions regardless of 4-bar phase alignment
    (catches repeats shifted by 1–3 bars, e.g. after a 2/4 bar or breakdown).
    """
    n = len(bars)
    if n < min_len * 2:
        return []

    # Precompute pairwise similarity matrix (chroma + chord match, energy-agnostic so
    # an instrumental intro/chorus still matches a vocal verse/chorus!)
    sim: list[list[float]] = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            cs = cosine_sim(bars[i]["chroma"], bars[j]["chroma"])
            cb = 0.15 if bars[i]["chord"] and bars[i]["chord"] == bars[j]["chord"] else 0.0
            v = min(1.0, 0.85 * cs + cb)
            sim[i][j] = v
            sim[j][i] = v

    found: list[dict] = []
    # Scan diagonals offset = j - i >= min_len
    for offset in range(min_len, n - min_len + 1):
        i = 0
        while i + offset < n:
            if sim[i][i + offset] >= min_sim - 0.12:
                start_i = i
                vals: list[float] = []
                while i + offset < n and sim[i][i + offset] >= min_sim - 0.15:
                    vals.append(sim[i][i + offset])
                    i += 1
                # Trim weak edges
                while vals and vals[0] < min_sim:
                    vals.pop(0)
                    start_i += 1
                while vals and vals[-1] < min_sim:
                    vals.pop()
                length = len(vals)
                if length >= min_len:
                    avg_s = sum(vals) / length
                    if avg_s >= min_sim:
                        j = start_i + offset
                        # Avoid overlapping self-match within the same block
                        if j >= start_i + length:
                            found.append({
                                "aStartBar": start_i + 1,
                                "aEndBar": start_i + length,
                                "bStartBar": j + 1,
                                "bEndBar": j + length,
                                "length": length,
                                "offsetBars": offset,
                                "phaseShift": offset % 4,
                                "similarity": round(avg_s, 3),
                                "chords": [bars[k]["chord"] for k in range(start_i, start_i + length)],
                            })
            else:
                i += 1

    # Sort longest first, then highest similarity; drop dominated/sub-range duplicates
    found.sort(key=lambda x: (-x["length"], -x["similarity"]))
    kept: list[dict] = []
    for cand in found:
        overlaps = False
        for k in kept:
            ov_a = min(cand["aEndBar"], k["aEndBar"]) - max(cand["aStartBar"], k["aStartBar"]) + 1
            ov_b = min(cand["bEndBar"], k["bEndBar"]) - max(cand["bStartBar"], k["bStartBar"]) + 1
            if ov_a >= cand["length"] * 0.7 and ov_b >= cand["length"] * 0.7:
                overlaps = True
                break
        if not overlaps:
            kept.append(cand)
        if len(kept) >= max_results:
            break
    return kept


def write_markdown_report(path: Path, data: dict) -> None:
    lines: list[str] = []
    lines.append(f"# Song Skeleton Analysis: `{data['sourceMidi']}`")
    lines.append("")
    lines.append("## 1. 歌曲基本資訊（Step 3）")
    lines.append(f"- **速度 (BPM)**：`{data['bpm']}`")
    lines.append(f"- **拍號**：`{data['timeSignature']}`")
    lines.append(f"- **調性 (Key)**：`{data['key']}` (`fifths={data['keyFifths']}`)")
    lines.append(f"- **總長度**：`{format_mmss(data['durationSec'])}`（共 `{data['totalBars']}` 小節）")
    lines.append("")

    lines.append("## 2. 音軌摘要")
    lines.append("| 音軌 | 音符數 | 音域 (MIDI) | 涵蓋小節 |")
    lines.append("| --- | ---: | --- | --- |")
    for tr in data["tracks"]:
        lines.append(
            f"| `{tr['name']}` | {tr['notes']} | `{tr['pitchMin']}..{tr['pitchMax']}` | "
            f"M{tr['firstBar']:03d}–M{tr['lastBar']:03d} |"
        )
    lines.append("")

    lines.append("## 3. 段落結構與重複偵測（Step 4）")
    lines.append("> 註：標籤（Verse / Pre-Chorus / Chorus / Bridge）係根據重複度、能量與人聲覆蓋率自動推測，請試聽後微調；`VoiceCov` 偏低代表 MuScriptor 可能漏抓輕聲主唱。")
    lines.append("")
    lines.append("| 段落 | 重複群組 | 小節 | 時間 | 能量 | 鼓點/小節 | 人聲覆蓋 | 和弦進行（每小節） |")
    lines.append("| --- | :---: | --- | --- | ---: | ---: | ---: | --- |")
    for s in data["sections"]:
        ch_str = " ".join(c if c else "–" for c in s["chords"])
        lines.append(
            f"| **{s['name']}** | `{s['group']}` (×{s['repeatCount']}) | "
            f"M{s['startBar']:03d}–M{s['endBar']:03d} | "
            f"{s['startTime']}–{s['endTime']} | "
            f"{s['avgEnergy']:.1f} | {s['avgDrums']:.1f} | {int(s['avgVoiceCov']*100)}% | "
            f"`{ch_str}` |"
        )
    lines.append("")

    if data.get("shiftInvariantRepeats"):
        lines.append("## 4. 跨小節位移的長重複段（自動偵測 Phase Shift）")
        lines.append("> 即使歌曲中段因過門／2/4 拍導致小節位置位移（例如 `phaseShift != 0`），以下長段和弦進行仍會被抓出。")
        lines.append("")
        lines.append("| 段落 A | 段落 B | 長度 | 相似度 | 4小節位移 | 和弦進行 |")
        lines.append("| --- | --- | ---: | ---: | :---: | --- |")
        for r in data["shiftInvariantRepeats"]:
            ch_str = " ".join(c if c else "–" for c in r["chords"])
            shift_lbl = f"+{r['phaseShift']} 小節" if r["phaseShift"] else "對齊"
            lines.append(
                f"| M{r['aStartBar']:03d}–M{r['aEndBar']:03d} | "
                f"M{r['bStartBar']:03d}–M{r['bEndBar']:03d} | "
                f"{r['length']} | {int(r['similarity']*100)}% | {shift_lbl} | `{ch_str}` |"
            )
        lines.append("")

    if data["repetitionGroups"]:
        lines.append("## 5. 固定 4 小節群組重複")
        for sig, items in sorted(data["repetitionGroups"].items()):
            desc = " / ".join(f"{it['name']} ({it['bars']}, {it['time']})" for it in items)
            lines.append(f"- **`{sig}`**（共 {len(items)} 次）：{desc}")
        lines.append("")

    lines.append("## 6. 逐小節和弦總表（Bar Map）")
    lines.append("| 小節 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    bars = data["bars"]
    for row_st in range(0, len(bars), 8):
        chunk = bars[row_st:row_st + 8]
        cells = []
        for b in chunk:
            lbl = " / ".join(b["chords"]) if b["chords"] else "–"
            if b["voiceNotes"] > 0:
                lbl += " ♪"
            cells.append(lbl)
        while len(cells) < 8:
            cells.append("")
        lines.append(f"| M{row_st+1:03d}–M{min(row_st+8, len(bars)):03d} | " + " | ".join(cells) + " |")
    lines.append("")
    lines.append("`♪` = 該小節在 MuScriptor `voice` 軌道偵測到人聲音符。")
    lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze MuScriptor MIDI skeleton (key, BPM, chords, repetitions, sections).")
    parser.add_argument("midi", type=Path, help="Input MuScriptor .mid file")
    parser.add_argument("-o", "--output", type=Path, help="Output path prefix (default: output/<midi-stem>)")
    parser.add_argument("--key-fifths", type=int, help="Override key signature fifths (e.g. -1 for F major)")
    parser.add_argument("--key-mode", choices=["major", "minor"], default="major", help="Mode when --key-fifths is set")
    parser.add_argument("--window", type=int, default=4, help="Phrase window size in bars for section clustering (default: 4)")
    parser.add_argument("--min-sim", type=float, default=0.76, help="Minimum similarity to group phrases as repeats (default: 0.76)")
    args = parser.parse_args()

    if not args.midi.exists():
        print(f"Error: file not found: {args.midi}", file=sys.stderr)
        return 1

    mid = mido.MidiFile(str(args.midi))
    tpb = mid.ticks_per_beat
    bpm, ts_num, ts_den = extract_tempo_and_meter(mid)
    beats_per_bar = ts_num if ts_den == 4 else max(1, int(round(ts_num * 4 / ts_den)))
    spb = 60.0 / bpm

    tracks_summary: list[dict] = []
    harm_notes: list[tuple[float, float, int]] = []
    bass_notes: list[tuple[float, float, int]] = []
    voice_notes: list[tuple[float, float, int]] = []
    drum_notes: list[tuple[float, float, int]] = []
    total_beats = 0.0

    for tr in mid.tracks:
        t_name = " ".join(m.name for m in tr if m.type == "track_name").strip()
        notes_b = read_track_notes_beats(tr, tpb)
        if not notes_b:
            continue
        tr_end = max(n[1] for n in notes_b)
        total_beats = max(total_beats, tr_end)
        pitches = [n[2] for n in notes_b]
        tracks_summary.append({
            "name": t_name or "(unnamed)",
            "notes": len(notes_b),
            "pitchMin": min(pitches),
            "pitchMax": max(pitches),
            "firstBar": int(notes_b[0][0] // beats_per_bar) + 1,
            "lastBar": int(max(0.0, tr_end - 0.01) // beats_per_bar) + 1,
        })
        low_name = t_name.lower()
        if "voice" in low_name or "vocal" in low_name:
            voice_notes.extend(notes_b)
        elif "drum" in low_name or "perc" in low_name:
            drum_notes.extend(notes_b)
        else:
            harm_notes.extend(notes_b)
            if "bass" in low_name:
                bass_notes.extend(notes_b)

    total_bars = max(1, int(math.ceil(total_beats / beats_per_bar)))

    if args.key_fifths is not None:
        key_fifths, key_mode = int(args.key_fifths), args.key_mode
    else:
        chroma = [0.0] * 12
        for st, en, midi in harm_notes:
            chroma[midi % 12] += max(0.0, en - st)
        key_fifths, key_mode = detect_key_from_chroma(chroma)

    tonic_pc = _FIFTHS_TO_MAJOR_PC.get(key_fifths, 0)
    use_flats = key_fifths < 0
    key_name = f"{pc_name(tonic_pc, use_flats=use_flats)} {key_mode}"

    templates = build_chord_templates(tonic_pc)
    bars = bar_overlap_features(
        total_bars, beats_per_bar, harm_notes, bass_notes, voice_notes, drum_notes, templates, bpm, use_flats
    )
    sections, rep_groups = segment_sections(bars, window=args.window, min_sim=args.min_sim)
    shift_repeats = find_shift_invariant_repeats(bars, min_len=8, min_sim=0.78)

    # Compact beatMap (bar start times in seconds)
    beat_map = [
        {"bar": b["bar"], "startBeat": b["startBeat"], "startSec": b["startSec"]}
        for b in bars
    ]

    data = {
        "sourceMidi": str(args.midi),
        "bpm": bpm,
        "timeSignature": f"{ts_num}/{ts_den}",
        "beatsPerBar": beats_per_bar,
        "key": key_name,
        "keyFifths": key_fifths,
        "keyMode": key_mode,
        "durationSec": round(total_beats * spb, 2),
        "totalBars": total_bars,
        "tracks": tracks_summary,
        "sections": sections,
        "repetitionGroups": rep_groups,
        "shiftInvariantRepeats": shift_repeats,
        "beatMap": beat_map,
        "bars": bars,
    }

    out_prefix = args.output or (get_data_dir(ROOT_DIR) / "output" / args.midi.stem)
    out_prefix.parent.mkdir(parents=True, exist_ok=True)
    json_path = out_prefix.with_suffix(".analysis.json")
    md_path = out_prefix.with_suffix(".analysis.md")

    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown_report(md_path, data)

    print(
        f"DONE | BPM={bpm} | {ts_num}/{ts_den} | Key={key_name} (fifths={key_fifths}) | "
        f"Bars={total_bars} | Sections={len(sections)} | RepeatGroups={len(rep_groups)}"
    )
    print(f"  JSON:     {json_path}")
    print(f"  Markdown: {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
