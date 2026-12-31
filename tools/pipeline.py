#!/usr/bin/env python3
"""
Unified Audio-to-Lead-Sheet pipeline for Listening.

Each new song gets its own isolated workspace under `songs/<slug>/`:
  songs/<slug>/
    source.wav                  (Step 1: fetch — full mix, 44.1kHz stereo)
    vocals.wav / no_vocals.wav  (Step 2: separate — OPTIONAL htdemucs_ft for ear monitoring)
    muscriptor.mid              (Step 3: muscriptor — local GPU transcription on ORIGINAL source.wav!)
    <slug>.analysis.json / .md  (Step 4: analyze — key, BPM, chords, sections, repeats)
    <slug>-pianoroll.json       (Step 5: game — Piano Roll interactive editor on 8767)
    <slug>-FINAL.musicxml/.pdf  (exported directly from Piano Roll)

Examples:
  python tools/pipeline.py my-song --step fetch --url "https://www.youtube.com/watch?v=..."
  python tools/pipeline.py my-song --step muscriptor
  python tools/pipeline.py my-song --step analyze
  python tools/pipeline.py my-song --step separate     # optional, for vocal waveform
  python tools/pipeline.py my-song --step game         # builds state & opens piano_roll.py on 8767
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT_DIR / "tools"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from listening.paths import flake_ref, get_data_dir, get_songs_dir, get_venv_dir


VENV_DIR = get_venv_dir(ROOT_DIR)
PYTHON = str(VENV_DIR / "bin" / "python") if (VENV_DIR / "bin" / "python").exists() else sys.executable
MUSCRIPTOR_BIN = str(VENV_DIR / "bin" / "muscriptor")


def song_paths(slug: str) -> dict[str, Path]:
    base = get_songs_dir(ROOT_DIR) / slug
    return {
        "dir": base,
        "source_wav": base / "source.wav",
        "source_full_wav": base / "source.full.wav",
        "vocals_wav": base / "demucs" / "htdemucs_ft" / "source" / "vocals.wav",
        "inst_wav": base / "demucs" / "htdemucs_ft" / "source" / "no_vocals.wav",
        "midi": base / "muscriptor.mid",
        "voice_midi": base / "voice.mid",
        "analysis_prefix": base / slug,
        "analysis_json": base / f"{slug}.analysis.json",
        "bars_json": base / f"{slug}-bars.json",
        "lyrics_md": base / "lyrics.md",
        "game_xml": base / f"{slug}-GAME.musicxml",
        "xref_prefix": base / slug,
        "pianoroll_json": base / f"{slug}-pianoroll.json",
        "pianoroll_xml": base / f"{slug}-pianoroll.musicxml",
        "final_xml": base / f"{slug}-FINAL.musicxml",
    }


def rel_to_root(p: Path) -> str:
    data_dir = get_data_dir(ROOT_DIR)
    try:
        return str(p.resolve().relative_to(data_dir.resolve()))
    except ValueError:
        return str(p.resolve())


def run_cmd(cmd: list[str]) -> None:
    print("→", " ".join(cmd))
    subprocess.run(cmd, check=True)


def run_in_nix(cmd: list[str], *, needs_ml_libs: bool = False) -> None:
    import os
    import shutil
    in_dev_shell = bool(os.environ.get("IN_NIX_SHELL"))
    can_enter_nix = (ROOT_DIR / "flake.nix").exists() and bool(shutil.which("nix"))
    if (not needs_ml_libs or in_dev_shell) and (shutil.which(cmd[0]) or not can_enter_nix):
        run_cmd(cmd)
        return
    if not can_enter_nix:
        run_cmd(cmd)
        return
    full = ["nix", "develop", flake_ref(ROOT_DIR), "--no-write-lock-file", "-c", *cmd]
    print("→", " ".join(full))
    run_cwd = get_data_dir(ROOT_DIR) if str(ROOT_DIR).startswith("/nix/store/") else ROOT_DIR
    run_cwd.mkdir(parents=True, exist_ok=True)
    subprocess.run(full, check=True, cwd=str(run_cwd))


def step_fetch(p: dict[str, Path], url: str | None, audio: Path | None) -> None:
    p["dir"].mkdir(parents=True, exist_ok=True)
    if audio:
        run_in_nix(["ffmpeg", "-y", "-i", str(audio), "-ar", "44100", "-ac", "2", str(p["source_wav"])])
    elif url:
        import os
        raw_dl = p["dir"] / "download.%(ext)s"
        yt_cmd = ["yt-dlp", "-x", "--audio-format", "wav"]
        cookies_file = os.environ.get("LISTENING_YTDLP_COOKIES", "").strip()
        cookies_browser = os.environ.get("LISTENING_YTDLP_COOKIES_FROM_BROWSER", "").strip()
        if cookies_file:
            yt_cmd.extend(["--cookies", cookies_file])
        elif cookies_browser:
            yt_cmd.extend(["--cookies-from-browser", cookies_browser])
        yt_cmd.extend(["-o", str(raw_dl), url])
        run_in_nix(yt_cmd)
        dl_wav = p["dir"] / "download.wav"
        if dl_wav.exists():
            run_in_nix(["ffmpeg", "-y", "-i", str(dl_wav), "-ar", "44100", "-ac", "2", str(p["source_wav"])])
            dl_wav.unlink(missing_ok=True)
    else:
        raise SystemExit("Please provide --url or --audio for --step fetch.")
    print(f"✓ Saved: {p['source_wav']}")


def step_trim(p: dict[str, Path], start: str = "", end: str = "", restore: bool = False) -> None:
    """Trim source.wav to [start, end] (backing up untouched original to source.full.wav), or restore."""
    import shutil

    src = p["source_wav"]
    full = p["source_full_wav"]
    if restore:
        if not full.exists():
            raise SystemExit("找不到備份檔 source.full.wav，無法還原。")
        shutil.copy2(full, src)
        print(f"✓ Restored full audio: {src}")
        return
    if not src.exists() and not full.exists():
        raise SystemExit(f"Missing {src}. Run --step fetch first.")
    start_s = (start or "").strip()
    end_s = (end or "").strip()
    if not start_s and not end_s:
        raise SystemExit("Please provide --start and/or --end for --step trim.")
    if not full.exists():
        shutil.copy2(src, full)
        print(f"✓ Backed up original audio to: {full}")
    cmd = ["ffmpeg", "-y"]
    if start_s:
        cmd.extend(["-ss", start_s])
    if end_s:
        cmd.extend(["-to", end_s])
    cmd.extend(["-i", str(full), "-ar", "44100", "-ac", "2", str(src)])
    run_in_nix(cmd)
    print(f"✓ Trimmed {src} ({start_s or '0'} -> {end_s or 'end'})")


def step_separate(p: dict[str, Path]) -> None:
    if not p["source_wav"].exists():
        raise SystemExit(f"Missing {p['source_wav']}. Run --step fetch first.")
    out_dir = p["dir"] / "demucs"
    run_in_nix([
        PYTHON, "-m", "demucs", "-n", "htdemucs_ft", "--two-stems", "vocals",
        "-o", str(out_dir), str(p["source_wav"]),
    ], needs_ml_libs=True)
    print(f"✓ Separated stems in {out_dir}")


def step_fast(p: dict[str, Path]) -> None:
    """
    Lightweight Path B: fast BPM / key / chord detection from source.wav using librosa
    (no MuScriptor required), generating a clean blank Piano Roll ready for manual entry.
    """
    if not p["source_wav"].exists():
        raise SystemExit(f"Missing {p['source_wav']}. Run --step fetch first.")
    script = f"""
