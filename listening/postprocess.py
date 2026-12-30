"""Pure-Python melody post-processing, music-theory smoothing, and multi-source fusion."""

from __future__ import annotations

import math
from collections import Counter
from typing import Iterable

from .transcription import ChordEvent, NoteEvent

FIFTHS_TO_MAJOR_PC: dict[int, int] = {
    0: 0, 1: 7, 2: 2, 3: 9, 4: 4, 5: 11, 6: 6,
    -1: 5, -2: 10, -3: 3, -4: 8, -5: 1, -6: 6,
}
MAJOR_SCALE_INTERVALS = {0, 2, 4, 5, 7, 9, 11}
MINOR_SCALE_INTERVALS = {0, 2, 3, 5, 7, 8, 10}


def diatonic_pitch_classes(key_fifths: int, key_mode: str = "major") -> set[int]:
    """Return the 7 pitch classes belonging to the given key signature."""
    rel_major_pc = FIFTHS_TO_MAJOR_PC.get(int(key_fifths), 0)
    if key_mode.lower() == "minor":
        tonic = (rel_major_pc + 9) % 12
        return {(tonic + iv) % 12 for iv in MINOR_SCALE_INTERVALS}
    return {(rel_major_pc + iv) % 12 for iv in MAJOR_SCALE_INTERVALS}


def chord_pitch_classes(chord: ChordEvent) -> set[int]:
    """Return chord tone pitch classes for a ChordEvent."""
    q = (chord.quality or "major").lower()
    if q == "minor":
        ivs = (0, 3, 7)
    elif q == "dominant":
        ivs = (0, 4, 7, 10)
    elif q == "minor-seventh":
        ivs = (0, 3, 7, 10)
    elif q == "major-seventh":
        ivs = (0, 4, 7, 11)
    elif q == "diminished":
        ivs = (0, 3, 6)
    elif q == "augmented":
        ivs = (0, 4, 8)
    else:
        ivs = (0, 4, 7)
    return {(chord.root_pc + iv) % 12 for iv in ivs}


def _active_chord_pcs(t: float, chords: list[ChordEvent] | None) -> set[int]:
    if not chords:
        return set()
    for ch in chords:
        if ch.start <= t < ch.end:
            return chord_pitch_classes(ch)
    return set()


def _copy_note(n: NoteEvent) -> NoteEvent:
    return NoteEvent(start=n.start, end=n.end, midi=n.midi, lyric=n.lyric)


def filter_ghost_notes(
    notes: list[NoteEvent],
    *,
    min_dur: float = 0.08,
    merge_gap: float = 0.08,
    absorb_vibrato_dur: float = 0.09,
    absorb_vibrato_semitones: int = 2,
) -> list[NoteEvent]:
    """Clean raw note detections by merging tiny gaps, dropping noise blips, and absorbing vibrato glitches."""
    if not notes:
        return []

    ordered = sorted((_copy_note(n) for n in notes if n.end > n.start), key=lambda x: x.start)
    if not ordered:
        return []

    # 1. Merge tiny gaps between identical-pitch notes
    merged: list[NoteEvent] = [ordered[0]]
    for n in ordered[1:]:
        prev = merged[-1]
        if n.midi == prev.midi and (n.start - prev.end) <= merge_gap:
            prev.end = max(prev.end, n.end)
            if not prev.lyric and n.lyric:
                prev.lyric = n.lyric
        else:
            merged.append(n)

    # 2. Absorb very short ±1..2 semitone passing/vibrato blips between identical/adjacent longer notes
    if absorb_vibrato_dur > 0 and len(merged) >= 3:
        out: list[NoteEvent] = [merged[0]]
        i = 1
        while i < len(merged) - 1:
            prev = out[-1]
            cur = merged[i]
            nxt = merged[i + 1]
            cur_dur = cur.end - cur.start
            gap_l = cur.start - prev.end
            gap_r = nxt.start - cur.end
            if (
                cur_dur <= absorb_vibrato_dur
                and gap_l <= merge_gap
                and gap_r <= merge_gap
                and prev.midi == nxt.midi
                and 0 < abs(cur.midi - prev.midi) <= absorb_vibrato_semitones
                and (prev.end - prev.start) >= min_dur
                and (nxt.end - nxt.start) >= min_dur
            ):
                # Merge prev + cur + nxt into one sustained note
                prev.end = max(prev.end, nxt.end)
                if not prev.lyric and cur.lyric:
                    prev.lyric = cur.lyric
                i += 2
                continue
            out.append(cur)
            i += 1
        if i < len(merged):
            out.append(merged[i])
        merged = out

    # 3. Drop remaining sub-threshold ghost blips
    return [n for n in merged if (n.end - n.start) >= min_dur]


