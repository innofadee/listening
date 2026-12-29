#!/usr/bin/env python3
"""
Dedicated Audio-to-Score Editor for Listening (localhost 127.0.0.1).
Built for heavy editing after transcription:
- Audition REAL audio (Mix / Vocals / Inst) alongside synthesized MIDI melody
- Edit pitch (▲/▼ or text), duration (−/+ 0.25 beat), Split, Merge, Add, Delete notes
- Edit chords & lyrics per bar with ripple push/pull (⇤/⇥)
- One-click Save .musicxml, Export .pdf (via MuseScore), and Open in MuseScore
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import re
import shutil
import subprocess
import urllib.parse
import webbrowser
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
PITCH_RE = re.compile(r"^([A-G])([#b]?)(\d)$")
STEP_TO_SEMI = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
PC_NAMES_FLAT = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
PC_NAMES_SHARP = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

BEAT_TYPE_MAP = [
    (4.0, "whole", False),
    (3.0, "half", True),
    (2.0, "half", False),
    (1.5, "quarter", True),
    (1.0, "quarter", False),
    (0.75, "eighth", True),
    (0.5, "eighth", False),
    (0.25, "16th", False),
]

HTML_PAGE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Listening 音訊轉譜編輯器</title>
  <style>
    :root {
      --bg: #0c0f16;
      --surface: #151925;
      --surface-2: #1d2333;
      --border: rgba(255,255,255,0.10);
      --text: #eef2f9;
      --muted: #93a0b8;
      --blue: #60a5fa;
      --green: #34d399;
      --amber: #fbbf24;
      --red: #f87171;
      --violet: #a78bfa;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans TC", sans-serif;
    }
    header {
      position: sticky;
      top: 0;
      z-index: 30;
      background: rgba(12, 15, 22, 0.96);
      backdrop-filter: blur(10px);
      border-bottom: 1px solid var(--border);
      padding: 10px 16px;
      display: flex;
      flex-wrap: wrap;
      gap: 8px 12px;
      align-items: center;
      justify-content: space-between;
    }
    .brand { display: flex; flex-direction: column; }
    .brand strong { font-size: 0.98rem; }
    .brand span { font-size: 0.74rem; color: var(--muted); }
    .row { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
    button, input, select {
      background: var(--surface-2);
      border: 1px solid var(--border);
      color: var(--text);
      border-radius: 7px;
      padding: 5px 9px;
      font-size: 0.84rem;
      font-family: inherit;
    }
    button { cursor: pointer; font-weight: 600; }
    button:hover { border-color: var(--blue); }
    button:disabled { opacity: 0.35; cursor: not-allowed; }
    button.active { background: #294066; border-color: var(--blue); color: #dbeafe; }
    button.save { background: var(--green); color: #052218; border-color: var(--green); }
    button.pdf { background: var(--amber); color: #241902; border-color: var(--amber); }
    button.ms { background: var(--violet); color: #160c2e; border-color: var(--violet); }
    label.field { display: inline-flex; align-items: center; gap: 4px; color: var(--muted); font-size: 0.8rem; }
    label.field input { width: 68px; padding: 4px 6px; }
    #status { font-size: 0.82rem; font-weight: 600; color: var(--green); }
    main { width: 100%; max-width: none; margin: 0; padding: 12px 16px 48px; display: flex; flex-direction: column; gap: 10px; }
    .m-card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 10px 12px;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .m-card.playing { outline: 1.5px solid var(--green); }
    .m-head {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
      justify-content: space-between;
    }
    .m-title { font-weight: 800; font-size: 0.9rem; }
    .m-time { font-size: 0.75rem; color: var(--muted); margin-left: 6px; }
    .beat-badge {
      font-size: 0.75rem;
      font-weight: 700;
      padding: 2px 7px;
      border-radius: 99px;
      background: rgba(52, 211, 153, 0.14);
      color: var(--green);
    }
    .beat-badge.warn {
      background: rgba(251, 191, 36, 0.18);
      color: var(--amber);
    }
    input.chord-in { width: 120px; font-weight: 700; color: #fde68a; }
    .notes-strip {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      align-items: stretch;
      width: 100%;
    }
    .note-box {
      background: var(--surface-2);
      border: 1px solid var(--border);
      border-radius: 9px;
      padding: 6px;
      min-width: 96px;
      display: flex;
      flex-direction: column;
      gap: 4px;
      cursor: pointer;
    }
    .note-box.is-rest { opacity: 0.65; border-style: dashed; }
    .note-box.is-selected { outline: 1.5px solid var(--blue); background: #1d2940; }
    .note-box.is-now { outline: 1.5px solid var(--green); background: #16302a; }
    .n-row { display: flex; gap: 3px; align-items: center; justify-content: space-between; }
    .n-row button { padding: 2px 5px; font-size: 0.72rem; flex: 1; }
    .n-row button.is-tied { background: #3b2d63; border-color: var(--violet); color: #ede9fe; }
    .cand-row { display: flex; flex-wrap: wrap; gap: 3px; align-items: center; }
    .cand-btn {
      padding: 2px 5px;
      font-size: 0.68rem;
      border-radius: 5px;
      background: #252c3f;
      border: 1px solid rgba(255,255,255,0.14);
      color: var(--muted);
      cursor: pointer;
    }
    .cand-btn:hover { border-color: var(--amber); color: var(--text); }
    .cand-btn.is-cur { background: rgba(251, 191, 36, 0.25); border-color: var(--amber); color: #fde68a; font-weight: 800; }
    input.p-in { width: 100%; text-align: center; font-weight: 800; padding: 3px 4px; font-size: 0.85rem; }
    input.l-in { width: 100%; text-align: center; padding: 3px 4px; font-size: 0.9rem; color: #fde68a; }
    .dur-txt { font-size: 0.7rem; color: var(--muted); text-align: center; }
    .roll-wrap {
      position: relative;
      height: 44px;
      width: 100%;
      background: #0f131e;
      border: 1px solid var(--border);
      border-radius: 8px;
      overflow: hidden;
      display: flex;
    }
    .roll-beat-line {
      position: absolute;
      top: 0;
      bottom: 0;
      width: 1px;
      background: rgba(255,255,255,0.22);
      pointer-events: none;
      z-index: 3;
    }
    .roll-beat-lbl {
      position: absolute;
      top: 2px;
      left: 4px;
      font-size: 0.62rem;
      color: rgba(255,255,255,0.55);
      pointer-events: none;
      z-index: 4;
    }
    #toast {
      position: fixed;
      bottom: 24px;
      left: 50%;
      transform: translateX(-50%) translateY(20px);
      background: #10b981;
      color: #041d15;
      font-weight: 800;
      font-size: 0.92rem;
      padding: 10px 18px;
      border-radius: 999px;
      box-shadow: 0 8px 28px rgba(0,0,0,0.45);
      opacity: 0;
      pointer-events: none;
      transition: opacity 0.18s ease, transform 0.18s ease;
      z-index: 100;
    }
    #toast.show { opacity: 1; transform: translateX(-50%) translateY(0); }
    #toast.err { background: #f87171; color: #2b0606; }
    .wave-wrap {
      position: sticky;
      top: 56px;
      z-index: 25;
      background: rgba(12, 15, 22, 0.96);
      border-bottom: 1px solid var(--border);
      padding: 6px 16px 8px;
    }
    #waveCanvas {
      width: 100%;
      height: 86px;
      display: block;
      border-radius: 8px;
      background: #101420;
      border: 1px solid var(--border);
      cursor: pointer;
    }
    .wave-legend {
      display: flex;
      justify-content: space-between;
      font-size: 0.72rem;
      color: var(--muted);
      margin-top: 3px;
    }
    .roll-note {
      position: relative;
      height: 100%;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 0.72rem;
      font-weight: 700;
      color: #0b1526;
      background: rgba(96, 165, 250, 0.85);
      border-right: 1px solid #0f131e;
      overflow: hidden;
      white-space: nowrap;
      text-overflow: ellipsis;
      cursor: pointer;
      z-index: 2;
    }
    .roll-note.is-rest {
      background: repeating-linear-gradient(45deg, rgba(255,255,255,0.03), rgba(255,255,255,0.03) 4px, rgba(255,255,255,0.07) 4px, rgba(255,255,255,0.07) 8px);
      color: var(--muted);
    }
    .roll-note.is-tied { background: rgba(167, 139, 250, 0.82); color: #160c2e; }
    .roll-note.is-now { background: var(--green) !important; color: #052218 !important; }
    .chord-btn { padding: 4px 7px; font-size: 0.78rem; }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <strong id="title">Listening 音訊轉譜編輯器</strong>
      <span id="meta">載入中...</span>
    </div>
    <div class="row">
      <span id="trackGroup" class="row">
        <button data-track="mix" class="active">原曲</button>
        <button data-track="vocals">人聲</button>
        <button data-track="accompaniment">伴奏</button>
      </span>
      <label class="field">BPM <input id="bpmIn" type="number" step="0.5" min="40" max="240" /></label>
      <label class="field">音軌起點(s) <input id="audioOffIn" type="number" step="0.05" /></label>
      <label class="field">速度
        <select id="speedSel" title="同步放慢音訊與譜面速度方便對拍">
          <option value="0.5">0.5×</option>
          <option value="0.75">0.75×</option>
          <option value="1" selected>1.0×</option>
        </select>
      </label>
      <button id="chordToggleBtn" class="active" title="播放譜面時同步播放和弦伴奏">🎹 和弦聲</button>
      <button id="undoBtn" title="復原 (Ctrl+Z)" disabled>↶</button>
      <button id="redoBtn" title="重做 (Ctrl+Shift+Z / Ctrl+Y)" disabled>↷</button>
      <button id="stopBtn">■ 停止</button>
      <button class="save" id="saveBtn">💾 儲存 .musicxml</button>
      <button class="pdf" id="pdfBtn">📄 匯出 PDF</button>
      <button class="ms" id="msBtn">🎼 MuseScore</button>
    </div>
  </header>

  <div class="wave-wrap" id="waveWrap" style="display:none;">
    <canvas id="waveCanvas" height="86"></canvas>
    <div class="wave-legend">
      <span id="waveInfo">波形載入中...</span>
      <span>粗藍線＝小節第 1 拍 · 細灰線＝第 2/3/4 拍 · 綠線＝播放位置 · 點擊波形可跳轉</span>
    </div>
  </div>

  <main>
    <div class="row" style="justify-content: space-between;">
      <span style="font-size: 0.78rem; color: var(--muted);">
        快捷鍵：<code>Ctrl+Z</code> 復原 · <code>Ctrl+S</code> 儲存 · <code>Space</code> 同播目前小節 · <code>↑/↓</code> 半音 · <code>Shift+↑/↓</code> 八度 · <code>[ / ]</code> 時值 · <code>S</code> 切開 · <code>M</code> 合併 · <code>T</code> 連前 · <code>R</code> 休止 · <code>Del</code> 刪除
      </span>
      <span id="status"></span>
    </div>
    <div id="measures"></div>
  </main>

  <audio id="player" preload="auto"></audio>
  <div id="toast"></div>

  <script>
    let score = null;
    let audioCtx = null;
    let activeTrack = 'mix';
    let hasAudio = false;
    let chordsEnabled = true;
    let playbackSpeed = 1.0;
    let toastTimer = null;
    let stopAt = null;
    let playingBar = -1;
    let synthTimers = [];
    let selectedNote = { mi: 0, ni: 0 };
    let candidatesMap = {};
    const undoStack = [];
    const redoStack = [];
    const MAX_UNDO = 60;
    const player = document.getElementById('player');

    function updateUndoUi() {
      const ub = document.getElementById('undoBtn');
      const rb = document.getElementById('redoBtn');
      if (ub) ub.disabled = undoStack.length === 0;
      if (rb) rb.disabled = redoStack.length === 0;
    }

    function pushUndo() {
      if (!score) return;
      const snap = JSON.stringify(score);
      if (undoStack.length && undoStack[undoStack.length - 1] === snap) return;
      undoStack.push(snap);
      if (undoStack.length > MAX_UNDO) undoStack.shift();
      redoStack.length = 0;
      updateUndoUi();
    }

    function doUndo() {
      if (!undoStack.length) return;
      redoStack.push(JSON.stringify(score));
      score = JSON.parse(undoStack.pop());
      updateUndoUi();
      render();
      showToast('↶ 已復原');
    }

    function doRedo() {
      if (!redoStack.length) return;
      undoStack.push(JSON.stringify(score));
      score = JSON.parse(redoStack.pop());
      updateUndoUi();
      render();
      showToast('↷ 已重做');
    }
    const statusEl = document.getElementById('status');
    const toastEl = document.getElementById('toast');
    const waveCanvas = document.getElementById('waveCanvas');
    const waveCtx = waveCanvas.getContext('2d');
    const waveWrap = document.getElementById('waveWrap');
    let peaksData = { peaks: [], peaksPerSec: 40, duration: 0 };
    let viewBarIdx = 0;
    const WAVE_WIN_SEC = 16;

    async function loadPeaks(track) {
      if (!hasAudio) return;
      waveWrap.style.display = 'block';
      const resp = await fetch(`/api/peaks/${track}`);
      if (resp.ok) {
        peaksData = await resp.json();
        document.getElementById('waveInfo').textContent = `波形（${track} · ${peaksData.duration.toFixed(1)}s）`;
        drawWave();
      }
    }

    function drawWave() {
      if (!hasAudio || !score || !peaksData.peaks.length) return;
      const rect = waveCanvas.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      const w = Math.max(300, Math.round(rect.width));
      const h = Math.round(rect.height || 86);
      if (waveCanvas.width !== w * dpr || waveCanvas.height !== h * dpr) {
        waveCanvas.width = w * dpr;
        waveCanvas.height = h * dpr;
      }
      waveCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
      waveCtx.clearRect(0, 0, w, h);

      const anchorTime = !player.paused ? player.currentTime : barStartSec(playingBar >= 0 ? playingBar : viewBarIdx);
      const winStart = Math.max(0, Math.min(Math.max(0, peaksData.duration - WAVE_WIN_SEC), anchorTime - 2.0));
      const winEnd = winStart + WAVE_WIN_SEC;
      const toX = (t) => ((t - winStart) / WAVE_WIN_SEC) * w;

      waveCtx.strokeStyle = 'rgba(255,255,255,0.08)';
      waveCtx.beginPath();
      waveCtx.moveTo(0, h / 2);
      waveCtx.lineTo(w, h / 2);
      waveCtx.stroke();

      // Highlight currently playing bar
      if (playingBar >= 0 && score.measures[playingBar]) {
        const s0 = barStartSec(playingBar);
        const s1 = s0 + (score.measures[playingBar].beats || 4) * (60 / (score.bpm || 120));
        const x0 = Math.max(0, toX(s0)), x1 = Math.min(w, toX(s1));
        if (x1 > x0) {
          waveCtx.fillStyle = 'rgba(52, 211, 153, 0.14)';
          waveCtx.fillRect(x0, 0, x1 - x0, h);
        }
      }

      const pps = peaksData.peaksPerSec || 40;
      const i0 = Math.max(0, Math.floor(winStart * pps));
      const i1 = Math.min(peaksData.peaks.length, Math.ceil(winEnd * pps));
      waveCtx.fillStyle = 'rgba(251, 191, 36, 0.65)';
      for (let i = i0; i < i1; i++) {
        const x = toX(i / pps);
        const amp = Math.max(0.015, peaksData.peaks[i]) * (h * 0.44);
        waveCtx.fillRect(x, h / 2 - amp, Math.max(1.2, (w / ((i1 - i0) || 1)) * 0.72), amp * 2);
      }

      const spb = 60.0 / (score.bpm || 120);
      score.measures.forEach((m, mi) => {
        const mStart = barStartSec(mi);
        const nBeats = m.beats || 4;
        for (let bi = 0; bi < nBeats; bi++) {
          const x = toX(mStart + bi * spb);
          if (x < 0 || x > w) continue;
          const isBar = bi === 0;
          waveCtx.strokeStyle = isBar ? '#60a5fa' : 'rgba(255,255,255,0.22)';
          waveCtx.lineWidth = isBar ? 1.8 : 1;
          waveCtx.beginPath();
          waveCtx.moveTo(x, 0);
          waveCtx.lineTo(x, h);
          waveCtx.stroke();
          if (isBar) {
            waveCtx.fillStyle = '#bfdbfe';
            waveCtx.font = 'bold 10px system-ui, sans-serif';
            waveCtx.fillText(`M${String(m.number).padStart(2, '0')}`, x + 3, 12);
          }
        }
      });

      const px = toX(player.currentTime || 0);
      if (px >= 0 && px <= w) {
        waveCtx.strokeStyle = '#34d399';
        waveCtx.lineWidth = 2;
        waveCtx.beginPath();
        waveCtx.moveTo(px, 0);
        waveCtx.lineTo(px, h);
        waveCtx.stroke();
      }
      waveCanvas._winStart = winStart;
    }

    waveCanvas.addEventListener('click', (e) => {
      if (!hasAudio || !peaksData.duration) return;
      const rect = waveCanvas.getBoundingClientRect();
      const frac = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
      const t = Math.max(0, Math.min(peaksData.duration, (waveCanvas._winStart || 0) + frac * WAVE_WIN_SEC));
      player.currentTime = t;
      player.playbackRate = playbackSpeed;
      player.play().catch(() => {});
      drawWave();
    });
    window.addEventListener('resize', drawWave);

    function showToast(msg, isErr = false) {
      toastEl.textContent = msg;
      toastEl.classList.toggle('err', isErr);
      toastEl.classList.add('show');
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => toastEl.classList.remove('show'), 2200);
    }

    const STEP_TO_SEMI = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 };
    const PC_FLAT = ['C', 'Db', 'D', 'Eb', 'E', 'F', 'Gb', 'G', 'Ab', 'A', 'Bb', 'B'];
    const PC_SHARP = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B'];

    function setStatus(msg, isErr = false) {
      statusEl.textContent = msg;
      statusEl.style.color = isErr ? '#f87171' : '#34d399';
    }

    function ensureAudioCtx() {
      if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      if (audioCtx.state === 'suspended') audioCtx.resume();
    }

    function parseChordMidis(tok) {
      const m = /^([A-G])([#b]?)(m|m7|maj7|7)?$/.exec((tok || '').trim().replace('♭', 'b').replace('♯', '#'));
      if (!m) return [];
      const alt = m[2] === '#' ? 1 : m[2] === 'b' ? -1 : 0;
      const rootSemi = (STEP_TO_SEMI[m[1]] + alt + 12) % 12;
      const rootMidi = 48 + rootSemi; // C3..B3 comfortable accompaniment range
      const ext = m[3] || '';
      const ivs = ext === 'm' ? [0, 3, 7] : ext === 'm7' ? [0, 3, 7, 10] : ext === 'maj7' ? [0, 4, 7, 11] : ext === '7' ? [0, 4, 7, 10] : [0, 4, 7];
      return ivs.map(iv => rootMidi + iv);
    }

    function playChord(chordStr, delaySec, durSec, gainLevel = 0.05) {
      const toks = (chordStr || '').split(/\\s+/).filter(Boolean);
      if (!toks.length) return;
      const segDur = durSec / toks.length;
      toks.forEach((tok, idx) => {
        const midis = parseChordMidis(tok);
        midis.forEach(midi => {
          playTone(midi, delaySec + idx * segDur, segDur * 0.96, gainLevel);
        });
      });
    }

    function playTone(midi, delaySec = 0, durSec = 0.28, gainLevel = 0.22) {
      ensureAudioCtx();
      const now = audioCtx.currentTime + delaySec;
      const osc = audioCtx.createOscillator();
      const g = audioCtx.createGain();
      osc.type = 'triangle';
      osc.frequency.setValueAtTime(440 * Math.pow(2, (midi - 69) / 12), now);
      g.gain.setValueAtTime(0.001, now);
      g.gain.linearRampToValueAtTime(gainLevel, now + 0.015);
      g.gain.exponentialRampToValueAtTime(0.001, now + Math.max(0.08, durSec));
      osc.connect(g);
      g.connect(audioCtx.destination);
      osc.start(now);
      osc.stop(now + Math.max(0.09, durSec) + 0.02);
    }

    function parsePitch(label) {
      const s = (label || '').trim().replace('♭', 'b').replace('♯', '#');
      if (!s || s.toUpperCase() === 'REST') return null;
      const m = /^([A-Ga-g])([#b]?)(\\d)$/.exec(s);
      if (!m) return undefined;
      const step = m[1].toUpperCase();
      const alt = m[2] === '#' ? 1 : m[2] === 'b' ? -1 : 0;
      const oct = parseInt(m[3], 10);
      return (oct + 1) * 12 + STEP_TO_SEMI[step] + alt;
    }

    function midiToLabel(midi) {
      const names = (score && score.keyFifths < 0) ? PC_FLAT : PC_SHARP;
      return `${names[((midi % 12) + 12) % 12]}${Math.floor(midi / 12) - 1}`;
    }

    function stopAll() {
      player.pause();
      stopAt = null;
      synthTimers.forEach(clearTimeout);
      synthTimers = [];
      playingBar = -1;
      document.querySelectorAll('.m-card.playing').forEach(el => el.classList.remove('playing'));
      document.querySelectorAll('.note-box.is-now').forEach(el => el.classList.remove('is-now'));
    }

    function barStartSec(mIdx) {
      const spb = 60.0 / (score.bpm || 120);
      let beats = 0;
      for (let i = 0; i < mIdx; i++) beats += (score.measures[i].beats || 4);
      return (score.audioOffsetSec || 0) + beats * spb;
    }

    function playBar(mIdx, mode) {
      stopAll();
      const m = score.measures[mIdx];
      if (!m) return;
      playingBar = mIdx;
      viewBarIdx = mIdx;
      const card = document.getElementById(`m-${mIdx}`);
      if (card) card.classList.add('playing');
      drawWave();
      const spb = 60.0 / (score.bpm || 120);
      const effSpb = spb / playbackSpeed;
      const tStart = barStartSec(mIdx);
      const tDur = (m.beats || 4) * spb;
      const effDur = (m.beats || 4) * effSpb;

      if ((mode === 'audio' || mode === 'both') && hasAudio) {
        player.playbackRate = playbackSpeed;
        player.currentTime = Math.max(0, tStart);
        stopAt = tStart + tDur;
        player.play().catch(() => {});
      }
      if (mode === 'synth' || mode === 'both') {
        if (chordsEnabled && m.chords) {
          playChord(m.chords, 0, effDur, mode === 'both' ? 0.032 : 0.052);
        }
        let offSec = 0;
        m.notes.forEach((n, ni) => {
          const dSec = (n.durationBeats || 0.25) * effSpb;
          if (!n.isRest && n.midi !== null && !n.tieFromPrev) {
            let totalDur = dSec;
            for (let k = ni + 1; k < m.notes.length; k++) {
              if (!m.notes[k].isRest && m.notes[k].tieFromPrev && m.notes[k].midi === n.midi) {
                totalDur += (m.notes[k].durationBeats || 0.25) * effSpb;
              } else {
                break;
              }
            }
            playTone(n.midi, offSec, totalDur * 0.92, mode === 'both' ? 0.14 : 0.24);
          }
          const startMs = offSec * 1000;
          synthTimers.push(setTimeout(() => {
            document.querySelectorAll('.note-box.is-now, .roll-note.is-now').forEach(el => el.classList.remove('is-now'));
            const box = document.getElementById(`nb-${mIdx}-${ni}`);
            if (box) box.classList.add('is-now');
            const rn = document.getElementById(`rn-${mIdx}-${ni}`);
            if (rn) rn.classList.add('is-now');
          }, startMs));
          offSec += dSec;
        });
        synthTimers.push(setTimeout(stopAll, (offSec + 0.15) * 1000));
      }
    }

    player.addEventListener('timeupdate', () => {
      drawWave();
      if (stopAt !== null && player.currentTime >= stopAt) {
        stopAll();
      }
    });

    function shiftLyricFlat(mIdx, nIdx, dir) {
      pushUndo();
      const slots = [];
      score.measures.forEach((m, mi) => {
        m.notes.forEach((n, ni) => {
          if (!n.isRest) slots.push({ mi, ni, n });
        });
      });
      const pos = slots.findIndex(s => s.mi === mIdx && s.ni === nIdx);
      if (pos < 0) return;
      if (dir > 0) {
        for (let i = slots.length - 1; i > pos; i--) slots[i].n.lyric = slots[i - 1].n.lyric || '';
        slots[pos].n.lyric = '';
      } else {
        for (let i = pos; i < slots.length - 1; i++) slots[i].n.lyric = slots[i + 1].n.lyric || '';
        slots[slots.length - 1].n.lyric = '';
      }
      render();
    }

    function render() {
      document.getElementById('title').textContent = score.title || 'Listening 音訊轉譜編輯器';
      document.getElementById('meta').textContent = `${score.fileName} · 調號 fifths=${score.keyFifths} · ${score.measures.length} 小節`;
      document.getElementById('bpmIn').value = score.bpm;
      document.getElementById('audioOffIn').value = score.audioOffsetSec || 0;

      const root = document.getElementById('measures');
      root.innerHTML = '';

      score.measures.forEach((m, mi) => {
        const card = document.createElement('div');
        card.className = 'm-card';
        card.id = `m-${mi}`;

        const head = document.createElement('div');
        head.className = 'm-head';

        const left = document.createElement('div');
        left.className = 'row';
        const tSec = barStartSec(mi);
        const mTitle = document.createElement('span');
        mTitle.innerHTML = `<span class="m-title">M${String(m.number).padStart(2, '0')}</span><span class="m-time">${tSec.toFixed(1)}s</span>`;

        const sumBeats = m.notes.reduce((a, n) => a + (n.durationBeats || 0), 0);
        const target = m.beats || 4;
        const badge = document.createElement('span');
        badge.className = `beat-badge ${Math.abs(sumBeats - target) > 0.01 ? 'warn' : ''}`;
        badge.textContent = `${Number(sumBeats.toFixed(2))} / ${target} 拍`;

        const cIn = document.createElement('input');
        cIn.className = 'chord-in';
        cIn.value = m.chords || '';
        cIn.placeholder = '和弦 (如 F Dm)';
        cIn.addEventListener('input', () => { m.chords = cIn.value; });

        const cPlay = document.createElement('button');
        cPlay.className = 'chord-btn';
        cPlay.textContent = '🎹';
        cPlay.title = '只試聽這一小節的和弦';
        cPlay.addEventListener('click', () => {
          const spb = 60.0 / (score.bpm || 120);
          playChord(m.chords, 0, target * spb, 0.065);
        });

        left.append(mTitle, badge, cIn, cPlay);

        const right = document.createElement('div');
        right.className = 'row';
        const bAudio = document.createElement('button');
        bAudio.textContent = '▶ 音訊';
        bAudio.disabled = !hasAudio;
        bAudio.addEventListener('click', () => playBar(mi, 'audio'));
        const bSynth = document.createElement('button');
        bSynth.textContent = '♪ 譜面';
        bSynth.addEventListener('click', () => playBar(mi, 'synth'));
        const bBoth = document.createElement('button');
        bBoth.textContent = '▶+♪ 同播';
        bBoth.disabled = !hasAudio;
        bBoth.addEventListener('click', () => playBar(mi, 'both'));
        right.append(bAudio, bSynth, bBoth);

        head.append(left, right);

        // Proportional visual note-length timeline across the measure
        const roll = document.createElement('div');
        roll.className = 'roll-wrap';
        const totalRollBeats = Math.max(target, sumBeats || target);
        for (let b = 0; b < target; b++) {
          if (b > 0) {
            const line = document.createElement('div');
            line.className = 'roll-beat-line';
            line.style.left = `${(b / totalRollBeats) * 100}%`;
            roll.appendChild(line);
          }
          const lbl = document.createElement('span');
          lbl.className = 'roll-beat-lbl';
          lbl.style.left = `${(b / totalRollBeats) * 100 + 0.6}%`;
          lbl.textContent = String(b + 1);
          roll.appendChild(lbl);
        }
        m.notes.forEach((n, ni) => {
          const seg = document.createElement('div');
          seg.className = `roll-note ${n.isRest ? 'is-rest' : ''} ${n.tieFromPrev ? 'is-tied' : ''}`;
          seg.id = `rn-${mi}-${ni}`;
          seg.style.flex = `${n.durationBeats || 0.25} 1 0%`;
          seg.textContent = n.isRest ? 'R' : (n.lyric || n.pitchLabel);
          seg.title = `${n.pitchLabel} · ${n.durationBeats}拍${n.lyric ? ' · ' + n.lyric : ''}`;
          seg.addEventListener('click', () => {
            selectedNote = { mi, ni };
            viewBarIdx = mi;
            document.querySelectorAll('.note-box.is-selected').forEach(el => el.classList.remove('is-selected'));
            const boxEl = document.getElementById(`nb-${mi}-${ni}`);
            if (boxEl) boxEl.classList.add('is-selected');
            drawWave();
            if (!n.isRest && n.midi !== null) {
              playTone(n.midi, 0, Math.min(0.9, (n.durationBeats || 0.5) * (60 / (score.bpm || 120)) / playbackSpeed));
              seg.classList.add('is-now');
              setTimeout(() => seg.classList.remove('is-now'), 240);
            }
          });
          roll.appendChild(seg);
        });

        const strip = document.createElement('div');
        strip.className = 'notes-strip';
        let beatCursor = 0;

        m.notes.forEach((n, ni) => {
          const noteOffsetKey = `${mi}:${(Math.round(beatCursor * 4) / 4).toFixed(2)}`;
          beatCursor += (n.durationBeats || 0.25);
          const candList = candidatesMap[noteOffsetKey] || [];
          const isSel = selectedNote && selectedNote.mi === mi && selectedNote.ni === ni;
          const box = document.createElement('div');
          box.className = `note-box ${n.isRest ? 'is-rest' : ''} ${isSel ? 'is-selected' : ''}`;
          box.id = `nb-${mi}-${ni}`;
          box.style.flex = `${n.durationBeats || 0.25} 1 96px`;
          box.addEventListener('click', (e) => {
            selectedNote = { mi, ni };
            viewBarIdx = mi;
            document.querySelectorAll('.note-box.is-selected').forEach(el => el.classList.remove('is-selected'));
            box.classList.add('is-selected');
            drawWave();
            const tag = (e.target.tagName || '').toLowerCase();
            if (tag === 'button' || tag === 'input') return;
            if (!n.isRest && n.midi !== null) {
              playTone(n.midi, 0, Math.min(0.6, (n.durationBeats || 0.5) * (60 / (score.bpm || 120)) / playbackSpeed));
              box.classList.add('is-now');
              setTimeout(() => box.classList.remove('is-now'), 240);
            }
          });

          const r1 = document.createElement('div');
          r1.className = 'n-row';
          const up = document.createElement('button');
          up.textContent = '▲';
          up.title = '升半音 (↑)';
          up.addEventListener('click', () => {
            pushUndo();
            if (n.isRest) { n.isRest = false; n.midi = 65; }
            else n.midi = Math.min(96, (n.midi ?? 60) + 1);
            n.pitchLabel = midiToLabel(n.midi);
            playTone(n.midi, 0, 0.2);
            render();
          });
          const dn = document.createElement('button');
          dn.textContent = '▼';
          dn.title = '降半音 (↓)';
          dn.addEventListener('click', () => {
            pushUndo();
            if (n.isRest) { n.isRest = false; n.midi = 65; }
            else n.midi = Math.max(36, (n.midi ?? 60) - 1);
            n.pitchLabel = midiToLabel(n.midi);
            playTone(n.midi, 0, 0.2);
            render();
          });
          const dnOct = document.createElement('button');
          dnOct.textContent = '−8';
          dnOct.title = '降八度 (Shift+↓)';
          dnOct.addEventListener('click', () => {
            pushUndo();
            if (n.isRest) { n.isRest = false; n.midi = 53; }
            else n.midi = Math.max(36, (n.midi ?? 60) - 12);
            n.pitchLabel = midiToLabel(n.midi);
            playTone(n.midi, 0, 0.22);
            render();
          });
          const upOct = document.createElement('button');
          upOct.textContent = '+8';
          upOct.title = '升八度 (Shift+↑)';
          upOct.addEventListener('click', () => {
            pushUndo();
            if (n.isRest) { n.isRest = false; n.midi = 77; }
            else n.midi = Math.min(96, (n.midi ?? 60) + 12);
            n.pitchLabel = midiToLabel(n.midi);
            playTone(n.midi, 0, 0.22);
            render();
          });
          const rs = document.createElement('button');
          rs.textContent = n.isRest ? '音' : '休';
          rs.title = '切換休止符/音符 (R)';
          rs.addEventListener('click', () => {
            pushUndo();
            n.isRest = !n.isRest;
            if (n.isRest) { n.midi = null; n.pitchLabel = 'REST'; n.lyric = ''; }
            else { n.midi = 65; n.pitchLabel = midiToLabel(65); }
            render();
          });
          r1.append(dnOct, dn, up, upOct, rs);

          const pIn = document.createElement('input');
          pIn.className = 'p-in';
          pIn.value = n.pitchLabel;
          pIn.addEventListener('change', () => {
            const parsed = parsePitch(pIn.value);
            if (parsed === undefined) { pIn.value = n.pitchLabel; return; }
            if (parsed === null) { n.isRest = true; n.midi = null; n.pitchLabel = 'REST'; n.lyric = ''; }
            else { n.isRest = false; n.midi = parsed; n.pitchLabel = midiToLabel(parsed); playTone(parsed, 0, 0.2); }
            render();
          });

          const lIn = document.createElement('input');
          lIn.className = 'l-in';
          lIn.value = n.lyric || '';
          lIn.disabled = n.isRest;
          lIn.placeholder = n.isRest ? '—' : '詞';
          lIn.addEventListener('input', () => { n.lyric = lIn.value; });
          lIn.addEventListener('keydown', (e) => {
            if (e.key === 'Tab') {
              e.preventDefault();
              const all = Array.from(document.querySelectorAll('input.l-in:not(:disabled)'));
              const cur = all.indexOf(lIn);
              if (cur >= 0) {
                const nxt = all[e.shiftKey ? cur - 1 : cur + 1];
                if (nxt) {
                  nxt.focus();
                  nxt.select();
                  nxt.scrollIntoView({ block: 'center', behavior: 'smooth' });
                }
              }
            }
          });

          const durTxt = document.createElement('div');
          durTxt.className = 'dur-txt';
          durTxt.textContent = `${Number((n.durationBeats || 0.25).toFixed(2))}拍 (${Math.round((n.durationBeats || 0.25) * 4)}/16)`;

          const r2 = document.createElement('div');
          r2.className = 'n-row';
          const dMin = document.createElement('button');
          dMin.textContent = '−時';
          dMin.addEventListener('click', () => {
            pushUndo();
            n.durationBeats = Math.max(0.25, Math.round(((n.durationBeats || 0.25) - 0.25) * 4) / 4);
            render();
          });
          const dPls = document.createElement('button');
          dPls.textContent = '+時';
          dPls.addEventListener('click', () => {
            pushUndo();
            n.durationBeats = Math.min(8, Math.round(((n.durationBeats || 0.25) + 0.25) * 4) / 4);
            render();
          });
          const sp = document.createElement('button');
          sp.textContent = '切';
          sp.title = '將此音符對半切開 (S)';
          sp.disabled = (n.durationBeats || 0.25) < 0.5;
          sp.addEventListener('click', () => {
            pushUndo();
            const half = Math.max(0.25, Math.round(((n.durationBeats || 0.5) / 2) * 4) / 4);
            const rem = Math.max(0.25, Math.round(((n.durationBeats || 0.5) - half) * 4) / 4);
            n.durationBeats = half;
            m.notes.splice(ni + 1, 0, {
              isRest: n.isRest, midi: n.midi, pitchLabel: n.pitchLabel, lyric: '', durationBeats: rem
            });
            render();
          });
          const mg = document.createElement('button');
          mg.textContent = '併';
          mg.title = '與下一個音符合併 (M)';
          mg.disabled = ni >= m.notes.length - 1;
          mg.addEventListener('click', () => {
            pushUndo();
            const nxt = m.notes[ni + 1];
            n.durationBeats = Math.min(8, Math.round(((n.durationBeats || 0.25) + (nxt.durationBeats || 0.25)) * 4) / 4);
            if (!n.lyric && nxt.lyric) n.lyric = nxt.lyric;
            m.notes.splice(ni + 1, 1);
            render();
          });
          r2.append(dMin, dPls, sp, mg);

          const r3 = document.createElement('div');
          r3.className = 'n-row';
          const pull = document.createElement('button');
          pull.textContent = '⇤';
          pull.title = '刪此字並往左拉詞';
          pull.disabled = n.isRest;
          pull.addEventListener('click', () => shiftLyricFlat(mi, ni, -1));
          const push = document.createElement('button');
          push.textContent = '⇥';
          push.title = '留白並往右推詞';
          push.disabled = n.isRest;
          push.addEventListener('click', () => shiftLyricFlat(mi, ni, 1));
          const addB = document.createElement('button');
          addB.textContent = '+音';
          addB.addEventListener('click', () => {
            pushUndo();
            m.notes.splice(ni + 1, 0, {
              isRest: false, midi: n.midi ?? 65, pitchLabel: n.isRest ? midiToLabel(65) : n.pitchLabel, lyric: '', durationBeats: 0.5
            });
            render();
          });
          const delB = document.createElement('button');
          delB.textContent = '刪';
          delB.disabled = m.notes.length <= 1;
          delB.addEventListener('click', () => { pushUndo(); m.notes.splice(ni, 1); render(); });
          r3.append(pull, push, addB, delB);

          const r4 = document.createElement('div');
          r4.className = 'n-row';
          const tieB = document.createElement('button');
          tieB.textContent = n.tieFromPrev ? '連前✓' : '連前';
          tieB.title = '將此音符與前一個音符以延音線（Tie）連起來（可跨小節）(T)';
          tieB.className = n.tieFromPrev ? 'is-tied' : '';
          tieB.disabled = n.isRest || (mi === 0 && ni === 0);
          tieB.addEventListener('click', () => {
            pushUndo();
            n.tieFromPrev = !n.tieFromPrev;
            if (n.tieFromPrev) {
              // Match pitch of previous note automatically (across barline if needed)
              const prev = ni > 0 ? m.notes[ni - 1] : (mi > 0 ? score.measures[mi - 1].notes.slice(-1)[0] : null);
              if (prev && !prev.isRest && prev.midi !== null) {
                n.midi = prev.midi;
                n.pitchLabel = prev.pitchLabel;
              }
            }
            render();
          });
          r4.append(tieB);

          if (candList.length > 1) {
            const cRow = document.createElement('div');
            cRow.className = 'cand-row';
            const arpBtn = document.createElement('button');
            arpBtn.className = 'cand-btn';
            arpBtn.textContent = '🎧';
            arpBtn.title = '依序試聽此拍所有和聲候選音';
            arpBtn.addEventListener('click', (e) => {
              e.stopPropagation();
              candList.forEach((c, ci) => playTone(c.midi, ci * 0.34, 0.30, 0.24));
            });
            cRow.appendChild(arpBtn);
            candList.forEach((c) => {
              const cb = document.createElement('button');
              cb.className = `cand-btn ${(!n.isRest && n.midi === c.midi) ? 'is-cur' : ''}`;
              cb.textContent = c.label;
              cb.title = `試聽並選用 ${c.label}`;
              cb.addEventListener('click', (e) => {
                e.stopPropagation();
                pushUndo();
                n.isRest = false;
                n.midi = c.midi;
                n.pitchLabel = midiToLabel(c.midi);
                playTone(c.midi, 0, 0.32, 0.24);
                render();
              });
              cRow.appendChild(cb);
            });
            box.append(r1, pIn, lIn, durTxt, r2, r3, r4, cRow);
          } else {
            box.append(r1, pIn, lIn, durTxt, r2, r3, r4);
          }
          strip.appendChild(box);
        });

        card.append(head, roll, strip);
        root.appendChild(card);
      });
    }

    async function saveScore() {
      score.bpm = parseFloat(document.getElementById('bpmIn').value) || score.bpm;
      score.audioOffsetSec = parseFloat(document.getElementById('audioOffIn').value) || 0;
      const saveBtn = document.getElementById('saveBtn');
      const resp = await fetch('/api/save', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(score),
      });
      const res = await resp.json();
      if (resp.ok) {
        const msg = `✓ 已儲存 ${res.file} (${new Date().toLocaleTimeString()})`;
        setStatus(msg);
        showToast(msg);
        const orig = saveBtn.textContent;
        saveBtn.textContent = '✓ 已儲存！';
        setTimeout(() => { saveBtn.textContent = orig; }, 1600);
      } else {
        const err = res.error || '儲存失敗';
        setStatus(err, true);
        showToast(err, true);
      }
      return resp.ok;
    }

    document.getElementById('speedSel').addEventListener('change', (e) => {
      playbackSpeed = parseFloat(e.target.value) || 1.0;
      player.playbackRate = playbackSpeed;
      showToast(`播放速度已設為 ${playbackSpeed}×`);
    });

    document.getElementById('bpmIn').addEventListener('change', () => { score.bpm = parseFloat(document.getElementById('bpmIn').value) || score.bpm; render(); drawWave(); });
    document.getElementById('audioOffIn').addEventListener('change', () => { score.audioOffsetSec = parseFloat(document.getElementById('audioOffIn').value) || 0; render(); drawWave(); });
    document.getElementById('undoBtn').addEventListener('click', doUndo);
    document.getElementById('redoBtn').addEventListener('click', doRedo);
    document.getElementById('stopBtn').addEventListener('click', stopAll);

    document.addEventListener('keydown', (e) => {
      const mod = e.ctrlKey || e.metaKey;
      const key = (e.key || '').toLowerCase();
      if (mod && key === 'z') {
        e.preventDefault();
        if (e.shiftKey) doRedo();
        else doUndo();
        return;
      }
      if (mod && key === 'y') {
        e.preventDefault();
        doRedo();
        return;
      }
      if (mod && key === 's') {
        e.preventDefault();
        saveScore();
        return;
      }
      const tag = (e.target.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || !score) return;

      if (e.code === 'Space') {
        e.preventDefault();
        if (playingBar >= 0) stopAll();
        else playBar(viewBarIdx, hasAudio ? 'both' : 'synth');
        return;
      }

      const m = score.measures[selectedNote.mi];
      if (!m) return;
      const ni = Math.min(selectedNote.ni, m.notes.length - 1);
      const n = m.notes[ni];
      if (!n) return;

      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        e.preventDefault();
        if (e.shiftKey) {
          // Jump to previous / next bar
          const nextMi = Math.max(0, Math.min(score.measures.length - 1, selectedNote.mi + (e.key === 'ArrowRight' ? 1 : -1)));
          selectedNote = { mi: nextMi, ni: 0 };
        } else {
          // Step to previous / next note across barlines
          const dir = e.key === 'ArrowRight' ? 1 : -1;
          let { mi, ni } = selectedNote;
          ni += dir;
          if (ni < 0) {
            if (mi > 0) { mi -= 1; ni = score.measures[mi].notes.length - 1; }
            else { ni = 0; }
          } else if (ni >= score.measures[mi].notes.length) {
            if (mi < score.measures.length - 1) { mi += 1; ni = 0; }
            else { ni = score.measures[mi].notes.length - 1; }
          }
          selectedNote = { mi, ni };
        }
        viewBarIdx = selectedNote.mi;
        document.querySelectorAll('.note-box.is-selected').forEach(el => el.classList.remove('is-selected'));
        const targetBox = document.getElementById(`nb-${selectedNote.mi}-${selectedNote.ni}`);
        if (targetBox) {
          targetBox.classList.add('is-selected');
          targetBox.scrollIntoView({ block: 'center', behavior: 'smooth' });
        }
        const targetNote = score.measures[selectedNote.mi]?.notes[selectedNote.ni];
        if (targetNote && !targetNote.isRest && targetNote.midi !== null) {
          playTone(targetNote.midi, 0, 0.18);
        }
        drawWave();
        return;
      }
      if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
        e.preventDefault();
        pushUndo();
        const delta = (e.key === 'ArrowUp' ? 1 : -1) * (e.shiftKey ? 12 : 1);
        if (n.isRest) { n.isRest = false; n.midi = 65; }
        else n.midi = Math.max(36, Math.min(96, (n.midi ?? 60) + delta));
        n.pitchLabel = midiToLabel(n.midi);
        playTone(n.midi, 0, 0.2);
        render();
      } else if (e.key === '[' || e.key === '-') {
        e.preventDefault();
        pushUndo();
        n.durationBeats = Math.max(0.25, Math.round(((n.durationBeats || 0.25) - 0.25) * 4) / 4);
        render();
      } else if (e.key === ']' || e.key === '=') {
        e.preventDefault();
        pushUndo();
        n.durationBeats = Math.min(8, Math.round(((n.durationBeats || 0.25) + 0.25) * 4) / 4);
        render();
      } else if (key === 's' && (n.durationBeats || 0.25) >= 0.5) {
        e.preventDefault();
        pushUndo();
        const half = Math.max(0.25, Math.round(((n.durationBeats || 0.5) / 2) * 4) / 4);
        const rem = Math.max(0.25, Math.round(((n.durationBeats || 0.5) - half) * 4) / 4);
        n.durationBeats = half;
        m.notes.splice(ni + 1, 0, { isRest: n.isRest, midi: n.midi, pitchLabel: n.pitchLabel, lyric: '', durationBeats: rem });
        render();
      } else if (key === 'm' && ni < m.notes.length - 1) {
        e.preventDefault();
        pushUndo();
        const nxt = m.notes[ni + 1];
        n.durationBeats = Math.min(8, Math.round(((n.durationBeats || 0.25) + (nxt.durationBeats || 0.25)) * 4) / 4);
        if (!n.lyric && nxt.lyric) n.lyric = nxt.lyric;
        m.notes.splice(ni + 1, 1);
        render();
      } else if (key === 't' && !n.isRest && !(selectedNote.mi === 0 && ni === 0)) {
        e.preventDefault();
        pushUndo();
        n.tieFromPrev = !n.tieFromPrev;
        if (n.tieFromPrev) {
          const prev = ni > 0 ? m.notes[ni - 1] : (selectedNote.mi > 0 ? score.measures[selectedNote.mi - 1].notes.slice(-1)[0] : null);
          if (prev && !prev.isRest && prev.midi !== null) { n.midi = prev.midi; n.pitchLabel = prev.pitchLabel; }
        }
        render();
      } else if (key === 'r') {
        e.preventDefault();
        pushUndo();
        n.isRest = !n.isRest;
        if (n.isRest) { n.midi = null; n.pitchLabel = 'REST'; n.lyric = ''; }
        else { n.midi = 65; n.pitchLabel = midiToLabel(65); }
        render();
      } else if ((e.key === 'Delete' || e.key === 'Backspace') && m.notes.length > 1) {
        e.preventDefault();
        pushUndo();
        m.notes.splice(ni, 1);
        selectedNote.ni = Math.max(0, ni - 1);
        render();
      }
    });
    document.getElementById('chordToggleBtn').addEventListener('click', (e) => {
      chordsEnabled = !chordsEnabled;
      e.target.classList.toggle('active', chordsEnabled);
    });
    document.getElementById('saveBtn').addEventListener('click', saveScore);
    document.getElementById('pdfBtn').addEventListener('click', async () => {
      if (!(await saveScore())) return;
      setStatus('正在用 MuseScore 匯出 PDF...');
      const resp = await fetch('/api/export-pdf', { method: 'POST' });
      const res = await resp.json();
      setStatus(resp.ok ? `已匯出 PDF：${res.pdf}` : (res.error || 'PDF 匯出失敗'), !resp.ok);
    });
    document.getElementById('msBtn').addEventListener('click', async () => {
      if (!(await saveScore())) return;
      const resp = await fetch('/api/open-musescore', { method: 'POST' });
      const res = await resp.json();
      setStatus(resp.ok ? '已於 MuseScore 開啟' : (res.error || '無法開啟 MuseScore'), !resp.ok);
    });

    document.querySelectorAll('#trackGroup button').forEach(btn => {
      btn.addEventListener('click', () => {
        activeTrack = btn.dataset.track;
        document.querySelectorAll('#trackGroup button').forEach(b => b.classList.toggle('active', b.dataset.track === activeTrack));
        if (hasAudio) {
          player.src = `/audio/${activeTrack}`;
          loadPeaks(activeTrack);
        }
      });
    });

    (async () => {
      const resp = await fetch('/api/score');
      score = await resp.json();
      candidatesMap = score.candidates || {};
      hasAudio = Boolean(score.hasAudio);
      if (hasAudio) {
        player.src = `/audio/${activeTrack}`;
        loadPeaks(activeTrack);
      }
      render();
    })();
  </script>
</body>
</html>
"""