import json, math, sys
from pathlib import Path
import librosa, numpy as np
sys.path.insert(0, {str(ROOT_DIR)!r})
from listening.transcription import detect_key_from_chroma

wav = Path({str(p['source_wav'])!r})
y, sr = librosa.load(str(wav), sr=22050, mono=True)
duration = float(len(y) / sr)
tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr)
bpm = round(float(np.atleast_1d(tempo)[0]), 2) or 120.0
beat_times = librosa.frames_to_time(beat_frames, sr=sr)
offset_sec = round(float(beat_times[0]), 3) if len(beat_times) else 0.0
spb = 60.0 / bpm
total_beats = max(16.0, float(math.ceil(max(0.0, duration - offset_sec) / spb / 4.0) * 4.0))

chroma = librosa.feature.chroma_cqt(y=y, sr=sr)
chroma_mean = [float(v) for v in chroma.mean(axis=1)]
key_fifths, key_mode = detect_key_from_chroma(chroma_mean)
pc_names = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]

# Simple per-bar chord inference from chroma_cqt
templates = []
for root in range(12):
    for qual, ivs in [("major", (0, 4, 7)), ("minor", (0, 3, 7))]:
        v = np.zeros(12)
        for iv in ivs:
            v[(root + iv) % 12] = 1.0
        templates.append((root, qual, v / np.linalg.norm(v)))

