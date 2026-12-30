"""Audio analysis: tempo/key, vocal melody, chord progression, and Cantonese/mixed lyrics."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

# Krumhansl-Schmuckler major & minor key profiles (C=0..B=11)
_MAJOR_PROFILE = [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]
_MINOR_PROFILE = [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]

PITCH_CLASS_NAMES_SHARP = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
# Circle-of-fifths value for major key root index (C=0..B=11)
_MAJOR_FIFTHS = {
    0: 0,   # C
    7: 1,   # G
    2: 2,   # D
    9: 3,   # A
    4: 4,   # E
    11: 5,  # B
    6: 6,   # F#
    1: -5,  # Db
    8: -4,  # Ab
    3: -3,  # Eb
    10: -2, # Bb
    5: -1,  # F
}


@dataclass
class NoteEvent:
    start: float  # seconds
    end: float    # seconds
    midi: int
    lyric: str | None = None


@dataclass
class ChordEvent:
    start: float  # seconds
    end: float    # seconds
    root_pc: int  # 0=C .. 11=B
    quality: str  # "major" | "minor" | "dominant" | "minor-seventh" | "major-seventh"


@dataclass
class LyricToken:
    start: float  # seconds
    end: float    # seconds
    text: str


@dataclass
class TranscriptionResult:
    bpm: float
    key_fifths: int
    key_mode: str  # "major" | "minor"
    duration: float
    notes: list[NoteEvent]
    chords: list[ChordEvent]
    lyrics: list[LyricToken]


def _require_librosa():
    try:
        import librosa  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "缺少 `librosa`，請先在虛擬環境安裝：`pip install -e '.[analysis]'`"
        ) from exc
    return librosa


def detect_key_from_chroma(chroma_mean: list[float] | "np.ndarray") -> tuple[int, str]:
    """Estimate key signature (fifths, mode) using Krumhansl-Schmuckler correlation."""
    values = [float(x) for x in chroma_mean]
    if len(values) != 12 or not any(values):
        return 0, "major"

    def _pearson(xs: list[float], ys: list[float]) -> float:
        n = len(xs)
        mx = sum(xs) / n
        my = sum(ys) / n
        num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
        den_x = sum((x - mx) ** 2 for x in xs) ** 0.5
        den_y = sum((y - my) ** 2 for y in ys) ** 0.5
        if den_x == 0.0 or den_y == 0.0:
            return -2.0
        return num / (den_x * den_y)

    best_score = -2.0
    best_pc = 0
    best_mode = "major"

    for pc in range(12):
        maj_rot = _MAJOR_PROFILE[-pc:] + _MAJOR_PROFILE[:-pc] if pc else _MAJOR_PROFILE
        maj_corr = _pearson(values, maj_rot)
        if maj_corr > best_score:
            best_score, best_pc, best_mode = maj_corr, pc, "major"

        min_rot = _MINOR_PROFILE[-pc:] + _MINOR_PROFILE[:-pc] if pc else _MINOR_PROFILE
        min_corr = _pearson(values, min_rot)
        if min_corr > best_score:
            best_score, best_pc, best_mode = min_corr, pc, "minor"

    if best_mode == "major":
        return _MAJOR_FIFTHS[best_pc], "major"
    # Relative major of minor key pc is (pc + 3) % 12
    rel_major = (best_pc + 3) % 12
    return _MAJOR_FIFTHS[rel_major], "minor"


def _build_chord_templates() -> list[tuple[int, str, list[float]]]:
    templates: list[tuple[int, str, list[float]]] = []
    qualities = [
        ("major", [0, 4, 7], 1.0),
        ("minor", [0, 3, 7], 1.0),
        ("dominant", [0, 4, 7, 10], 0.92),
        ("minor-seventh", [0, 3, 7, 10], 0.92),
        ("major-seventh", [0, 4, 7, 11], 0.92),
    ]
    for quality, intervals, weight in qualities:
        for root in range(12):
            vec = [0.0] * 12
            for iv in intervals:
                vec[(root + iv) % 12] = 1.0
            norm = sum(v * v for v in vec) ** 0.5
            templates.append((root, quality, [(v / norm) * weight for v in vec]))
    return templates


_CHORD_TEMPLATES = _build_chord_templates()


def detect_chords_from_audio(
    y: "np.ndarray",
    sr: int,
    beat_times: "np.ndarray",
    beats_per_chord: int = 2,
) -> list[ChordEvent]:
    """Detect chord progression grouped by `beats_per_chord` (default: 2 = half measure in 4/4)."""
    import numpy as np

    librosa = _require_librosa()
    chroma = librosa.feature.chroma_cqt(y=y, sr=sr)
    n_frames = chroma.shape[1]
    duration = len(y) / sr
    step_beats = max(1, int(beats_per_chord))

    if len(beat_times) < 2:
        step = 1.0
        beat_times = np.arange(0.0, duration, step)

    raw_chords: list[ChordEvent] = []
    for i in range(0, len(beat_times), step_beats):
        t_start = float(beat_times[i])
        t_end = float(beat_times[i + step_beats]) if i + step_beats < len(beat_times) else duration
        if t_end <= t_start:
            continue

        f_start = int(librosa.time_to_frames(t_start, sr=sr))
        f_end = int(librosa.time_to_frames(t_end, sr=sr))
        f_start = max(0, min(f_start, n_frames - 1))
        f_end = max(f_start + 1, min(f_end, n_frames))

        vec = np.mean(chroma[:, f_start:f_end], axis=1)
        norm = np.linalg.norm(vec)
        if norm < 1e-6:
            continue
        vec = vec / norm

        best_root, best_qual, best_score = 0, "major", -1.0
        for root, qual, tmpl in _CHORD_TEMPLATES:
            score = float(np.dot(vec, tmpl))
            if score > best_score:
                best_score = score
                best_root = root
                best_qual = qual

        if raw_chords and raw_chords[-1].root_pc == best_root and raw_chords[-1].quality == best_qual:
            raw_chords[-1].end = t_end
        else:
            raw_chords.append(
                ChordEvent(start=t_start, end=t_end, root_pc=best_root, quality=best_qual)
            )
    return raw_chords


def extract_melody_notes(
    vocals_wav: Path,
    min_note_dur: float = 0.06,
    voiced_prob_threshold: float = 0.25,
) -> list[NoteEvent]:
    """Extract monophonic vocal melody using librosa.pyin and segment into note events."""
    import numpy as np

    librosa = _require_librosa()
    y, sr = librosa.load(str(vocals_wav), sr=22050, mono=True)
    if len(y) == 0:
        return []

    hop_length = 256
    f0, voiced_flag, voiced_prob = librosa.pyin(
        y,
        fmin=librosa.note_to_hz("C2"),
        fmax=librosa.note_to_hz("C6"),
        sr=sr,
        hop_length=hop_length,
    )
    times = librosa.times_like(f0, sr=sr, hop_length=hop_length)

    # Convert to per-frame MIDI integers (or None if unvoiced)
    midi_frames: list[int | None] = []
    for freq, voiced, prob in zip(f0, voiced_flag, voiced_prob):
        prob_ok = prob is None or (np.isfinite(prob) and float(prob) >= voiced_prob_threshold)
        if voiced and np.isfinite(freq) and prob_ok:
            midi_frames.append(int(round(float(librosa.hz_to_midi(freq)))))
        else:
            midi_frames.append(None)

    # Tiny 3-frame median smoothing on voiced neighbors to kill 1-frame glitches
    smoothed = midi_frames[:]
    for i in range(1, len(midi_frames) - 1):
        window = [m for m in midi_frames[i - 1 : i + 2] if m is not None]
        if len(window) >= 2:
            window.sort()
            smoothed[i] = window[len(window) // 2]

    notes: list[NoteEvent] = []
    cur_midi: int | None = None
    cur_start = 0.0
    frame_dt = hop_length / sr

    for t, midi in zip(times, smoothed):
        if midi is not None:
            if cur_midi is None:
                cur_midi = midi
                cur_start = float(t)
            elif abs(midi - cur_midi) >= 1:
                if float(t) - cur_start >= min_note_dur:
                    notes.append(NoteEvent(start=cur_start, end=float(t), midi=cur_midi))
                cur_midi = midi
                cur_start = float(t)
        else:
            if cur_midi is not None:
                end_t = float(t)
                if end_t - cur_start >= min_note_dur:
                    notes.append(NoteEvent(start=cur_start, end=end_t, midi=cur_midi))
                cur_midi = None

    if cur_midi is not None:
        end_t = float(times[-1]) + frame_dt
        if end_t - cur_start >= min_note_dur:
            notes.append(NoteEvent(start=cur_start, end=end_t, midi=cur_midi))

    return notes


def merge_short_notes(
    notes: list[NoteEvent],
    max_gap: float = 0.10,
    min_note_dur: float = 0.14,
) -> list[NoteEvent]:
    """Merge tiny gaps between identical-pitch notes and drop sub-threshold blips."""
    if not notes:
        return []

    merged: list[NoteEvent] = [
        NoteEvent(start=notes[0].start, end=notes[0].end, midi=notes[0].midi, lyric=notes[0].lyric)
    ]
    for n in notes[1:]:
        prev = merged[-1]
        if n.midi == prev.midi and (n.start - prev.end) <= max_gap:
            prev.end = max(prev.end, n.end)
            if not prev.lyric and n.lyric:
                prev.lyric = n.lyric
        else:
            merged.append(NoteEvent(start=n.start, end=n.end, midi=n.midi, lyric=n.lyric))

    return [n for n in merged if (n.end - n.start) >= min_note_dur]


def extract_melody_notes_crepe(
    vocals_wav: Path,
    min_note_dur: float = 0.14,
    merge_gap: float = 0.10,
    periodicity_threshold: float = 0.45,
    model: str = "tiny",
    device: str = "cpu",
    fmin: float = 98.0,   # ~G2 (reduces low-octave noise hallucinations)
    fmax: float = 880.0,  # ~A5
) -> list[NoteEvent]:
    """Extract monophonic vocal melody using torchcrepe neural pitch tracker."""
    import numpy as np
    import torch
    import torchcrepe

    librosa = _require_librosa()
    y, sr = librosa.load(str(vocals_wav), sr=16000, mono=True)
    if len(y) == 0:
        return []

    audio = torch.tensor(y, dtype=torch.float32).unsqueeze(0)
    hop_length = 160  # 10ms at 16kHz

    target_device = device if device != "auto" else ("cuda" if torch.cuda.is_available() else "cpu")
    pitch, periodicity = torchcrepe.predict(
        audio,
        sr,
        hop_length,
        fmin,
        fmax,
        model=model,
        batch_size=512,
        device=target_device,
        return_periodicity=True,
    )
    # Smooth pitch and periodicity lightly to remove vibrato/glitch jitter
    periodicity = torchcrepe.filter.median(periodicity, 5)
    pitch = torchcrepe.filter.mean(pitch, 3)

    f0 = pitch.squeeze(0).cpu().numpy()
    conf = periodicity.squeeze(0).cpu().numpy()
    frame_dt = hop_length / sr

    midi_frames: list[int | None] = []
    for freq, c in zip(f0, conf):
        if np.isfinite(freq) and freq > 0 and float(c) >= periodicity_threshold:
            midi_frames.append(int(round(float(librosa.hz_to_midi(freq)))))
        else:
            midi_frames.append(None)

    # 5-frame median filter on voiced frames to yield clean, tunable notes
    smoothed = midi_frames[:]
    for i in range(2, len(midi_frames) - 2):
        win = [m for m in midi_frames[i - 2 : i + 3] if m is not None]
        if len(win) >= 3:
            win.sort()
            smoothed[i] = win[len(win) // 2]

    notes: list[NoteEvent] = []
    cur_midi: int | None = None
    cur_start = 0.0
    for i, midi in enumerate(smoothed):
        t = i * frame_dt
        if midi is not None:
            if cur_midi is None:
                cur_midi = midi
                cur_start = t
            elif abs(midi - cur_midi) >= 1:
                if t - cur_start >= min_note_dur:
                    notes.append(NoteEvent(start=cur_start, end=t, midi=cur_midi))
                cur_midi = midi
                cur_start = t
        else:
            if cur_midi is not None:
                if t - cur_start >= min_note_dur:
                    notes.append(NoteEvent(start=cur_start, end=t, midi=cur_midi))
                cur_midi = None

    if cur_midi is not None:
        end_t = len(smoothed) * frame_dt
        if end_t - cur_start >= min_note_dur * 0.6:
            notes.append(NoteEvent(start=cur_start, end=end_t, midi=cur_midi))

    return merge_short_notes(notes, max_gap=merge_gap, min_note_dur=min_note_dur)


def _is_cjk(ch: str) -> bool:
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or 0x20000 <= code <= 0x2A6DF
    )


def split_word_to_syllables(text: str, start: float, end: float) -> list[LyricToken]:
    """Split a Whisper word/chunk into per-character tokens for CJK lyrics."""
    cleaned = text.strip()
    if not cleaned:
        return []
    has_cjk = any(_is_cjk(c) for c in cleaned)
    if not has_cjk:
        return [LyricToken(start=start, end=end, text=cleaned)]

    units = [c for c in cleaned if c.strip() and c not in "，。、！？,.!?;:；：\"'「」『』()（）"]
    if not units:
        return []
    span = max(0.01, end - start) / len(units)
    return [
        LyricToken(start=start + i * span, end=start + (i + 1) * span, text=ch)
        for i, ch in enumerate(units)
    ]


def transcribe_lyrics_whisper(
    vocals_wav: Path,
    language: str = "yue",
    model_size: str = "large-v3-turbo",
    device: str = "auto",
    initial_prompt: str | None = None,
) -> list[LyricToken]:
    """Transcribe vocal stem into timestamped lyric tokens using faster-whisper."""
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "缺少 `faster-whisper`，請先在虛擬環境安裝：`pip install -e '.[lyrics]'`"
        ) from exc

    compute_type = "float16" if device == "cuda" else "int8"
    if device == "auto":
        # Avoid slow float32 fallback when running on CPU
        compute_type = "int8"

    model = WhisperModel(model_size, device=device, compute_type=compute_type)
    prompt = initial_prompt
    if prompt is None and language in {"yue", "zh", "zh-HK", "zh-TW"}:
        prompt = "以下是一首以廣東話為主、可能夾雜英文的流行曲歌詞，請以繁體中文輸出。"

    # Decode via librosa to avoid PyAV API mismatches (`metadata_errors` removed in av>=19)
    librosa = _require_librosa()
    audio_16k, _sr = librosa.load(str(vocals_wav), sr=16000, mono=True)

    lang_arg = None if language == "auto" else language
    segments, _info = model.transcribe(
        audio_16k,
        language=lang_arg,
        word_timestamps=True,
        vad_filter=True,
        initial_prompt=prompt,
    )

    tokens: list[LyricToken] = []
    for seg in segments:
        words = getattr(seg, "words", None)
        if words:
            for w in words:
                tokens.extend(split_word_to_syllables(w.word, float(w.start), float(w.end)))
        else:
            tokens.extend(split_word_to_syllables(seg.text, float(seg.start), float(seg.end)))
    return tokens


def load_lyrics_units(lyrics_path: Path) -> list[str]:
    """Load user-provided lyrics (.txt or .md) and split into singable units."""
    import re

    text = lyrics_path.read_text(encoding="utf-8")
    # Strip optional YAML frontmatter in Markdown files
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            text = parts[2]

    units: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # Skip Markdown headings, dividers, comments, and blockquote-only markers
        if line.startswith("#") or re.fullmatch(r"[-*_]{3,}", line) or line.startswith("<!--"):
            continue
        # Strip light Markdown inline formatting (bold/italic/code/list prefix/blockquote)
        line = re.sub(r"^[>\-\*\+]\s+", "", line)
        line = line.replace("**", "").replace("__", "").replace("`", "")
        line = line.strip()
        if not line:
            continue
        # Split on whitespace first so English words stay intact
        for part in line.split():
            for tok in split_word_to_syllables(part, 0.0, 1.0):
                cleaned = tok.text.strip("，。、！？,.!?;:；：\"'「」『』()（）[]")
                if cleaned:
                    units.append(cleaned)
    return units


def align_custom_lyrics(
    notes: list[NoteEvent],
    units: list[str],
    whisper_tokens: list[LyricToken] | None = None,
) -> list[NoteEvent]:
    """Align user-provided lyrics units onto detected melody notes.

    When multiple Whisper word timestamps are available, use monotonic anchor matching
    to prevent a single missed/extra note from shifting all subsequent lyrics.
    """
    if not notes or not units:
        return notes

    if whisper_tokens and len(whisper_tokens) >= 2:
        # Match units sequentially to whisper token timestamps when texts agree (or proportionally)
        tok_idx = 0
        note_idx = 0
        n_tok = len(whisper_tokens)
        n_notes = len(notes)
        for u_idx, unit in enumerate(units):
            if note_idx >= n_notes:
                break
            # Find matching whisper token ahead (small lookahead window)
            matched_t: float | None = None
            for k in range(tok_idx, min(n_tok, tok_idx + 4)):
                if whisper_tokens[k].text == unit:
                    matched_t = whisper_tokens[k].start
                    tok_idx = k + 1
                    break
            if matched_t is not None:
                best_j = note_idx
                best_d = 0.65
                for j in range(note_idx, min(n_notes, note_idx + 6)):
                    d = abs(notes[j].start - matched_t)
                    if d < best_d:
                        best_d = d
                        best_j = j
                notes[best_j].lyric = unit
                note_idx = best_j + 1
            else:
                notes[note_idx].lyric = unit
                note_idx += 1
        return notes

    start_idx = 0
    if whisper_tokens:
        first_t = whisper_tokens[0].start
        for idx, note in enumerate(notes):
            if note.end >= first_t - 0.3:
                start_idx = idx
                break

    for offset, unit in enumerate(units):
        note_idx = start_idx + offset
        if note_idx >= len(notes):
            break
        notes[note_idx].lyric = unit
    return notes


def align_lyrics_to_notes(notes: list[NoteEvent], lyrics: list[LyricToken]) -> list[NoteEvent]:
    """Attach each lyric token to the nearest unmatched note onset."""
    if not notes or not lyrics:
        return notes

    used: set[int] = set()
    for tok in lyrics:
        best_idx = -1
        best_dist = 0.65  # seconds tolerance
        for idx, note in enumerate(notes):
            if idx in used:
                continue
            dist = abs(note.start - tok.start)
            if dist < best_dist:
                best_dist = dist
                best_idx = idx
        if best_idx >= 0:
            notes[best_idx].lyric = tok.text
            used.add(best_idx)
    return notes


def analyze_audio(
    vocals_wav: Path,
    accompaniment_wav: Path,
    *,
    bpm_override: float | None = None,
    beats_per_chord: int = 2,
    melody_backend: str = "pyin",
    with_lyrics: bool = True,
    lyrics_file: Path | None = None,
    language: str = "yue",
    whisper_model: str = "large-v3-turbo",
    whisper_prompt: str | None = None,
    device: str = "auto",
) -> TranscriptionResult:
    """Run full musical analysis pipeline on vocal and accompaniment stems."""
    import numpy as np

    librosa = _require_librosa()
    y_acc, sr_acc = librosa.load(str(accompaniment_wav), sr=22050, mono=True)
    duration = len(y_acc) / sr_acc

    tempo, beat_frames = librosa.beat.beat_track(y=y_acc, sr=sr_acc)
    detected_bpm = float(np.atleast_1d(tempo)[0]) if np.size(tempo) else 120.0
    bpm = float(bpm_override) if bpm_override else max(40.0, min(220.0, detected_bpm))
    beat_times = librosa.frames_to_time(beat_frames, sr=sr_acc)

    chroma_all = librosa.feature.chroma_cqt(y=y_acc, sr=sr_acc)
    key_fifths, key_mode = detect_key_from_chroma(np.mean(chroma_all, axis=1))

    chords = detect_chords_from_audio(y_acc, sr_acc, beat_times, beats_per_chord=beats_per_chord)
    if melody_backend == "crepe":
        notes = extract_melody_notes_crepe(
            vocals_wav,
            model="full",
            device=device,
        )
    else:
        notes = extract_melody_notes(vocals_wav)

    lyrics: list[LyricToken] = []
    if lyrics_file is not None:
        custom_units = load_lyrics_units(lyrics_file)
        if with_lyrics:
            prompt_hint = whisper_prompt or lyrics_file.read_text(encoding="utf-8")[:400]
            lyrics = transcribe_lyrics_whisper(
                vocals_wav,
                language=language,
                model_size=whisper_model,
                device=device,
                initial_prompt=prompt_hint,
            )
        align_custom_lyrics(notes, custom_units, whisper_tokens=lyrics)
    elif with_lyrics:
        lyrics = transcribe_lyrics_whisper(
            vocals_wav,
            language=language,
            model_size=whisper_model,
            device=device,
            initial_prompt=whisper_prompt,
        )
        align_lyrics_to_notes(notes, lyrics)

    return TranscriptionResult(
        bpm=round(bpm, 1),
        key_fifths=key_fifths,
        key_mode=key_mode,
        duration=duration,
        notes=notes,
        chords=chords,
        lyrics=lyrics,
    )