def _format_harmony(h_el: ET.Element) -> str:
    step = (h_el.findtext("root/root-step") or "").strip()
    alt = int(float(h_el.findtext("root/root-alter") or "0"))
    kind = (h_el.findtext("kind") or "major").strip()
    alt_s = "#" if alt > 0 else "b" if alt < 0 else ""
    suffix = "m" if kind == "minor" else "m7" if kind == "minor-seventh" else "maj7" if kind == "major-seventh" else "7" if kind == "dominant" else ""
    return f"{step}{alt_s}{suffix}"


def _build_harmony(tok: str, offset_divs: int) -> ET.Element | None:
    m = re.match(r"^([A-G])([#b]?)(m|m7|maj7|7)?$", tok.strip())
    if not m:
        return None
    step, alt_s, ext = m.groups()
    h = ET.Element("harmony")
    root = ET.SubElement(h, "root")
    ET.SubElement(root, "root-step").text = step
    if alt_s == "#":
        ET.SubElement(root, "root-alter").text = "1"
    elif alt_s == "b":
        ET.SubElement(root, "root-alter").text = "-1"
    kind_map = {None: "major", "m": "minor", "m7": "minor-seventh", "maj7": "major-seventh", "7": "dominant"}
    ET.SubElement(h, "kind").text = kind_map.get(ext, "major")
    if offset_divs > 0:
        ET.SubElement(h, "offset").text = str(offset_divs)
    return h


