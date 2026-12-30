import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))
sys.path.insert(0, str(ROOT_DIR / "tools"))

from listening.musicxml_builder import write_musicxml
from listening.transcription import ChordEvent, NoteEvent, TranscriptionResult
from tools.piano_roll import build_state_from_musicxml, prepare_state_for_input


class TestMusicXMLOpen(unittest.TestCase):
    def test_build_state_from_musicxml_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            xml_path = tmp_dir / "sample.musicxml"
            res = TranscriptionResult(
                bpm=120.0,
                key_fifths=-1,
                key_mode="major",
                duration=8.0,
                notes=[
                    NoteEvent(start=0.0, end=0.5, midi=65, lyric="你"),
                    NoteEvent(start=0.5, end=2.5, midi=69, lyric="好"),
                ],
                chords=[
                    ChordEvent(start=0.0, end=2.0, root_pc=5, quality="major"),
                    ChordEvent(start=2.0, end=4.0, root_pc=2, quality="minor"),
                ],
                lyrics=[],
            )
            write_musicxml(res, xml_path, title="測試樂譜", divisions=4)

            state = build_state_from_musicxml(xml_path)
            self.assertEqual(state["title"], "測試樂譜")
            self.assertEqual(state["bpm"], 120.0)
            self.assertEqual(state["keyFifths"], -1)
            self.assertEqual(len(state["notes"]), 2)
            self.assertEqual(state["notes"][0]["midi"], 65)
            self.assertEqual(state["notes"][0]["lyric"], "你")
            self.assertEqual(state["notes"][1]["midi"], 69)
            self.assertEqual(state["notes"][1]["lyric"], "好")
            self.assertAlmostEqual(state["notes"][1]["startBeat"], 1.0, places=2)
            self.assertAlmostEqual(state["notes"][1]["endBeat"], 5.0, places=2)
            self.assertEqual(len(state["chords"]), 2)
            self.assertEqual(state["chords"][0]["label"], "F")
            self.assertEqual(state["chords"][1]["label"], "Dm")

    def test_build_state_from_mxl_and_prepare_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            xml_path = tmp_dir / "inner.musicxml"
            mxl_path = tmp_dir / "score.mxl"
            res = TranscriptionResult(
                bpm=100.0,
                key_fifths=0,
                key_mode="major",
                duration=2.4,
                notes=[NoteEvent(start=0.0, end=0.6, midi=60, lyric="La")],
                chords=[],
                lyrics=[],
            )
            write_musicxml(res, xml_path, title="MXL曲", divisions=4)

            with zipfile.ZipFile(mxl_path, "w") as zf:
                zf.writestr(
                    "META-INF/container.xml",
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<container><rootfiles>'
                    '<rootfile full-path="score.musicxml" media-type="application/vnd.recordare.musicxml+xml"/>'
                    "</rootfiles></container>",
                )
                zf.write(xml_path, arcname="score.musicxml")

            st_path, out_xml = prepare_state_for_input(mxl_path)
            self.assertTrue(st_path.exists())
            self.assertEqual(out_xml, mxl_path.with_suffix(".musicxml").resolve())
            loaded = json.loads(st_path.read_text(encoding="utf-8"))
            self.assertEqual(loaded["title"], "MXL曲")
            self.assertEqual(loaded["bpm"], 100.0)
            self.assertEqual(len(loaded["notes"]), 1)
            self.assertEqual(loaded["notes"][0]["midi"], 60)


if __name__ == "__main__":
    unittest.main()
