#!/usr/bin/env python3
"""
Evaluate predicted MusicXML melody accuracy against a human-corrected reference MusicXML
(e.g. `output/On-The-Frontline-FINAL.musicxml`).

Metrics:
  - Onset Precision / Recall / F1 (beat-domain tolerance)
  - Exact Pitch Accuracy (on onset-matched notes)
  - Chroma (Octave-Invariant) Pitch Accuracy
  - Octave Error Rate (|pred - ref| == 12)
  - Mean Absolute Pitch Error (semitones)
"""

from __future__ import annotations

import argparse
import xml.etree.ElementTree as ET
from pathlib import Path

STEP_TO_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
PC_NAMES_FLAT = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]


def parse_musicxml_notes(xml_path: Path, start_bar: int = 1) -> dict[int, list[dict]]:
    """Parse MusicXML into {song_bar: [{midi, beat, dur, lyric}]} ignoring tied continuations."""
    tree = ET.parse(xml_path)
    part = tree.getroot().find("part")
    if part is None:
        return {}
    divisions = 1
    by_bar: dict[int, list[dict]] = {}
    for idx, meas in enumerate(part.findall("measure")):
        song_bar = start_bar + idx
        attrs = meas.find("attributes")
        if attrs is not None:
            div_el = attrs.find("divisions")
            if div_el is not None and div_el.text:
                divisions = max(1, int(div_el.text))
        beat = 0.0
        bar_notes: list[dict] = []
        for el in meas:
            if el.tag == "backup":
                beat -= int(el.findtext("duration") or "0") / divisions
                continue
            if el.tag == "forward":
                beat += int(el.findtext("duration") or "0") / divisions
                continue
            if el.tag != "note":
                continue
            dur = int(el.findtext("duration") or "0") / divisions
            is_chord = el.find("chord") is not None
            tie_stop = any(t.get("type") == "stop" for t in el.findall("tie"))
            pel = el.find("pitch")
            if pel is not None and dur > 0 and not tie_stop:
                step = pel.findtext("step") or "C"
                alter = int(round(float(pel.findtext("alter") or "0")))
                octave = int(pel.findtext("octave") or "4")
                midi = (octave + 1) * 12 + STEP_TO_PC.get(step, 0) + alter
                bar_notes.append({
                    "midi": midi,
                    "beat": round(beat, 3),
                    "dur": round(dur, 3),
                    "lyric": (el.findtext("lyric/text") or "").strip(),
                })
            if not is_chord:
                beat += dur
        by_bar[song_bar] = bar_notes
    return by_bar


def evaluate_bars(
    ref_by_bar: dict[int, list[dict]],
    pred_by_bar: dict[int, list[dict]],
    *,
    beat_tol: float = 0.5,
) -> dict:
    """Compare onset-aligned notes across bars shared by both reference and prediction."""
    shared_bars = sorted(set(ref_by_bar.keys()) & set(pred_by_bar.keys()))
    total_ref = 0
    total_pred = 0
    matched = 0
    exact_pitch = 0
    chroma_pitch = 0
    octave_err = 0
    abs_err_sum = 0.0
    per_bar: list[dict] = []

    for bn in shared_bars:
        r_notes = ref_by_bar.get(bn) or []
        p_notes = pred_by_bar.get(bn) or []
        total_ref += len(r_notes)
        total_pred += len(p_notes)

        used_p: set[int] = set()
        b_match = 0
        b_exact = 0
        b_oct = 0

        for rn in r_notes:
            best_j = -1
            best_d = beat_tol + 1e-6
            for j, pn in enumerate(p_notes):
                if j in used_p:
                    continue
                d = abs(pn["beat"] - rn["beat"])
                if d < best_d:
                    best_d = d
                    best_j = j
            if best_j >= 0:
                used_p.add(best_j)
                matched += 1
                b_match += 1
                diff = p_notes[best_j]["midi"] - rn["midi"]
                ad = abs(diff)
                abs_err_sum += ad
                if diff == 0:
                    exact_pitch += 1
                    chroma_pitch += 1
                    b_exact += 1
                elif ad % 12 == 0:
                    chroma_pitch += 1
                    octave_err += 1
                    b_oct += 1

        if r_notes or p_notes:
            err = (len(r_notes) - b_exact) + abs(len(p_notes) - len(r_notes))
            per_bar.append({
                "bar": bn,
                "ref": len(r_notes),
                "pred": len(p_notes),
                "matched": b_match,
                "exact": b_exact,
                "octaveErr": b_oct,
                "errorScore": err,
            })

    precision = matched / total_pred if total_pred else 0.0
    recall = matched / total_ref if total_ref else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0

    return {
        "barsCompared": len(shared_bars),
        "totalRefNotes": total_ref,
        "totalPredNotes": total_pred,
        "matched": matched,
        "onsetPrecision": round(precision, 4),
        "onsetRecall": round(recall, 4),
        "onsetF1": round(f1, 4),
        "exactPitchAcc": round(exact_pitch / matched, 4) if matched else 0.0,
        "chromaPitchAcc": round(chroma_pitch / matched, 4) if matched else 0.0,
        "octaveErrorRate": round(octave_err / matched, 4) if matched else 0.0,
        "meanAbsErrorSemitones": round(abs_err_sum / matched, 3) if matched else 0.0,
        "worstBars": sorted(per_bar, key=lambda x: (-x["errorScore"], x["bar"]))[:12],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate predicted MusicXML vs reference FINAL MusicXML")
    parser.add_argument("ref_xml", type=Path, help="Ground-truth reference .musicxml")
    parser.add_argument("pred_xml", type=Path, help="Predicted .musicxml")
    parser.add_argument("--ref-start-bar", type=int, default=1)
    parser.add_argument("--pred-start-bar", type=int, default=1)
    parser.add_argument("--beat-tol", type=float, default=0.5, help="Onset match tolerance in beats (default 0.5)")
    args = parser.parse_args()

    ref_bars = parse_musicxml_notes(args.ref_xml, start_bar=args.ref_start_bar)
    pred_bars = parse_musicxml_notes(args.pred_xml, start_bar=args.pred_start_bar)
    m = evaluate_bars(ref_bars, pred_bars, beat_tol=args.beat_tol)

    print(f"Compared {m['barsCompared']} bars (ref={m['totalRefNotes']} notes, pred={m['totalPredNotes']} notes, matched={m['matched']})")
    print(f"  Onset P / R / F1:   {m['onsetPrecision']*100:.1f}% / {m['onsetRecall']*100:.1f}% / {m['onsetF1']*100:.1f}%")
    print(f"  Exact Pitch Acc:    {m['exactPitchAcc']*100:.1f}%")
    print(f"  Chroma Pitch Acc:   {m['chromaPitchAcc']*100:.1f}% (octave-invariant)")
    print(f"  Octave Error Rate:  {m['octaveErrorRate']*100:.1f}%")
    print(f"  Mean Abs Pitch Err: {m['meanAbsErrorSemitones']:.2f} semitones")
    if m["worstBars"]:
        print("\nTop bars to improve:")
        for b in m["worstBars"][:8]:
            print(
                f"  M{b['bar']:03d}: ref={b['ref']:2d} pred={b['pred']:2d} "
                f"match={b['matched']:2d} exact={b['exact']:2d} octErr={b['octaveErr']:2d}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
