import unittest

from listening.postprocess import (
    apply_repeat_consensus,
    clean_melody_notes,
    compute_vocal_range,
    diatonic_pitch_classes,
    filter_ghost_notes,
    filter_voice_hallucinations,
    fold_octaves_to_range,
    fuse_notes_with_f0,
    smooth_pitches_viterbi,
)
from listening.transcription import ChordEvent, LyricToken, NoteEvent, align_custom_lyrics
from tools.eval_score import evaluate_bars


class PostprocessTests(unittest.TestCase):
    def test_diatonic_pitch_classes_major_and_minor(self):
        # C major
        self.assertEqual(diatonic_pitch_classes(0, "major"), {0, 2, 4, 5, 7, 9, 11})
        # A minor (natural minor relative to C major)
        self.assertEqual(diatonic_pitch_classes(0, "minor"), {9, 11, 0, 2, 4, 5, 7})
        # F major (fifths=-1)
        self.assertEqual(diatonic_pitch_classes(-1, "major"), {5, 7, 9, 10, 0, 2, 4})

    def test_filter_ghost_notes_merges_and_absorbs_vibrato(self):
        notes = [
            NoteEvent(start=0.0, end=0.5, midi=60, lyric="我"),
            # Tiny 50ms vibrato glitch up 1 semitone sandwiched between identical C4
            NoteEvent(start=0.52, end=0.57, midi=61),
            NoteEvent(start=0.59, end=1.1, midi=60),
            # Isolated ghost blip (40ms)
            NoteEvent(start=1.5, end=1.54, midi=48),
            # Legitimate note
            NoteEvent(start=2.0, end=2.6, midi=64),
        ]
        out = filter_ghost_notes(notes, min_dur=0.08, merge_gap=0.08, absorb_vibrato_dur=0.09)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0].midi, 60)
        self.assertAlmostEqual(out[0].end, 1.1)
        self.assertEqual(out[0].lyric, "我")
        self.assertEqual(out[1].midi, 64)

    def test_fold_octaves_to_range(self):
        # Song clearly sits around C4-G4 (60-67), with one octave-down hallucination (48)
        notes = [
            NoteEvent(start=0.0, end=0.5, midi=60),
            NoteEvent(start=0.5, end=1.0, midi=62),
            NoteEvent(start=1.0, end=1.5, midi=64),
            NoteEvent(start=1.5, end=2.0, midi=65),
            NoteEvent(start=2.0, end=2.5, midi=67),
            NoteEvent(start=2.5, end=3.0, midi=64),
            NoteEvent(start=3.0, end=3.5, midi=48),  # octave drop glitch
            NoteEvent(start=3.5, end=4.0, midi=62),
        ]
        lo, hi = compute_vocal_range(notes, margin=4)
        self.assertLessEqual(lo, 60)
        self.assertGreaterEqual(hi, 67)
        folded = fold_octaves_to_range(notes, low_midi=lo, high_midi=hi)
        self.assertEqual(folded[6].midi, 60)

    def test_viterbi_fixes_short_out_of_key_and_octave_jump(self):
        notes = [
            NoteEvent(start=0.0, end=0.5, midi=60),
            NoteEvent(start=0.5, end=1.0, midi=64),
            NoteEvent(start=1.0, end=1.5, midi=55),  # down an octave from G4 (67)
            NoteEvent(start=1.5, end=2.0, midi=64),
        ]
        chords = [ChordEvent(start=0.0, end=2.0, root_pc=0, quality="major")]
        out = smooth_pitches_viterbi(notes, key_fifths=0, key_mode="major", chords=chords)
        self.assertEqual(out[2].midi, 67)

    def test_fuse_notes_with_f0_median(self):
        notes = [
            NoteEvent(start=0.0, end=0.5, midi=52),  # wrong octave
            NoteEvent(start=0.5, end=1.0, midi=67),  # correct
        ]
        f0_times = [0.05, 0.15, 0.25, 0.35, 0.55, 0.65, 0.75]
        f0_midis = [64.1, 63.9, 64.0, 64.2, 67.0, 67.1, 66.9]
        f0_conf = [0.9, 0.9, 0.9, 0.9, 0.9, 0.9, 0.9]
        fused, changed = fuse_notes_with_f0(notes, f0_times, f0_midis, f0_conf)
        self.assertEqual(changed, 1)
        self.assertEqual([n.midi for n in fused], [64, 67])

    def test_repeat_consensus_majority_vote(self):
        notes_by_bar = {
            1: [{"beat": 0.0, "midi": 60}, {"beat": 1.0, "midi": 64}],
            5: [{"beat": 0.0, "midi": 60}, {"beat": 1.0, "midi": 63}],  # noisy third
            9: [{"beat": 0.0, "midi": 60}, {"beat": 1.0, "midi": 64}],
        }
        repeat_map = {5: 1, 9: 1}
        voted, changed = apply_repeat_consensus(notes_by_bar, repeat_map)
        self.assertEqual(changed, 1)
        self.assertEqual(voted[5][1]["midi"], 64)

    def test_align_custom_lyrics_with_whisper_anchors(self):
        notes = [
            NoteEvent(start=0.0, end=0.4, midi=60),  # intro/spurious blip
            NoteEvent(start=1.0, end=1.4, midi=62),
            NoteEvent(start=1.5, end=1.9, midi=64),
            NoteEvent(start=2.0, end=2.4, midi=65),
            NoteEvent(start=2.5, end=2.9, midi=67),
        ]
        whisper = [
            LyricToken(start=1.02, end=1.35, text="我"),
            LyricToken(start=1.52, end=1.88, text="愛"),
            LyricToken(start=2.51, end=2.89, text="你"),
        ]
        align_custom_lyrics(notes, ["我", "愛", "你"], whisper_tokens=whisper)
        self.assertEqual(notes[1].lyric, "我")
        self.assertEqual(notes[2].lyric, "愛")
        self.assertEqual(notes[4].lyric, "你")

    def test_eval_score_metrics(self):
        ref = {1: [{"beat": 0.0, "midi": 60}, {"beat": 1.0, "midi": 64}]}
        pred = {1: [{"beat": 0.0, "midi": 60}, {"beat": 1.0, "midi": 52}]}  # 1 exact, 1 octave error
        m = evaluate_bars(ref, pred)
        self.assertEqual(m["matched"], 2)
        self.assertEqual(m["onsetF1"], 1.0)
        self.assertEqual(m["exactPitchAcc"], 0.5)
        self.assertEqual(m["chromaPitchAcc"], 1.0)
        self.assertEqual(m["octaveErrorRate"], 0.5)

    def test_estimate_and_apply_backing_beat_shift(self):
        from listening.postprocess import apply_backing_beat_shift, estimate_backing_beat_shift

        game = [
            {"midi": 62, "startBeat": 4.0},
            {"midi": 64, "startBeat": 5.0},
            {"midi": 67, "startBeat": 6.0},
            {"midi": 69, "startBeat": 7.5},
        ]
        # Shifted +2.0 beats late (like MuScriptor in singmyheart2)
        voice = [
            {"midi": 62, "startBeat": 6.0, "endBeat": 7.0, "layer": "voice"},
            {"midi": 64, "startBeat": 7.0, "endBeat": 8.0, "layer": "voice"},
            {"midi": 67, "startBeat": 8.0, "endBeat": 9.0, "layer": "voice"},
            {"midi": 69, "startBeat": 9.5, "endBeat": 10.5, "layer": "voice"},
        ]
        shift = estimate_backing_beat_shift(game, voice)
        self.assertEqual(shift, -2.0)
        state = {"notes": [{"midi": 62, "startBeat": 4.0, "endBeat": 5.0, "layer": "game"}, *voice], "chords": [{"startBeat": 6.0, "endBeat": 10.0}]}
        apply_backing_beat_shift(state, shift)
        aligned_voice = [n for n in state["notes"] if n["layer"] == "voice"]
        self.assertEqual([n["startBeat"] for n in aligned_voice], [4.0, 5.0, 6.0, 7.5])
        self.assertEqual(state["chords"][0]["startBeat"], 4.0)
        # Already aligned -> returns 0.0
        self.assertEqual(estimate_backing_beat_shift(game, aligned_voice), 0.0)

    def test_fill_empty_chords_forward_and_backfill(self):
        from listening.postprocess import fill_empty_chords

        chords = [
            {"startBeat": 4.0, "endBeat": 8.0, "rootPc": 5, "quality": "major", "label": "F"},
            {"startBeat": 12.0, "endBeat": 16.0, "rootPc": 7, "quality": "major", "label": "G"},
        ]
        filled, cnt = fill_empty_chords(chords, total_beats=20.0, beats_per_bar=4.0)
        self.assertEqual(cnt, 3)  # bar 1 (backfill F), bar 3 (forward F), bar 5 (forward G)
        self.assertEqual([c["label"] for c in filled], ["F", "F", "F", "G", "G"])
        self.assertEqual([c["startBeat"] for c in filled], [0.0, 4.0, 8.0, 12.0, 16.0])

    def test_pianoroll_refine_state(self):
        try:
            from tools.piano_roll import refine_pianoroll_state
        except ImportError:
            self.skipTest("mido not installed in current python environment")

        state = {
            "bpm": 120.0,
            "keyFifths": 0,
            "keyMode": "major",
            "chords": [{"startBeat": 0.0, "endBeat": 8.0, "rootPc": 0, "quality": "major"}],
            "notes": [
                {"id": 1, "layer": "game", "midi": 60, "startBeat": 0.0, "endBeat": 1.0, "isLead": True, "lyric": "你"},
                {"id": 2, "layer": "game", "midi": 64, "startBeat": 1.0, "endBeat": 2.0, "isLead": True, "lyric": "好"},
                {"id": 3, "layer": "game", "midi": 55, "startBeat": 2.0, "endBeat": 3.0, "isLead": True, "lyric": "嗎"},
                {"id": 4, "layer": "game", "midi": 64, "startBeat": 3.0, "endBeat": 4.0, "isLead": True, "lyric": "呀"},
                {"id": 5, "layer": "game", "midi": 60, "startBeat": 4.0, "endBeat": 4.08, "isLead": True, "lyric": ""},  # ghost
                {"id": 6, "layer": "bass", "midi": 36, "startBeat": 0.0, "endBeat": 4.0, "isLead": False, "lyric": ""},
            ],
        }
        refined, stats = refine_pianoroll_state(state, min_dur=0.08)
        self.assertEqual(stats["layer"], "lead")
        self.assertEqual(stats["before"], 5)
        self.assertEqual(stats["after"], 4)
        self.assertEqual(stats["removed"], 1)
        # Bass layer must stay untouched
        bass_notes = [n for n in refined["notes"] if n["layer"] == "bass"]
        self.assertEqual(len(bass_notes), 1)
        game_midis = [n["midi"] for n in refined["notes"] if n["layer"] == "game"]
        self.assertEqual(game_midis, [60, 64, 67, 64])

    def test_filter_voice_hallucinations_removes_loops_and_stuck_notes(self):
        notes = [
            # Normal phrase with 3 repeated pitches (must be kept)
            {"midi": 60, "startBeat": 0.0, "endBeat": 0.5},
            {"midi": 60, "startBeat": 0.5, "endBeat": 1.0},
            {"midi": 60, "startBeat": 1.0, "endBeat": 1.5},
            {"midi": 64, "startBeat": 1.5, "endBeat": 2.0},
            # Stuck long note (> 6 beats, dropped)
            {"midi": 72, "startBeat": 4.0, "endBeat": 12.0},
            # Bass hallucination (< 48, dropped)
            {"midi": 40, "startBeat": 14.0, "endBeat": 15.0},
        ]
        # Degenerate 10-note monotone repetition loop (dropped)
        for i in range(10):
            notes.append({"midi": 79, "startBeat": 20.0 + i * 0.5, "endBeat": 20.4 + i * 0.5})
        kept, stats = filter_voice_hallucinations(notes)
        self.assertEqual(stats["raw"], 16)
        self.assertEqual(stats["kept"], 4)
        self.assertEqual(stats["droppedBasic"], 2)
        self.assertEqual(stats["droppedLoopNotes"], 10)
        self.assertEqual(len(stats["droppedLoops"]), 1)
        self.assertEqual([n["midi"] for n in kept], [60, 60, 60, 64])


if __name__ == "__main__":
    unittest.main()