hop_sec = 512.0 / sr
chords = []
n_bars = max(1, int(total_beats // 4))
for bi in range(n_bars):
    t0 = offset_sec + bi * 4 * spb
    t1 = t0 + 4 * spb
    f0 = max(0, int(t0 / hop_sec))
    f1 = min(chroma.shape[1], max(f0 + 1, int(t1 / hop_sec)))
    vec = chroma[:, f0:f1].mean(axis=1)
    norm = float(np.linalg.norm(vec))
    if norm < 1e-6:
        continue
    vec = vec / norm
    best_r, best_q, best_s = 0, "major", -1.0
    for r, q, tmpl in templates:
        s = float(np.dot(vec, tmpl))
        if s > best_s:
            best_r, best_q, best_s = r, q, s
    lbl = pc_names[best_r] + ("m" if best_q == "minor" else "")
    chords.append({{"startBeat": bi * 4.0, "endBeat": (bi + 1) * 4.0, "rootPc": best_r, "quality": best_q, "label": lbl}})

voc = Path({str(p['vocals_wav'])!r})
inst = Path({str(p['inst_wav'])!r})
state = {{
    "title": {p['dir'].name!r},
    "bpm": bpm,
    "keyFifths": int(key_fifths),
    "audioOffsetSec": offset_sec,
    "totalBeats": total_beats,
    "audio": {{
        "mix": {rel_to_root(p['source_wav'])!r},
        "vocals": {rel_to_root(p['vocals_wav'])!r} if voc.exists() else {rel_to_root(p['source_wav'])!r},
        "accompaniment": {rel_to_root(p['inst_wav'])!r} if inst.exists() else {rel_to_root(p['source_wav'])!r},
    }},
    "chords": chords,
    "notes": [],
}}
out_p = Path({str(p['pianoroll_json'])!r})
out_p.parent.mkdir(parents=True, exist_ok=True)
out_p.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"✓ Fast grid ready: BPM={{bpm}}, offset={{offset_sec}}s, key_fifths={{key_fifths}}, bars={{n_bars}}, chords={{len(chords)}}")
"""
    run_in_nix([PYTHON, "-c", script], needs_ml_libs=True)


def step_muscriptor(p: dict[str, Path]) -> None:
    if not p["source_wav"].exists():
        raise SystemExit(f"Missing {p['source_wav']}. Run --step fetch first.")
    musc = MUSCRIPTOR_BIN
    # ALWAYS transcribe the untouched full mix source.wav (never separated stems!)
    # Use `large` in bfloat16 (CPU-first loading patch in _work/muscriptor fits 8GB VRAM).
    run_in_nix([
        musc, "transcribe", str(p["source_wav"]),
        "--model", "large", "--dtype", "bfloat16",
        "--output", str(p["midi"]),
    ], needs_ml_libs=True)
    print(f"✓ Saved MIDI skeleton (large/bfloat16): {p['midi']}")


def _read_midi_notes_seconds(mid_path: Path) -> list[tuple[float, float, int]]:
    """Extract (start_sec, end_sec, midi) using the MIDI file's own tempo map."""
    import mido

    mid = mido.MidiFile(str(mid_path))
    tpb = mid.ticks_per_beat
    # Collect sorted tempo changes across all tracks (in ticks)
    tempo_events: list[tuple[int, int]] = [(0, 500000)]
    for tr in mid.tracks:
        tick = 0
        for msg in tr:
            tick += msg.time
            if msg.type == "set_tempo":
                tempo_events.append((tick, int(msg.tempo)))
    tempo_events.sort(key=lambda x: x[0])

    def _tick_to_sec(target_tick: int) -> float:
        sec = 0.0
        cur_tick = 0
        cur_tempo = 500000
        for ev_tick, ev_tempo in tempo_events:
            if ev_tick >= target_tick:
                break
            if ev_tick > cur_tick:
                sec += mido.tick2second(ev_tick - cur_tick, tpb, cur_tempo)
                cur_tick = ev_tick
            cur_tempo = ev_tempo
        if target_tick > cur_tick:
            sec += mido.tick2second(target_tick - cur_tick, tpb, cur_tempo)
        return sec

    out: list[tuple[float, float, int]] = []
    for tr in mid.tracks:
        tick = 0
        active: dict[int, list[int]] = {}
        for msg in tr:
            tick += msg.time
            if msg.type == "note_on" and msg.velocity > 0:
                active.setdefault(msg.note, []).append(tick)
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                if active.get(msg.note):
                    st_tick = active[msg.note].pop(0)
                    if tick > st_tick:
                        s_sec = _tick_to_sec(st_tick)
                        e_sec = _tick_to_sec(tick)
                        if e_sec > s_sec:
                            out.append((s_sec, e_sec, int(msg.note)))
    return out


def step_voice(p: dict[str, Path]) -> None:
    """Run MuScriptor-large with `--instruments voice`, preferring separated `vocals.wav`
    when available (to avoid guitar/instrument bleed), and project absolute seconds onto
    the main song's beat grid (0 drift even when vocals lack drums/bass)."""
    if not p["source_wav"].exists():
        raise SystemExit(f"Missing {p['source_wav']}. Run --step fetch first.")

    # Prefer sample-exact Demucs vocals stem so guitars/backing don't masquerade as voice
    input_wav = p["vocals_wav"] if p["vocals_wav"].exists() else p["source_wav"]
    used_separated = input_wav == p["vocals_wav"]
    print(f"  Using {'separated vocals.wav' if used_separated else 'full mix source.wav'}: {input_wav}")

    # Lock MuScriptor's tempo grid to main song BPM when known
    main_bpm: float | None = None
    audio_offset_sec = 0.0
    if p["pianoroll_json"].exists():
        _st = json.loads(p["pianoroll_json"].read_text(encoding="utf-8"))
        if _st.get("bpm"):
            main_bpm = float(_st["bpm"])
        if _st.get("audioOffsetSec") is not None:
            audio_offset_sec = float(_st["audioOffsetSec"])
    elif p["analysis_json"].exists():
        _an = json.loads(p["analysis_json"].read_text(encoding="utf-8"))
        if _an.get("bpm"):
            main_bpm = float(_an["bpm"])

    musc = MUSCRIPTOR_BIN
    cmd = [
        musc, "transcribe", str(input_wav),
        "--instruments", "voice",
        "--model", "large", "--dtype", "bfloat16",
        "--output", str(p["voice_midi"]),
    ]
    if main_bpm is not None and 30.0 <= main_bpm <= 260.0:
        cmd.extend(["--bpm", f"{main_bpm:.2f}"])
    run_in_nix(cmd, needs_ml_libs=True)
    print(f"✓ Saved voice-only MIDI (large/bfloat16): {p['voice_midi']}")

    # Merge voice track into pianoroll.json using absolute-second projection onto main beat grid
    if p["pianoroll_json"].exists():
        state = json.loads(p["pianoroll_json"].read_text(encoding="utf-8"))
        bpm = float(state.get("bpm") or main_bpm or 120.0)
        spb = 60.0 / max(1.0, bpm)
        offset_sec = float(state.get("audioOffsetSec") or audio_offset_sec or 0.0)
        raw_v: list[dict] = []
        for s_sec, e_sec, midi in _read_midi_notes_seconds(p["voice_midi"]):
            sb = max(0.0, (s_sec - offset_sec) / spb)
            eb = max(sb + 0.06, (e_sec - offset_sec) / spb)
            raw_v.append({"startBeat": sb, "endBeat": eb, "midi": midi})
        raw_v.sort(key=lambda x: (x["startBeat"], -x["midi"]))
        groups: list[list[dict]] = []
        for n in raw_v:
            if groups and abs(n["startBeat"] - groups[-1][0]["startBeat"]) <= 0.18:
                groups[-1].append(n)
            else:
                groups.append([n])
        next_id = max((int(n.get("id") or 0) for n in state.get("notes", [])), default=0) + 1
        sky_notes: list[dict] = []
        for grp in groups:
            grp.sort(key=lambda x: -x["midi"])
            top = grp[0]
            # Snap voice note start/end onto 16th-note grid (0.25 beat) for clean editing & export
            sb_q = max(0.0, round(top["startBeat"] * 4.0) / 4.0)
            eb_q = max(sb_q + 0.25, round(top["endBeat"] * 4.0) / 4.0)
            sky_notes.append({
                "id": next_id,
                "layer": "voice",
                "midi": top["midi"],
                "startBeat": sb_q,
                "endBeat": eb_q,
                "isLead": True,
                "lyric": "",
            })
            next_id += 1
        sys.path.insert(0, str(ROOT_DIR))
        from listening.postprocess import (
            apply_backing_beat_shift,
            estimate_audio_beat_shift,
            fill_empty_chords,
            filter_voice_hallucinations,
        )
        sky_notes, vf_stats = filter_voice_hallucinations(sky_notes)
        if vf_stats["droppedBasic"] or vf_stats["droppedLoopNotes"]:
            print(
                f"  ✓ Filtered {vf_stats['droppedBasic']} out-of-range/stuck notes "
                f"and {vf_stats['droppedLoopNotes']} repetition-loop notes "
                f"({len(vf_stats['droppedLoops'])} loops)"
            )
            for lp in vf_stats["droppedLoops"][:6]:
                print(
                    f"    - loop beat {lp['startBeat']}..{lp['endBeat']} "
                    f"midi={lp['midi']} (x{lp['count']})"
                )
        if not sky_notes:
            print("  ⚠ All voice.mid notes were filtered out — keeping existing voice layer.")
            return
        # Replace old voice layer, keep backing/chords intact
        others = [n for n in state.get("notes", []) if n.get("layer") != "voice"]
        state["notes"] = sorted(others + sky_notes, key=lambda x: (float(x["startBeat"]), -int(x["midi"])))
        sh = estimate_audio_beat_shift(p["source_wav"], sky_notes, bpm)
        if abs(sh) >= 1e-6:
            apply_backing_beat_shift(state, sh)
            print(f"  ✓ Auto-aligned voice/backing by {sh:+.2f} beats")
        total_b = max(float(state.get("totalBeats") or 64.0), max((float(n["endBeat"]) for n in state["notes"]), default=64.0))
        filled, fc = fill_empty_chords(state.get("chords") or [], total_b)
        if fc > 0:
            state["chords"] = filled
        p["pianoroll_json"].with_suffix(".json.voice.bak").write_bytes(p["pianoroll_json"].read_bytes())
        p["pianoroll_json"].write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"✓ Merged {len(sky_notes)} voice-only lead notes into {p['pianoroll_json']}")


