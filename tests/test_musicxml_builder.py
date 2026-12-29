import unittest
import xml.etree.ElementTree as ET

from listening.musicxml_builder import build_musicxml, decompose_duration, midi_to_pitch
from listening.transcription import (
    ChordEvent,
    LyricToken,
    NoteEvent,
    TranscriptionResult,
    align_custom_lyrics,
    align_lyrics_to_notes,
    detect_key_from_chroma,
    load_lyrics_units,
    split_word_to_syllables,
)


class MusicXMLBuilderTests(unittest.TestCase):
    def test_midi_to_pitch_sharp_and_flat(self):
        self.assertEqual(midi_to_pitch(60, use_flats=False), ("C", 0, 4))
        self.assertEqual(midi_to_pitch(61, use_flats=False), ("C", 1, 4))
        self.assertEqual(midi_to_pitch(61, use_flats=True), ("D", -1, 4))
        self.assertEqual(midi_to_pitch(69, use_flats=False), ("A", 0, 4))

    def test_decompose_duration_sums_correctly(self):
        for ticks in (1, 2, 3, 4, 5, 7, 10, 15, 16):
            chunks = decompose_duration(ticks)
            self.assertEqual(sum(c[0] for c in chunks), ticks)

    def test_detect_key_c_major(self):
        # Emphasize C major triad (C, E, G)
        chroma = [1.0, 0.0, 0.2, 0.0, 0.8, 0.3, 0.0, 0.9, 0.0, 0.2, 0.0, 0.2]
        fifths, mode = detect_key_from_chroma(chroma)
        self.assertEqual(fifths, 0)
        self.assertEqual(mode, "major")

    def test_split_cantonese_word_and_align(self):
        tokens = split_word_to_syllables("喜歡你", 1.0, 2.5)
        self.assertEqual([t.text for t in tokens], ["喜", "歡", "你"])
        notes = [
            NoteEvent(start=1.02, end=1.45, midi=64),
            NoteEvent(start=1.52, end=1.95, midi=67),
            NoteEvent(start=2.01, end=2.50, midi=69),
        ]
        align_lyrics_to_notes(notes, tokens)
        self.assertEqual([n.lyric for n in notes], ["喜", "歡", "你"])

    def test_custom_lyrics_alignment(self):
        import tempfile
        from pathlib import Path

        with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8", delete=False) as f:
            f.write("---\ntitle: demo\n---\n# Verse 1\n我在前線\n**Fight** on!\n")
            tmp_path = Path(f.name)
        try:
            units = load_lyrics_units(tmp_path)
            self.assertEqual(units, ["我", "在", "前", "線", "Fight", "on"])
            notes = [
                NoteEvent(start=0.0, end=0.5, midi=60),
                NoteEvent(start=1.0, end=1.4, midi=62),
                NoteEvent(start=1.5, end=1.9, midi=64),
                NoteEvent(start=2.0, end=2.4, midi=65),
            ]
            whisper = [LyricToken(start=1.05, end=1.35, text="我")]
            align_custom_lyrics(notes, units, whisper_tokens=whisper)
            self.assertEqual([n.lyric for n in notes], [None, "我", "在", "前"])
        finally:
            tmp_path.unlink(missing_ok=True)

    def test_build_musicxml_valid_and_complete(self):
        result = TranscriptionResult(
            bpm=120.0,
            key_fifths=0,
            key_mode="major",
            duration=4.0,
            notes=[
                NoteEvent(start=0.0, end=0.5, midi=60, lyric="你"),
                NoteEvent(start=0.5, end=1.0, midi=64, lyric="好"),
                NoteEvent(start=1.0, end=2.0, midi=67, lyric="嗎"),
            ],
            chords=[
                ChordEvent(start=0.0, end=2.0, root_pc=0, quality="major"),
                ChordEvent(start=2.0, end=4.0, root_pc=7, quality="major"),
            ],
            lyrics=[
                LyricToken(start=0.0, end=0.5, text="你"),
                LyricToken(start=0.5, end=1.0, text="好"),
                LyricToken(start=1.0, end=2.0, text="嗎"),
            ],
        )
        xml_text = build_musicxml(result, title="測試曲")
        root = ET.fromstring(xml_text)

        self.assertEqual(root.tag, "score-partwise")
        self.assertEqual(root.findtext("work/work-title"), "測試曲")
        harmonies = root.findall(".//harmony")
        self.assertEqual(len(harmonies), 2)
        lyrics = [el.text for el in root.findall(".//lyric/text")]
        self.assertEqual(lyrics, ["你", "好", "嗎"])

        # Each measure duration must sum to 16 ticks (4/4 with divisions=4)
        for measure in root.findall(".//part/measure"):
            total = sum(int(d.text) for d in measure.findall("note/duration"))
            self.assertEqual(total, 16)


if __name__ == "__main__":
    unittest.main()