def parse_musicxml(xml_path: Path, audio_offset: float, has_audio: bool) -> dict:
    tree = ET.parse(xml_path)
    root = tree.getroot()
    title = (root.findtext("work/work-title") or xml_path.stem).strip()
    tempo_el = root.find(".//sound[@tempo]")
    bpm = float(tempo_el.get("tempo")) if tempo_el is not None and tempo_el.get("tempo") else 120.0
    part = root.find(".//part")
    measures_out = []
    divisions = 4
    beats = 4
    key_fifths = 0
    if part is not None:
        for m_idx, m_el in enumerate(part.findall("measure")):
            dt = m_el.findtext("attributes/divisions")
            if dt:
                divisions = max(1, int(float(dt)))
            bt = m_el.findtext("attributes/time/beats")
            if bt:
                beats = max(1, int(float(bt)))
            kf = m_el.findtext("attributes/key/fifths")
            if kf is not None:
                key_fifths = int(float(kf))
            harms = sorted(m_el.findall("harmony"), key=lambda h: float(h.findtext("offset") or "0"))
            chords = " ".join(_format_harmony(h) for h in harms)
            notes = []
            for n_el in m_el.findall("note"):
                dur_divs = float(n_el.findtext("duration") or "1")
                dur_beats = max(0.25, round((dur_divs / divisions) * 4) / 4)
                if n_el.find("rest") is not None:
                    notes.append({"isRest": True, "midi": None, "pitchLabel": "REST", "lyric": "", "durationBeats": dur_beats})
                else:
                    step = (n_el.findtext("pitch/step") or "C").strip()
                    alt = int(float(n_el.findtext("pitch/alter") or "0"))
                    octv = int(float(n_el.findtext("pitch/octave") or "4"))
                    alt_s = "#" if alt > 0 else "b" if alt < 0 else ""
                    midi = (octv + 1) * 12 + STEP_TO_SEMI.get(step, 0) + alt
                    lyric = (n_el.findtext("lyric/text") or "").strip()
                    tie_types = {t.get("type") for t in n_el.findall("tie")}
                    tie_from_prev = "stop" in tie_types
                    notes.append({"isRest": False, "midi": midi, "pitchLabel": f"{step}{alt_s}{octv}", "lyric": lyric, "durationBeats": dur_beats, "tieFromPrev": tie_from_prev})
            measures_out.append({
                "number": int(m_el.get("number") or m_idx + 1),
                "beats": beats,
                "chords": chords,
                "notes": notes,
            })
    return {
        "fileName": xml_path.name,
        "title": title,
        "bpm": bpm,
        "keyFifths": key_fifths,
        "audioOffsetSec": audio_offset,
        "hasAudio": has_audio,
        "measures": measures_out,
    }