def step_analyze(p: dict[str, Path]) -> None:
    if not p["midi"].exists():
        raise SystemExit(f"Missing {p['midi']}. Run --step muscriptor first.")
    run_cmd([PYTHON, str(TOOLS_DIR / "analyze_skeleton.py"), str(p["midi"]), "-o", str(p["analysis_prefix"])])


def _attach_bar_lyrics_to_voice(state: dict, bars_json: Path) -> int:
    """Mark skyline lead `voice` notes as isLead=True, and attach per-bar lyrics when `*-bars.json` exists."""
    # ALWAYS mark skyline (highest note per onset cluster) on voice track as isLead=True
    voice_notes = sorted([n for n in state["notes"] if n.get("layer") == "voice"], key=lambda x: (x["startBeat"], -x["midi"]))
    groups: list[list[dict]] = []
    for n in voice_notes:
        if groups and abs(n["startBeat"] - groups[-1][0]["startBeat"]) <= 0.18:
            groups[-1].append(n)
        else:
            groups.append([n])
    lead_notes: list[dict] = []
    for grp in groups:
        grp.sort(key=lambda x: -x["midi"])
        for gi, gn in enumerate(grp):
            gn["isLead"] = (gi == 0)
            gn.setdefault("lyric", "")
        lead_notes.append(grp[0])

    if not bars_json.exists():
        return 0
    bd = json.loads(bars_json.read_text(encoding="utf-8"))
    if bd.get("barOffsetSec"):
        state["audioOffsetSec"] = float(bd["barOffsetSec"])
    if bd.get("bpm"):
        state["bpm"] = float(bd["bpm"])

    # Simple syllable tokenizer (CJK char or ASCII word)
    import re
    placed = 0
    for gn in lead_notes:
        gn["lyric"] = ""

    for b in bd.get("bars") or []:
        txt = (b.get("lyric") or "").strip()
        if not txt:
            continue
        units = re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?|[\u4e00-\u9fff]", txt)
        if not units:
            continue
        bn = int(b["bar"])
        b0, b1 = (bn - 1) * 4.0, bn * 4.0
        in_bar = [n for n in lead_notes if b0 - 0.05 <= n["startBeat"] < b1 - 0.05]
        if not in_bar:
            continue
        if len(in_bar) >= len(units):
            for ui, u in enumerate(units):
                ni = int(round(ui * (len(in_bar) - 1) / max(1, len(units) - 1))) if len(units) > 1 else 0
                if not in_bar[ni]["lyric"]:
                    in_bar[ni]["lyric"] = u
                    placed += 1
                else:
                    for k in range(ni + 1, len(in_bar)):
                        if not in_bar[k]["lyric"]:
                            in_bar[k]["lyric"] = u
                            placed += 1
                            break
        else:
            for ui, n in enumerate(in_bar):
                n["lyric"] = units[ui]
                placed += 1
    return placed