def compute_vocal_range(
    notes: list[NoteEvent],
    *,
    low_pct: float = 0.18,
    high_pct: float = 0.82,
    margin: int = 4,
    fallback: tuple[int, int] = (48, 79),
) -> tuple[int, int]:
    """Estimate duration-weighted vocal range (low_midi, high_midi) resilient to octave glitches."""
    if not notes:
        return fallback
    weighted: list[tuple[int, float]] = sorted((n.midi, max(0.01, n.end - n.start)) for n in notes)
    total_w = sum(w for _, w in weighted)
    if total_w <= 0:
        return fallback

    def _pct_midi(p: float) -> int:
        target = total_w * p
        acc = 0.0
        for m, w in weighted:
            acc += w
            if acc >= target:
                return m
        return weighted[-1][0]

    lo = _pct_midi(low_pct) - margin
    hi = _pct_midi(high_pct) + margin
    if hi - lo < 12:
        center = (lo + hi) // 2
        lo, hi = center - 7, center + 7
    return max(36, lo), min(96, hi)


def fold_octaves_to_range(
    notes: list[NoteEvent],
    *,
    low_midi: int | None = None,
    high_midi: int | None = None,
    margin: int = 4,
) -> list[NoteEvent]:
    """Fold isolated ±12 semitone octave errors into the song's vocal range."""
    if not notes:
        return []
    lo, hi = (
        (low_midi, high_midi)
        if (low_midi is not None and high_midi is not None)
        else compute_vocal_range(notes, margin=margin)
    )
    out: list[NoteEvent] = []
    for n in notes:
        m = n.midi
        while m < lo and (m + 12) <= hi + 3:
            m += 12
        while m > hi and (m - 12) >= lo - 3:
            m -= 12
        out.append(NoteEvent(start=n.start, end=n.end, midi=m, lyric=n.lyric))
    return out