def save_musicxml(xml_path: Path, data: dict) -> None:
    divisions = 4
    score = ET.Element("score-partwise", {"version": "4.0"})
    work = ET.SubElement(score, "work")
    ET.SubElement(work, "work-title").text = str(data.get("title") or xml_path.stem)
    ident = ET.SubElement(score, "identification")
    enc = ET.SubElement(ident, "encoding")
    ET.SubElement(enc, "software").text = "listening-score-editor"

    pl = ET.SubElement(score, "part-list")
    sp = ET.SubElement(pl, "score-part", {"id": "P1"})
    ET.SubElement(sp, "part-name").text = "主唱旋律 (Voice)"

    part = ET.SubElement(score, "part", {"id": "P1"})
    key_fifths = int(data.get("keyFifths") or 0)
    bpm = int(round(float(data.get("bpm") or 120)))

    # Flatten (m_idx, n_idx, note_dict) so cross-bar ties work cleanly
    measures_data = data.get("measures") or []
    flat_notes = [
        (mi, ni, n)
        for mi, m in enumerate(measures_data)
        for ni, n in enumerate(m.get("notes") or [])
    ]
    tie_starts: set[tuple[int, int]] = set()
    tie_stops: set[tuple[int, int]] = set()
    for idx, (mi, ni, n) in enumerate(flat_notes):
        if n.get("tieFromPrev") and not n.get("isRest") and idx > 0:
            pmi, pni, pn = flat_notes[idx - 1]
            if not pn.get("isRest"):
                tie_starts.add((pmi, pni))
                tie_stops.add((mi, ni))

    for m_idx, m in enumerate(measures_data):
        m_el = ET.SubElement(part, "measure", {"number": str(m.get("number") or m_idx + 1)})
        beats = int(m.get("beats") or 4)
        if m_idx == 0:
            ET.SubElement(m_el, "sound", {"tempo": str(bpm)})
            attrs = ET.SubElement(m_el, "attributes")
            ET.SubElement(attrs, "divisions").text = str(divisions)
            k_el = ET.SubElement(attrs, "key")
            ET.SubElement(k_el, "fifths").text = str(key_fifths)
            ET.SubElement(k_el, "mode").text = "major"
            t_el = ET.SubElement(attrs, "time")
            ET.SubElement(t_el, "beats").text = str(beats)
            ET.SubElement(t_el, "beat-type").text = "4"
            clef = ET.SubElement(attrs, "clef", {"number": "1"})
            ET.SubElement(clef, "sign").text = "G"
            ET.SubElement(clef, "line").text = "2"

        c_toks = [t for t in str(m.get("chords") or "").split() if t]
        for ci, tok in enumerate(c_toks):
            off = int(round((ci * (beats / len(c_toks))) * divisions))
            h_el = _build_harmony(tok, off)
            if h_el is not None:
                m_el.append(h_el)

        for n_idx, n in enumerate(m.get("notes") or []):
            n_el = ET.SubElement(m_el, "note")
            p_str = str(n.get("pitchLabel") or "REST").strip().replace("♭", "b").replace("♯", "#")
            is_rest = bool(n.get("isRest")) or p_str.upper() == "REST"
            if is_rest:
                ET.SubElement(n_el, "rest")
            else:
                pm = PITCH_RE.match(p_str[0].upper() + p_str[1:]) if p_str else None
                if not pm:
                    is_rest = True
                    ET.SubElement(n_el, "rest")
                else:
                    step, alt_s, octv = pm.groups()
                    p_el = ET.SubElement(n_el, "pitch")
                    ET.SubElement(p_el, "step").text = step
                    if alt_s == "#":
                        ET.SubElement(p_el, "alter").text = "1"
                    elif alt_s == "b":
                        ET.SubElement(p_el, "alter").text = "-1"
                    ET.SubElement(p_el, "octave").text = octv

            dur_beats = max(0.25, min(8.0, float(n.get("durationBeats") or 0.5)))
            ET.SubElement(n_el, "duration").text = str(max(1, int(round(dur_beats * divisions))))
            t_stop = (m_idx, n_idx) in tie_stops and not is_rest
            t_start = (m_idx, n_idx) in tie_starts and not is_rest
            if t_stop:
                ET.SubElement(n_el, "tie", {"type": "stop"})
            if t_start:
                ET.SubElement(n_el, "tie", {"type": "start"})
            ET.SubElement(n_el, "voice").text = "1"
            ntype, has_dot = min(BEAT_TYPE_MAP, key=lambda x: abs(x[0] - dur_beats))[1:]
            ET.SubElement(n_el, "type").text = ntype
            if has_dot:
                ET.SubElement(n_el, "dot")
            ET.SubElement(n_el, "staff").text = "1"
            if t_stop or t_start:
                notations = ET.SubElement(n_el, "notations")
                if t_stop:
                    ET.SubElement(notations, "tied", {"type": "stop"})
                if t_start:
                    ET.SubElement(notations, "tied", {"type": "start"})

            lyr_txt = str(n.get("lyric") or "").strip()
            if lyr_txt and not is_rest:
                l_el = ET.SubElement(n_el, "lyric", {"number": "1"})
                ET.SubElement(l_el, "syllabic").text = "single"
                ET.SubElement(l_el, "text").text = lyr_txt

    ET.indent(score, space="  ")
    xml_path.write_text("<?xml version='1.0' encoding='utf-8'?>\n" + ET.tostring(score, encoding="unicode") + "\n", encoding="utf-8")