def _build_pianoroll_state(p: dict[str, Path], start_bar: int, use_game: bool = True) -> None:
    sys.path.insert(0, str(TOOLS_DIR))
    from piano_roll import build_initial_state  # noqa: E402

    analysis = json.loads(p["analysis_json"].read_text(encoding="utf-8")) if p["analysis_json"].exists() else {}
    key_fifths = int(analysis.get("keyFifths", -1))
    state = build_initial_state(p["midi"], p["lyrics_md"] if p["lyrics_md"].exists() else None, key_fifths=key_fifths)
    state["title"] = p["dir"].name
    state["audio"] = {
        "mix": rel_to_root(p["source_wav"]),
        "vocals": rel_to_root(p["vocals_wav"]) if p["vocals_wav"].exists() else rel_to_root(p["source_wav"]),
        "accompaniment": rel_to_root(p["inst_wav"]) if p["inst_wav"].exists() else rel_to_root(p["source_wav"]),
    }

    next_id = 1
    for n in state["notes"]:
        n["id"] = next_id
        next_id += 1
        if n.get("layer") == "voice":
            n["isLead"] = False
            n["lyric"] = ""

    if not use_game:
        placed = _attach_bar_lyrics_to_voice(state, p["bars_json"])
        state["notes"].sort(key=lambda x: (x["startBeat"], -x["midi"]))
        state["totalBeats"] = max(state.get("totalBeats", 64.0), max((n["endBeat"] for n in state["notes"]), default=64.0))
        p["pianoroll_json"].write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"✓ Built MuScriptor-only Piano Roll state: {p['pianoroll_json']} ({len(state['notes'])} notes, {placed} lyrics)")
        return

    # Overlay GAME monophonic notes as green `game` layer locked to bar grid
    step_to_pc = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
    if p["game_xml"].exists():
        tree = ET.parse(p["game_xml"])
        part = tree.getroot().find("part")
        divisions = 1
        bar_offset = (start_bar - 1) * 4.0
        for m_idx, meas in enumerate(part.findall("measure")):
            attrs = meas.find("attributes")
            if attrs is not None:
                de = attrs.find("divisions")
                if de is not None and de.text:
                    divisions = max(1, int(de.text))
            beat = 0.0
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
                pel = el.find("pitch")
                if pel is not None and dur > 0:
                    step = pel.findtext("step") or "C"
                    alter = int(round(float(pel.findtext("alter") or "0")))
                    octave = int(pel.findtext("octave") or "4")
                    midi = (octave + 1) * 12 + step_to_pc.get(step, 0) + alter
                    lyric = (el.findtext("lyric/text") or "").strip()
                    state["notes"].append({
                        "id": next_id,
                        "layer": "game",
                        "midi": midi,
                        "startBeat": round(bar_offset + m_idx * 4.0 + beat, 3),
                        "endBeat": round(bar_offset + m_idx * 4.0 + beat + dur, 3),
                        "isLead": False,
                        "lyric": lyric,
                    })
                    next_id += 1
                if not is_chord:
                    beat += dur

    state["notes"].sort(key=lambda x: (x["startBeat"], -x["midi"]))
    # Auto-align MuScriptor MIDI layers & chords directly to source.wav onset envelope (no GAME needed)
    voice_ns = [n for n in state["notes"] if n.get("layer") == "voice"]
    game_ns = [n for n in state["notes"] if n.get("layer") == "game"]
    sys.path.insert(0, str(ROOT_DIR))
    from listening.postprocess import (
        apply_backing_beat_shift,
        estimate_audio_beat_shift,
        estimate_backing_beat_shift,
        fill_empty_chords,
    )
    shift = 0.0
    if game_ns and voice_ns:
        shift = estimate_backing_beat_shift(game_ns, voice_ns)
    elif p["source_wav"].exists() and state["notes"]:
        shift = estimate_audio_beat_shift(p["source_wav"], state["notes"], float(state.get("bpm") or 120.0))
    if abs(shift) >= 1e-6:
        shifted_cnt = apply_backing_beat_shift(state, shift)
        print(f"  ✓ Auto-aligned MuScriptor MIDI & chords by {shift:+.2f} beats ({shifted_cnt} notes)")
    state["totalBeats"] = max(state.get("totalBeats", 64.0), max((n["endBeat"] for n in state["notes"]), default=64.0))
    filled_chords, chords_filled = fill_empty_chords(state.get("chords") or [], state["totalBeats"])
    if chords_filled > 0:
        state["chords"] = filled_chords
        print(f"  ✓ Auto-filled {chords_filled} empty chord bar(s)")
    p["pianoroll_json"].write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"✓ Built Piano Roll state: {p['pianoroll_json']} ({len(state['notes'])} notes)")