def smooth_pitches_viterbi(
    notes: list[NoteEvent],
    *,
    key_fifths: int = 0,
    key_mode: str = "major",
    chords: list[ChordEvent] | None = None,
    range_bounds: tuple[int, int] | None = None,
    octave_fold_cost: float = 0.6,
    out_of_key_cost: float = 1.1,
    out_of_chord_cost: float = 0.35,
    snap_semitone_cost: float = 1.35,
) -> list[NoteEvent]:
    """Lightweight Viterbi refinement over octave folds & short out-of-key glitches."""
    if not notes:
        return []

    diatonic = diatonic_pitch_classes(key_fifths, key_mode)
    lo, hi = range_bounds if range_bounds is not None else compute_vocal_range(notes, margin=4)

    def _candidates(n: NoteEvent) -> list[tuple[int, float]]:
        dur = max(0.01, n.end - n.start)
        ch_pcs = _active_chord_pcs((n.start + n.end) * 0.5, chords)
        raw: list[tuple[int, float]] = [(n.midi, 0.0)]
        # Octave fold candidates
        for shift in (-12, 12):
            cm = n.midi + shift
            if 36 <= cm <= 96:
                raw.append((cm, octave_fold_cost))
        # Allow ±1 semitone diatonic snap only for short/out-of-key notes
        if (n.midi % 12) not in diatonic and dur <= 0.35:
            for shift in (-1, 1):
                cm = n.midi + shift
                if (cm % 12) in diatonic:
                    raw.append((cm, snap_semitone_cost))

        # Deduplicate keeping lowest base cost
        best_cost: dict[int, float] = {}
        for cm, base_c in raw:
            penalty = base_c
            if cm < lo or cm > hi:
                penalty += 2.2 + 0.15 * min(abs(cm - lo), abs(cm - hi))
            if (cm % 12) not in diatonic:
                # Penalize short out-of-key notes harder than long intentional blue notes
                penalty += out_of_key_cost * (1.2 if dur < 0.25 else 0.7)
            if ch_pcs and (cm % 12) not in ch_pcs:
                penalty += out_of_chord_cost
            if cm not in best_cost or penalty < best_cost[cm]:
                best_cost[cm] = penalty
        return sorted(best_cost.items(), key=lambda x: x[0])

    def _transition_cost(prev_m: int, cur_m: int) -> float:
        d = abs(cur_m - prev_m)
        if d <= 2:
            return 0.0
        if d <= 5:
            return 0.15 * (d - 2)
        if d <= 7:
            return 0.45 + 0.25 * (d - 5)
        if d <= 12:
            return 1.2 + 0.45 * (d - 7)
        return 4.0 + 0.3 * (d - 12)

    all_cands = [_candidates(n) for n in notes]
    dp: list[list[float]] = []
    back: list[list[int]] = []

    dp.append([c for _, c in all_cands[0]])
    back.append([-1] * len(all_cands[0]))

    for i in range(1, len(notes)):
        prev_c = all_cands[i - 1]
        cur_c = all_cands[i]
        cur_dp: list[float] = []
        cur_bk: list[int] = []
        # Reset transition cost across long rests (> 1.0s)
        gap = notes[i].start - notes[i - 1].end
        t_weight = 0.25 if gap > 1.0 else 1.0
        for cm, emit_cost in cur_c:
            best_val = math.inf
            best_j = 0
            for j, (pm, _) in enumerate(prev_c):
                val = dp[i - 1][j] + t_weight * _transition_cost(pm, cm) + emit_cost
                if val < best_val:
                    best_val = val
                    best_j = j
            cur_dp.append(best_val)
            cur_bk.append(best_j)
        dp.append(cur_dp)
        back.append(cur_bk)

    # Backtrack
    chosen = [0] * len(notes)
    last_dp = dp[-1]
    chosen[-1] = min(range(len(last_dp)), key=lambda j: last_dp[j])
    for i in range(len(notes) - 2, -1, -1):
        chosen[i] = back[i + 1][chosen[i + 1]]

    return [
        NoteEvent(start=n.start, end=n.end, midi=all_cands[i][chosen[i]][0], lyric=n.lyric)
        for i, n in enumerate(notes)
    ]