def compute_wav_peaks(wav_path: Path, peaks_per_sec: int = 40) -> dict:
    """Compute lightweight amplitude envelope peaks using Python stdlib `wave`."""
    import array
    import wave

    with wave.open(str(wav_path), "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        n_frames = wf.getnframes()
        duration = n_frames / float(framerate) if framerate else 0.0
        chunk_frames = max(1, int(framerate / peaks_per_sec))
        peaks: list[float] = []
        max_possible = float(1 << (8 * sampwidth - 1)) if sampwidth >= 2 else 128.0
        while True:
            raw = wf.readframes(chunk_frames)
            if not raw:
                break
            if sampwidth == 2:
                samples = array.array("h")
                samples.frombytes(raw)
                peak = max((abs(s) for s in samples[:: max(1, n_channels * 8)]), default=0)
            else:
                peak = max((abs(b - 128) for b in raw[:: max(1, n_channels * 8)]), default=0)
            peaks.append(round(peak / max_possible, 4))
    return {"peaks": peaks, "peaksPerSec": peaks_per_sec, "duration": round(duration, 3)}


def make_handler(xml_path: Path, audio_map: dict[str, Path], audio_offset: float):
    peaks_cache: dict[str, dict] = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _json(self, code: int, payload: dict):
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _serve_wav(self, wav_path: Path):
            size = wav_path.stat().st_size
            ctype = mimetypes.guess_type(str(wav_path))[0] or "audio/wav"
            rng_hdr = self.headers.get("Range")
            if rng_hdr and rng_hdr.startswith("bytes="):
                rng = rng_hdr.split("=", 1)[1].split("-", 1)
                start = int(rng[0]) if rng[0] else 0
                end = min(int(rng[1]) if len(rng) > 1 and rng[1] else size - 1, size - 1)
                length = max(0, end - start + 1)
                self.send_response(206)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.send_header("Content-Length", str(length))
                self.end_headers()
                with wav_path.open("rb") as f:
                    f.seek(start)
                    rem = length
                    while rem > 0:
                        chunk = f.read(min(65536, rem))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        rem -= len(chunk)
            else:
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(size))
                self.end_headers()
                with wav_path.open("rb") as f:
                    while True:
                        chunk = f.read(65536)
                        if not chunk:
                            break
                        self.wfile.write(chunk)

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path in {"/", "/index.html"}:
                raw = HTML_PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            if parsed.path == "/api/score":
                payload = parse_musicxml(xml_path, audio_offset, bool(audio_map))
                cand_path = xml_path.with_suffix(".candidates.json")
                if cand_path.exists():
                    try:
                        payload["candidates"] = json.loads(cand_path.read_text(encoding="utf-8")).get("candidates") or {}
                    except Exception:
                        payload["candidates"] = {}
                self._json(200, payload)
                return
            if parsed.path.startswith("/api/peaks/"):
                track = parsed.path.split("/", 3)[3]
                if track not in peaks_cache:
                    wav = audio_map.get(track)
                    if not wav or not wav.exists():
                        self.send_error(404, "Audio not found")
                        return
                    peaks_cache[track] = compute_wav_peaks(wav)
                self._json(200, peaks_cache[track])
                return
            if parsed.path.startswith("/audio/"):
                track = parsed.path.split("/", 2)[2]
                wav = audio_map.get(track)
                if not wav or not wav.exists():
                    self.send_error(404, "Audio not found")
                    return
                self._serve_wav(wav)
                return
            self.send_error(404, "Not found")

        def do_POST(self):
            if self.path == "/api/save":
                length = int(self.headers.get("Content-Length") or "0")
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                try:
                    save_musicxml(xml_path, data)
                    self._json(200, {"ok": True, "file": xml_path.name})
                except Exception as exc:
                    self._json(400, {"error": str(exc)})
                return
            if self.path == "/api/export-pdf":
                mscore = shutil.which("mscore") or shutil.which("musescore")
                if not mscore:
                    self._json(400, {"error": "找不到 mscore / musescore"})
                    return
                pdf_path = xml_path.with_suffix(".pdf")
                try:
                    subprocess.run([mscore, "-o", str(pdf_path), str(xml_path)], check=True)
                    self._json(200, {"ok": True, "pdf": str(pdf_path)})
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            if self.path == "/api/open-musescore":
                mscore = shutil.which("mscore") or shutil.which("musescore")
                if not mscore:
                    self._json(400, {"error": "找不到 mscore / musescore"})
                    return
                subprocess.Popen([mscore, str(xml_path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._json(200, {"ok": True})
                return
            self.send_error(404, "Not found")

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="Listening Audio-to-Score Editor (with MuseScore PDF export)")
    parser.add_argument("musicxml", type=Path, help="Path to .musicxml file")
    parser.add_argument("--bars-json", type=Path, help="Optional *-bars.json for synced original audio")
    parser.add_argument("--start-bar", type=int, default=13, help="Starting bar offset inside bars.json")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    xml_path = args.musicxml.expanduser().resolve()
    if not xml_path.exists():
        raise SystemExit(f"找不到樂譜：{xml_path}")

    audio_map: dict[str, Path] = {}
    audio_offset = 0.0
    if args.bars_json and args.bars_json.exists():
        bd = json.loads(args.bars_json.read_text(encoding="utf-8"))
        for k, rel in (bd.get("audio") or {}).items():
            p = (ROOT_DIR / rel).resolve()
            if p.exists():
                audio_map[k] = p
        target = next((b for b in bd.get("bars") or [] if b["bar"] == args.start_bar), None)
        if target:
            audio_offset = float(target["start"])

    url = f"http://127.0.0.1:{args.port}/"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(xml_path, audio_map, audio_offset))
    except OSError as exc:
        if exc.errno == 98:
            print(f"🎼 Listening 音訊轉譜編輯器已在執行中：{url}")
            if not args.no_browser:
                webbrowser.open(url)
            return 0
        raise
    print(f"🎼 Listening 音訊轉譜編輯器已啟動：{url}")
    print(f"   樂譜：{xml_path.name}")
    if audio_map:
        print(f"   同步音訊：{', '.join(audio_map.keys())} (起點 {audio_offset:.2f}s)")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已關閉。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