def step_game(p: dict[str, Path], start_bar: int, end_bar: int, port: int, open_gui: bool = True, use_game: bool = False) -> None:
    if not p["bars_json"].exists() and not p["midi"].exists():
        raise SystemExit(f"Missing {p['midi']}. Run --step muscriptor first.")
    _build_pianoroll_state(p, start_bar, use_game=False)
    if open_gui:
        run_cmd([
            PYTHON, str(TOOLS_DIR / "piano_roll.py"),
            "--state", str(p["pianoroll_json"]),
            "--output", str(p["pianoroll_xml"]),
            "--port", str(port),
        ])


def main() -> int:
    parser = argparse.ArgumentParser(description="Listening Audio-to-Lead-Sheet pipeline")
    parser.add_argument("slug", help="Song folder slug under songs/<slug>/")
    parser.add_argument(
        "--step",
        required=True,
        choices=["auto", "fetch", "trim", "separate", "muscriptor", "voice", "fast", "analyze", "game"],
    )
    parser.add_argument("--with-separate", action="store_true", help="Include optional htdemucs_ft separation in --step auto")
    parser.add_argument("--with-voice", action="store_true", help="Include MuScriptor-large --instruments voice (on vocals.wav) + Piano Roll build in --step auto")
    parser.add_argument("--url", help="YouTube URL for --step fetch")
    parser.add_argument("--audio", type=Path, help="Local audio file for --step fetch")
    parser.add_argument("--start", default="", help="Trim start timestamp (e.g. 00:30 or 30) for --step trim")
    parser.add_argument("--end", default="", help="Trim end timestamp (e.g. 03:45 or 225) for --step trim")
    parser.add_argument("--restore", action="store_true", help="Restore source.full.wav back to source.wav for --step trim")
    parser.add_argument("--start-bar", type=int, default=1)
    parser.add_argument("--end-bar", type=int, default=0)
    parser.add_argument("--no-gui", action="store_true")
    parser.add_argument("--use-game", action="store_true", help="Overlay GAME vocal transcription (default: pure MuScriptor + bar lyrics)")
    parser.add_argument("--port", type=int, default=0, help="Override default port (game=8767)")
    args = parser.parse_args()

    p = song_paths(args.slug)
    if args.step == "auto":
        if not p["source_wav"].exists():
            print("=== [1/4] Fetching audio ===")
            step_fetch(p, args.url, args.audio)
        else:
            print("=== [1/4] source.wav already exists — skipping fetch ===")
        if not p["midi"].exists():
            print("=== [2/4] Running local MuScriptor (on full mix source.wav) ===")
            step_muscriptor(p)
        else:
            print("=== [2/4] muscriptor.mid already exists — skipping ===")
        if not p["analysis_json"].exists():
            print("=== [3/4] Analyzing key, BPM, chords, sections & repeats ===")
            step_analyze(p)
        else:
            print("=== [3/4] analysis.json already exists — skipping ===")
        if args.with_separate:
            if not p["vocals_wav"].exists():
                print("=== [4/5] Separating vocals/accompaniment (htdemucs_ft) ===")
                step_separate(p)
            else:
                print("=== [4/5] vocals.wav already exists — skipping ===")
        if args.with_voice:
            if not p["pianoroll_json"].exists() and p["midi"].exists():
                print("=== [5a/5] Building initial Piano Roll state ===")
                _build_pianoroll_state(p, 1, use_game=False)
            if not p["voice_midi"].exists():
                print("=== [5/5] Extracting vocal lead (MuScriptor-large --instruments voice on vocals.wav) ===")
                step_voice(p)
            else:
                print("=== [5/5] voice.mid already exists — skipping ===")
        print("✓ Auto preparation complete! Ready for Piano Roll.")
    elif args.step == "fetch":
        step_fetch(p, args.url, args.audio)
    elif args.step == "trim":
        step_trim(p, start=args.start, end=args.end, restore=args.restore)
    elif args.step == "fast":
        step_fast(p)
    elif args.step == "separate":
        step_separate(p)
    elif args.step == "muscriptor":
        step_muscriptor(p)
    elif args.step == "voice":
        step_voice(p)
    elif args.step == "analyze":
        step_analyze(p)
    elif args.step == "game":
        step_game(p, args.start_bar, args.end_bar, args.port or 8767, open_gui=not args.no_gui, use_game=args.use_game)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