def fuse_notes_with_f0(
    notes: list[NoteEvent],
    f0_times: Iterable[float],
    f0_midis: Iterable[float | None],
    f0_conf: Iterable[float] | None = None,
    *,
    min_conf: float = 0.45,
    min_voiced_frames: int = 2,
    max_override_diff: int = 14,
) -> tuple[list[NoteEvent], int]:
    """Verify/override note pitches using an independent F0 contour's per-note median pitch.

    Returns (updated_notes, num_changed).
    """
    times_list = list(f0_times)
    midis_list = list(f0_midis)
    conf_list = list(f0_conf) if f0_conf is not None else [1.0] * len(times_list)

    if not notes or not times_list:
        return [_copy_note(n) for n in notes], 0

    out: list[NoteEvent] = []
    changed = 0
    idx = 0
    n_f = len(times_list)

    for note in notes:
        while idx < n_f and times_list[idx] < note.start:
            idx += 1
        j = idx
        vals: list[float] = []
        while j < n_f and times_list[j] <= note.end:
            m = midis_list[j]
            c = conf_list[j] if j < len(conf_list) else 1.0
            if m is not None and math.isfinite(m) and c >= min_conf:
                vals.append(float(m))
            j += 1

        new_midi = note.midi
        if len(vals) >= min_voiced_frames:
            vals.sort()
            med = vals[len(vals) // 2]
            cand = int(round(med))
            if abs(cand - note.midi) <= max_override_diff and cand != note.midi:
                new_midi = cand
                changed += 1
        out.append(NoteEvent(start=note.start, end=note.end, midi=new_midi, lyric=note.lyric))

    return out, changed


def apply_repeat_consensus(
    notes_by_bar: dict[int, list[dict]],
    repeat_map: dict[int, int],
    *,
    beat_tol: float = 0.35,
    min_votes: int = 2,
) -> tuple[dict[int, list[dict]], int]:
    """Use repeated-bar mappings ({dst_bar: src_bar}) to vote out single-pass pitch errors.

    Each note dict must contain ``midi`` (int) and ``beat`` (float, offset within bar).
    Returns (updated_notes_by_bar, num_pitches_changed).
    """
    if not notes_by_bar or not repeat_map:
        return {k: [dict(n) for n in v] for k, v in notes_by_bar.items()}, 0

    # Resolve chains dst -> root source bar
    def _root(b: int) -> int:
        seen: set[int] = set()
        cur = b
        while cur in repeat_map and cur not in seen:
            seen.add(cur)
            cur = repeat_map[cur]
        return cur

    groups: dict[int, list[int]] = {}
    for bn in set(notes_by_bar.keys()) | set(repeat_map.keys()) | set(repeat_map.values()):
        r = _root(bn)
        groups.setdefault(r, []).append(bn)

    result: dict[int, list[dict]] = {k: [dict(n) for n in v] for k, v in notes_by_bar.items()}
    changed = 0

    for root_bar, members in groups.items():
        members = sorted(set(members))
        if len(members) < 2:
            continue
        # Only use members that actually have notes
        active_members = [b for b in members if result.get(b)]
        if len(active_members) < 2:
            continue

        # Build aligned pitch votes anchored on the member with median note count
        active_members_by_cnt = sorted(active_members, key=lambda b: len(result[b]))
        anchor_bar = active_members_by_cnt[len(active_members_by_cnt) // 2]

        for anchor_note in result[anchor_bar]:
            ab = float(anchor_note["beat"])
            matched_refs: list[dict] = []
            votes: list[int] = []
            for mb in active_members:
                best_n = None
                best_d = beat_tol
                for cand in result[mb]:
                    d = abs(float(cand["beat"]) - ab)
                    if d <= best_d:
                        best_d = d
                        best_n = cand
                if best_n is not None:
                    matched_refs.append(best_n)
                    votes.append(int(best_n["midi"]))

            if len(votes) < min_votes:
                continue
            counts = Counter(votes)
            top_midi, top_cnt = counts.most_common(1)[0]
            # Only enforce consensus when a strict majority agrees
            if top_cnt * 2 > len(votes) and top_cnt >= min_votes:
                for ref in matched_refs:
                    if int(ref["midi"]) != top_midi:
                        ref["midi"] = top_midi
                        changed += 1

    return result, changed


def estimate_audio_beat_shift(
    wav_path: str | "Path",
    notes: list[dict],
    bpm: float,
    *,
    max_shift_beats: float = 8.0,
    step_beats: float = 0.25,
    frame_sec: float = 0.02,
    max_duration_sec: float = 90.0,
) -> float:
    """Estimate beat shift to align `notes` (MuScriptor MIDI) directly to a WAV audio's onset envelope.

    Pure Python (stdlib `wave`/`array`), no GAME or external ML model required.
    """
    import array
    import wave
    from pathlib import Path

    p = Path(wav_path)
    if not p.exists() or len(notes) < 8 or bpm <= 0:
        return 0.0

    with wave.open(str(p), "rb") as wf:
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        n_frames = wf.getnframes()
        if sw != 2 or sr <= 0 or n_frames <= 0:
            return 0.0
        read_frames = min(n_frames, int(max_duration_sec * sr))
        raw = wf.readframes(read_frames)

    samples = array.array("h")
    samples.frombytes(raw)
    hop = max(1, int(round(sr * frame_sec)))
    # Downmix stride (fast mono RMS envelope)
    step_s = max(1, ch * 4)
    n_env = read_frames // hop
    if n_env < 20:
        return 0.0

    rms: list[float] = []
    for i in range(n_env):
        s0 = i * hop * ch
        s1 = min(len(samples), (i + 1) * hop * ch)
        sub = samples[s0:s1:step_s]
        if not sub:
            rms.append(0.0)
            continue
        rms.append(math.sqrt(sum(v * v for v in sub) / len(sub)))

    # Positive energy flux (onset strength)
    flux: list[float] = [0.0]
    for i in range(1, len(rms)):
        d = rms[i] - rms[i - 1]
        flux.append(d if d > 0.0 else 0.0)

    spb = 60.0 / bpm
    max_beat = (len(flux) * frame_sec) / spb
    # Collect note onset beats within analyzed audio window (prefer bass/voice/other)
    onsets = sorted({
        round(float(n["startBeat"]) / step_beats) * step_beats
        for n in notes
        if 0.0 <= float(n["startBeat"]) <= max_beat + max_shift_beats
    })
    if len(onsets) < 8:
        return 0.0

    def _score(shift: float) -> float:
        total = 0.0
        for b in onsets:
            t = (b + shift) * spb
            idx = int(round(t / frame_sec))
            if 0 <= idx < len(flux):
                # Local 3-frame max for robustness to small timing jitter
                lo = max(0, idx - 1)
                hi = min(len(flux), idx + 2)
                total += max(flux[lo:hi])
        frac = abs(shift) % 0.5
        grid_bonus = 1.0 + (0.015 if frac < 1e-6 else 0.0)
        return total * grid_bonus

    n_steps = int(round(max_shift_beats / step_beats))
    base_sc = _score(0.0)
    best_shift = 0.0
    best_sc = base_sc
    for k in range(-n_steps, n_steps + 1):
        sh = round(k * step_beats, 3)
        sc = _score(sh)
        if sc > best_sc:
            best_sc = sc
            best_shift = sh

    # Only apply shift when clearly stronger than unshifted baseline
    if base_sc > 0 and best_sc < base_sc * 1.08:
        return 0.0
    return best_shift


def estimate_backing_beat_shift(
    game_notes: list[dict],
    voice_notes: list[dict],
    *,
    max_shift_beats: float = 8.0,
    step_beats: float = 0.25,
    tol_beats: float = 0.25,
) -> float:
    """Estimate beat shift to align MuScriptor layers (`voice_notes`) onto `game_notes` (audio timeline).

    Uses pitch-and-onset cross-correlation with a tiny tie-breaker preferring smaller
    shifts and cleaner grid multiples (whole/half beats). Returns 0.0 if insufficient overlap.
    """
    if len(game_notes) < 3 or len(voice_notes) < 3:
        return 0.0

    # Pre-sort game note start beats by MIDI pitch for fast lookup
    g_by_midi: dict[int, list[float]] = {}
    for gn in game_notes:
        g_by_midi.setdefault(int(gn["midi"]), []).append(float(gn["startBeat"]))
    for pts in g_by_midi.values():
        pts.sort()

    def _score(shift: float) -> float:
        hits = 0
        for vn in voice_notes:
            m = int(vn["midi"])
            pts = g_by_midi.get(m)
            if not pts:
                continue
            tb = float(vn["startBeat"]) + shift
            for gp in pts:
                if abs(gp - tb) <= tol_beats:
                    hits += 1
                    break
        # Tiny preference for half/whole beat shifts and smaller shift magnitudes
        frac = abs(shift) % 0.5
        grid_bonus = 0.15 if frac < 1e-6 else 0.0
        return hits + grid_bonus - 0.01 * abs(shift)

    n_steps = int(round(max_shift_beats / step_beats))
    base_score = _score(0.0)
    best_shift = 0.0
    best_score = base_score
    for k in range(-n_steps, n_steps + 1):
        sh = round(k * step_beats, 3)
        sc = _score(sh)
        if sc > best_score:
            best_score = sc
            best_shift = sh

    # Only shift when it meaningfully improves exact-pitch + onset matches
    if best_score < base_score + 2.0:
        return 0.0
    return best_shift


def apply_backing_beat_shift(data: dict, shift_beats: float) -> int:
    """Shift all non-`game` notes and chords in a Piano Roll state dict by `shift_beats`."""
    if abs(shift_beats) < 1e-6:
        return 0
    new_notes: list[dict] = []
    shifted = 0
    for n in data.get("notes", []):
        if n.get("layer") == "game":
            new_notes.append(n)
            continue
        st = round(float(n["startBeat"]) + shift_beats, 3)
        en = round(float(n["endBeat"]) + shift_beats, 3)
        if en > 0.0:
            n["startBeat"] = max(0.0, st)
            n["endBeat"] = max(n["startBeat"] + 0.05, en)
            new_notes.append(n)
            shifted += 1
    new_notes.sort(key=lambda x: (float(x["startBeat"]), -int(x["midi"])))
    data["notes"] = new_notes

    new_chords: list[dict] = []
    for c in data.get("chords", []):
        st = round(float(c["startBeat"]) + shift_beats, 3)
        en = round(float(c["endBeat"]) + shift_beats, 3)
        if en > 0.0:
            c["startBeat"] = max(0.0, st)
            c["endBeat"] = max(c["startBeat"] + 0.25, en)
            new_chords.append(c)
    data["chords"] = new_chords
    return shifted


def fill_empty_chords(
    chords: list[dict],
    total_beats: float,
    *,
    beats_per_bar: float = 4.0,
) -> tuple[list[dict], int]:
    """Ensure every bar in [0, total_beats) has a chord by filling gaps (carry-forward, then backfill).

    Returns (filled_chords, num_bars_filled).
    """
    n_bars = max(1, int(math.ceil(max(beats_per_bar, total_beats) / beats_per_bar)))
    valid = [dict(c) for c in (chords or []) if c.get("label") or c.get("rootPc") is not None]
    if not valid:
        return [], 0

    valid.sort(key=lambda c: float(c.get("startBeat", 0.0)))
    # Build per-bar coverage map
    bar_chord: list[dict | None] = [None] * n_bars
    for bi in range(n_bars):
        b0 = bi * beats_per_bar
        b1 = b0 + beats_per_bar
        for c in valid:
            if float(c.get("startBeat", 0.0)) < b1 - 0.05 and float(c.get("endBeat", b1)) > b0 + 0.05:
                bar_chord[bi] = c
                break

    # Forward fill (carry previous chord into empty bars)
    filled_cnt = 0
    last: dict | None = None
    out = list(valid)
    for bi in range(n_bars):
        if bar_chord[bi] is not None:
            last = bar_chord[bi]
        elif last is not None:
            b0 = bi * beats_per_bar
            new_c = dict(last)
            new_c["startBeat"] = round(b0, 3)
            new_c["endBeat"] = round(b0 + beats_per_bar, 3)
            bar_chord[bi] = new_c
            out.append(new_c)
            filled_cnt += 1

    # Backfill leading empty bars using the first known chord
    first = next((c for c in bar_chord if c is not None), None)
    if first is not None:
        for bi in range(n_bars):
            if bar_chord[bi] is not None:
                break
            b0 = bi * beats_per_bar
            new_c = dict(first)
            new_c["startBeat"] = round(b0, 3)
            new_c["endBeat"] = round(b0 + beats_per_bar, 3)
            bar_chord[bi] = new_c
            out.append(new_c)
            filled_cnt += 1

    out.sort(key=lambda c: float(c.get("startBeat", 0.0)))
    return out, filled_cnt


def clean_melody_notes(
    notes: list[NoteEvent],
    *,
    key_fifths: int = 0,
    key_mode: str = "major",
    chords: list[ChordEvent] | None = None,
    min_dur: float = 0.08,
    merge_gap: float = 0.08,
    fold_octaves: bool = True,
    viterbi: bool = True,
) -> list[NoteEvent]:
    """Run full pure-Python post-processing pipeline on detected monophonic melody notes."""
    cleaned = filter_ghost_notes(notes, min_dur=min_dur, merge_gap=merge_gap)
    if not cleaned:
        return []
    bounds = compute_vocal_range(cleaned, margin=4)
    if fold_octaves:
        cleaned = fold_octaves_to_range(cleaned, low_midi=bounds[0], high_midi=bounds[1])
    if viterbi:
        cleaned = smooth_pitches_viterbi(
            cleaned,
            key_fifths=key_fifths,
            key_mode=key_mode,
            chords=chords,
            range_bounds=bounds,
        )
    return cleaned


def filter_voice_hallucinations(
    notes: list[dict],
    *,
    max_same_pitch_run: int = 8,
    max_note_beats: float = 6.0,
    gap_reset_beats: float = 2.0,
    min_pitch: int = 48,
    max_pitch: int = 88,
) -> tuple[list[dict], dict]:
    """Drop degenerate vocal transcription artifacts (out-of-range, stuck notes, repetition loops).

    Transformer decoders like MuScriptor `--instruments voice` can enter monotone repetition loops
    on long tracks or quiet/instrumental passages. This filter removes:
      1. Notes outside [min_pitch, max_pitch] (e.g. bass hallucinations)
      2. Single notes held longer than `max_note_beats`
      3. Contiguous runs of >= `max_same_pitch_run` identical pitches (separated by <= `gap_reset_beats`)
    """
    ordered = sorted(notes, key=lambda n: (float(n["startBeat"]), -int(n["midi"])))
    basic = [
        n
        for n in ordered
        if min_pitch <= int(n["midi"]) <= max_pitch
        and (float(n["endBeat"]) - float(n["startBeat"])) <= max_note_beats
    ]
    dropped_basic = len(ordered) - len(basic)

    runs: list[list[dict]] = []
    cur: list[dict] = []
    for n in basic:
        if (
            cur
            and int(n["midi"]) == int(cur[-1]["midi"])
            and (float(n["startBeat"]) - float(cur[-1]["endBeat"])) <= gap_reset_beats
        ):
            cur.append(n)
        else:
            if cur:
                runs.append(cur)
            cur = [n]
    if cur:
        runs.append(cur)

    kept: list[dict] = []
    dropped_loops: list[dict] = []
    dropped_loop_notes = 0
    for r in runs:
        if len(r) >= max_same_pitch_run:
            dropped_loop_notes += len(r)
            dropped_loops.append({
                "startBeat": round(float(r[0]["startBeat"]), 2),
                "endBeat": round(float(r[-1]["endBeat"]), 2),
                "midi": int(r[0]["midi"]),
                "count": len(r),
            })
        else:
            kept.extend(r)

    stats = {
        "raw": len(ordered),
        "kept": len(kept),
        "droppedBasic": dropped_basic,
        "droppedLoopNotes": dropped_loop_notes,
        "droppedLoops": dropped_loops,
    }
    return kept, stats
