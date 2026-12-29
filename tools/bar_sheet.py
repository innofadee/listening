#!/usr/bin/env python3
"""
Localhost (127.0.0.1) Bar-by-Bar Chord & Lyrics Aligner GUI for Listening.
Play real audio (Mix / Vocals / Accompaniment) per bar, edit chords and lyrics,
shift lines up/down, and save both `.json` (exact timecodes) and `.md` (readable sheet).
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent

HTML_PAGE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Listening 小節和弦與歌詞對齊工具</title>
  <style>
    :root {
      --bg: #0f1219;
      --card: #171b26;
      --card-2: #1f2535;
      --border: rgba(255,255,255,0.10);
      --text: #eef2f9;
      --muted: #93a0b8;
      --accent: #60a5fa;
      --green: #34d399;
      --amber: #fbbf24;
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
      z-index: 20;
      background: rgba(15, 18, 25, 0.94);
      backdrop-filter: blur(10px);
      border-bottom: 1px solid var(--border);
      padding: 12px 18px;
      display: flex;
      flex-wrap: wrap;
      gap: 10px 14px;
      align-items: center;
      justify-content: space-between;
    }
    .title { font-weight: 800; font-size: 1rem; }
    .sub { color: var(--muted); font-size: 0.78rem; }
    .controls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
    button, select, input {
      background: var(--card-2);
      border: 1px solid var(--border);
      color: var(--text);
      border-radius: 8px;
      padding: 6px 10px;
      font-size: 0.88rem;
      font-family: inherit;
    }
    button { cursor: pointer; font-weight: 600; }
    button:hover { border-color: var(--accent); }
    button.primary { background: var(--accent); color: #09111f; border-color: var(--accent); }
    button.save { background: var(--green); color: #062118; border-color: var(--green); }
    button.active { background: #2d4468; border-color: var(--accent); color: #dbeafe; }
    .seg { display: inline-flex; gap: 4px; }
    .field { display: inline-flex; align-items: center; gap: 5px; font-size: 0.82rem; color: var(--muted); }
    .field input { width: 72px; padding: 4px 7px; }
    main { max-width: 1120px; margin: 0 auto; padding: 14px 16px 40px; }
    .hint {
      font-size: 0.8rem;
      color: var(--muted);
      margin-bottom: 10px;
      display: flex;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 8px;
    }
    table { width: 100%; border-collapse: separate; border-spacing: 0 6px; }
    tr.bar-row {
      background: var(--card);
      transition: background 0.12s;
    }
    tr.bar-row.focused { outline: 1px solid var(--accent); background: #1d2638; }
    tr.bar-row.playing { outline: 1.5px solid var(--green); background: #152b27; }
    td { padding: 7px 8px; vertical-align: middle; }
    td:first-child { border-radius: 10px 0 0 10px; width: 74px; white-space: nowrap; }
    td:last-child { border-radius: 0 10px 10px 0; width: 92px; white-space: nowrap; text-align: right; }
    .bar-num { font-weight: 800; font-size: 0.88rem; }
    .bar-time { font-size: 0.7rem; color: var(--muted); display: block; }
    .play-col { width: 76px; white-space: nowrap; }
    .play-col button { padding: 5px 8px; font-size: 0.8rem; }
    .rms-col { width: 64px; }
    .rms-bg { width: 52px; height: 6px; background: rgba(255,255,255,0.08); border-radius: 99px; overflow: hidden; }
    .rms-fill { height: 100%; background: var(--amber); border-radius: 99px; }
    input.chord-in { width: 112px; font-weight: 700; color: #fde68a; }
    input.lyric-in { width: 100%; font-size: 0.94rem; padding: 5px 8px; }
    .meter-btn {
      padding: 2px 6px;
      font-size: 0.72rem;
      margin-left: 4px;
      color: var(--muted);
    }
    .meter-btn.is-half {
      background: rgba(251, 191, 36, 0.22);
      border-color: var(--amber);
      color: #fde68a;
    }
    .shift-btn { padding: 4px 7px; font-size: 0.78rem; color: var(--muted); }
    tr.section-row td {
      background: rgba(96, 165, 250, 0.10);
      border-top: 1px solid rgba(96, 165, 250, 0.30);
      border-bottom: 1px solid rgba(96, 165, 250, 0.18);
      padding: 6px 12px;
      font-size: 0.84rem;
      border-radius: 8px;
    }
    .sec-wrap {
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 8px;
    }
    .sec-name { font-weight: 800; color: #bfdbfe; }
    .sec-meta { color: var(--muted); font-size: 0.76rem; margin-left: 8px; }
    .sec-rep {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-size: 0.76rem;
      color: #fde68a;
      background: rgba(251, 191, 36, 0.12);
      border: 1px solid rgba(251, 191, 36, 0.35);
      border-radius: 999px;
      padding: 2px 9px;
    }
    .sec-copy-btn {
      padding: 2px 8px;
      font-size: 0.74rem;
      border-radius: 999px;
      border-color: rgba(251, 191, 36, 0.45);
      color: #fef3c7;
      background: rgba(251, 191, 36, 0.18);
    }
    #status { font-size: 0.82rem; color: var(--green); font-weight: 600; }
    .wave-wrap {
      position: sticky;
      top: 60px;
      z-index: 15;
      background: rgba(15, 18, 25, 0.96);
      border-bottom: 1px solid var(--border);
      padding: 8px 18px 10px;
    }
    #waveCanvas {
      width: 100%;
      height: 112px;
      display: block;
      border-radius: 10px;
      background: #121622;
      border: 1px solid var(--border);
      cursor: pointer;
    }
    .wave-legend {
      display: flex;
      justify-content: space-between;
      font-size: 0.75rem;
      color: var(--muted);
      margin-top: 4px;
    }
  </style>
</head>
<body>
  <header>
    <div>
      <div class="title" id="songTitle">Listening 小節對齊工具</div>
      <div class="sub" id="songMeta">載入中...</div>
    </div>
    <div class="controls">
      <div class="seg" id="trackBtns">
        <button data-track="mix" class="active">原曲 Mix</button>
        <button data-track="vocals">人聲 Vocals</button>
        <button data-track="accompaniment">伴奏 Inst</button>
      </div>
      <button id="loopBtn" title="循環播放目前小節">🔁 單小節循環</button>
      <button id="clickBtn" title="疊加 1-2-3-4 拍子機音效">🔔 拍子機</button>
      <button id="stopBtn">■ 停止</button>
      <label class="field">BPM <input id="bpmIn" type="number" step="0.05" min="40" max="240" /></label>
      <button id="beatBackBtn" title="小節線往前移 1 拍">◀ −1拍</button>
      <button id="beatFwdBtn" title="小節線往後移 1 拍">+1拍 ▶</button>
      <label class="field">偏移(s) <input id="offsetIn" type="number" step="0.02" /></label>
      <button class="save" id="saveBtn">💾 儲存 (.json + .md)</button>
    </div>
  </header>

  <div class="wave-wrap">
    <canvas id="waveCanvas" height="112"></canvas>
    <div class="wave-legend">
      <span id="waveInfo">波形載入中...（點擊波形可直接跳轉播放）</span>
      <span>粗藍線＝小節第 1 拍 · 細灰線＝第 2/3/4 拍 · 綠線＝播放位置</span>
    </div>
  </div>

  <main>
    <div class="hint">
      <span>快捷鍵：<code>點歌詞格</code> 直接試聽該小節 · <code>Tab / Shift+Tab</code> 跳下/上一格並自動播音 · <code>Space</code> 播/停 · <code>Alt+↑/↓</code> 或 <code>↑/↓</code> 移反白字或整行</span>
      <span id="status"></span>
    </div>
    <table>
      <tbody id="rows"></tbody>
    </table>
  </main>

  <audio id="player" preload="auto"></audio>

  <script>
    let state = null;
    let peaksData = { peaks: [], peaksPerSec: 40, duration: 0 };
    let activeTrack = 'mix';
    let loopBar = false;
    let clickOn = false;
    let lastClickBeat = -1;
    let audioCtx = null;
    let focusedIdx = 0;
    let playingIdx = -1;
    let stopAt = null;
    let continuous = false;
    const player = document.getElementById('player');
    const statusEl = document.getElementById('status');
    const waveCanvas = document.getElementById('waveCanvas');
    const waveCtx = waveCanvas.getContext('2d');
    const WINDOW_SEC = 16;

    async function loadPeaks(track) {
      const resp = await fetch(`/api/peaks/${track}`);
      if (resp.ok) {
        peaksData = await resp.json();
        document.getElementById('waveInfo').textContent = `波形已載入（${track} · ${peaksData.duration.toFixed(1)}s，點擊波形可直接跳轉）`;
        drawWave();
      }
    }

    function drawWave() {
      const rect = waveCanvas.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      const w = Math.max(300, Math.round(rect.width));
      const h = Math.round(rect.height || 112);
      if (waveCanvas.width !== w * dpr || waveCanvas.height !== h * dpr) {
        waveCanvas.width = w * dpr;
        waveCanvas.height = h * dpr;
      }
      waveCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
      waveCtx.clearRect(0, 0, w, h);

      if (!state || !peaksData.peaks.length) return;
      const curTime = !player.paused ? player.currentTime : (state.bars[focusedIdx]?.start || 0);
      const winStart = Math.max(0, Math.min(Math.max(0, peaksData.duration - WINDOW_SEC), curTime - WINDOW_SEC * 0.25));
      const winEnd = winStart + WINDOW_SEC;
      const toX = (t) => ((t - winStart) / WINDOW_SEC) * w;

      // Center line
      waveCtx.strokeStyle = 'rgba(255,255,255,0.08)';
      waveCtx.beginPath();
      waveCtx.moveTo(0, h / 2);
      waveCtx.lineTo(w, h / 2);
      waveCtx.stroke();

      // Highlight focused bar region
      const fb = state.bars[focusedIdx];
      if (fb) {
        const fx0 = Math.max(0, toX(fb.start));
        const fx1 = Math.min(w, toX(fb.end));
        if (fx1 > fx0) {
          waveCtx.fillStyle = 'rgba(96, 165, 250, 0.14)';
          waveCtx.fillRect(fx0, 0, fx1 - fx0, h);
        }
      }

      // Waveform bars
      const pps = peaksData.peaksPerSec || 40;
      const i0 = Math.max(0, Math.floor(winStart * pps));
      const i1 = Math.min(peaksData.peaks.length, Math.ceil(winEnd * pps));
      waveCtx.fillStyle = 'rgba(251, 191, 36, 0.65)';
      for (let i = i0; i < i1; i++) {
        const t = i / pps;
        const x = toX(t);
        const amp = Math.max(0.015, peaksData.peaks[i]) * (h * 0.44);
        waveCtx.fillRect(x, h / 2 - amp, Math.max(1.2, (w / ((i1 - i0) || 1)) * 0.72), amp * 2);
      }

      // Beat & Bar lines (respecting per-bar 4/4 vs 2/4 meter!)
      const spb = 60.0 / (state.bpm || 120);
      state.bars.forEach((b) => {
        if (b.end < winStart || b.start > winEnd) return;
        const nBeats = b.beats || 4;
        for (let bi = 0; bi < nBeats; bi++) {
          const t = b.start + bi * spb;
          const x = toX(t);
          if (x < 0 || x > w) continue;
          const isBar = bi === 0;
          waveCtx.strokeStyle = isBar ? (nBeats === 2 ? '#fbbf24' : '#60a5fa') : 'rgba(255,255,255,0.22)';
          waveCtx.lineWidth = isBar ? 1.8 : 1;
          waveCtx.beginPath();
          waveCtx.moveTo(x, 0);
          waveCtx.lineTo(x, h);
          waveCtx.stroke();
          if (isBar) {
            waveCtx.fillStyle = nBeats === 2 ? '#fde68a' : '#bfdbfe';
            waveCtx.font = 'bold 11px system-ui, sans-serif';
            const tag = nBeats === 2 ? `M${String(b.bar).padStart(2, '0')} (2/4)` : `M${String(b.bar).padStart(2, '0')}`;
            waveCtx.fillText(tag, x + 4, 13);
          }
        }
      });

      // Playhead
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
      if (!state || !peaksData.duration) return;
      const rect = waveCanvas.getBoundingClientRect();
      const frac = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
      const targetTime = (waveCanvas._winStart || 0) + frac * WINDOW_SEC;
      player.currentTime = Math.max(0, Math.min(peaksData.duration, targetTime));
      const found = state.bars.findIndex(b => targetTime >= b.start && targetTime < b.end);
      if (found >= 0) {
        focusedIdx = found;
        highlight();
      }
      drawWave();
    });
    window.addEventListener('resize', drawWave);

    function playClick(isDownbeat) {
      if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      const now = audioCtx.currentTime;
      const osc = audioCtx.createOscillator();
      const gain = audioCtx.createGain();
      osc.type = 'triangle';
      osc.frequency.setValueAtTime(isDownbeat ? 1200 : 800, now);
      gain.gain.setValueAtTime(isDownbeat ? 0.25 : 0.14, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.05);
      osc.connect(gain);
      gain.connect(audioCtx.destination);
      osc.start(now);
      osc.stop(now + 0.055);
    }

    function setStatus(msg, isErr = false) {
      statusEl.textContent = msg;
      statusEl.style.color = isErr ? '#f87171' : '#34d399';
    }

    function recomputeTimes() {
      const bpm = parseFloat(document.getElementById('bpmIn').value) || state.bpm || 120;
      const offset = parseFloat(document.getElementById('offsetIn').value) || 0;
      const spb = 60.0 / bpm;
      state.bpm = bpm;
      state.barOffsetSec = offset;
      let cursor = offset;
      state.bars.forEach((b, i) => {
        const nBeats = b.beats || 4;
        b.start = Math.max(0, Number(cursor.toFixed(3)));
        b.end = Number((b.start + nBeats * spb).toFixed(3));
        cursor = b.end;
        const tEl = document.getElementById(`time-${i}`);
        if (tEl) tEl.textContent = `${b.start.toFixed(1)}s`;
      });
      drawWave();
    }

    function setTrack(track) {
      activeTrack = track;
      document.querySelectorAll('#trackBtns button').forEach(btn => {
        btn.classList.toggle('active', btn.dataset.track === track);
      });
      const prevTime = player.currentTime || 0;
      const wasPlaying = !player.paused;
      player.src = `/audio/${track}`;
      loadPeaks(track);
      player.addEventListener('loadedmetadata', () => {
        player.currentTime = prevTime;
        if (wasPlaying) player.play();
      }, { once: true });
    }

    function highlight() {
      document.querySelectorAll('tr.bar-row').forEach((tr, i) => {
        tr.classList.toggle('focused', i === focusedIdx);
        tr.classList.toggle('playing', i === playingIdx);
      });
      drawWave();
    }

    function playBar(idx, cont = false) {
      if (!state || idx < 0 || idx >= state.bars.length) return;
      focusedIdx = idx;
      playingIdx = idx;
      continuous = cont;
      const b = state.bars[idx];
      stopAt = cont ? null : b.end;
      player.currentTime = b.start;
      player.play();
      highlight();
    }

    function stopAudio() {
      player.pause();
      playingIdx = -1;
      stopAt = null;
      continuous = false;
      lastClickBeat = -1;
      highlight();
    }

    player.addEventListener('timeupdate', () => {
      drawWave();
      if (playingIdx < 0 || !state) return;
      const cur = player.currentTime;
      if (clickOn && cur >= (state.barOffsetSec || 0)) {
        const spb = 60.0 / (state.bpm || 120);
        const beatIdx = Math.floor((cur - (state.barOffsetSec || 0)) / spb);
        if (beatIdx !== lastClickBeat && beatIdx >= 0) {
          lastClickBeat = beatIdx;
          playClick(beatIdx % 4 === 0);
        }
      }
      if (continuous) {
        const found = state.bars.findIndex(b => cur >= b.start && cur < b.end);
        if (found >= 0 && found !== playingIdx) {
          playingIdx = found;
          focusedIdx = found;
          highlight();
          const row = document.getElementById(`row-${found}`);
          if (row) row.scrollIntoView({ block: 'center', behavior: 'smooth' });
        }
      } else if (stopAt !== null && cur >= stopAt) {
        if (loopBar) {
          player.currentTime = state.bars[playingIdx].start;
        } else {
          stopAudio();
        }
      }
    });

    function joinLyricParts(a, b) {
      const sa = (a || '').trim();
      const sb = (b || '').trim();
      if (!sa) return sb;
      if (!sb) return sa;
      // Avoid inserting awkward spaces between two CJK characters
      const cjkEnd = /[\\u4e00-\\u9fff]$/.test(sa);
      const cjkStart = /^[\\u4e00-\\u9fff]/.test(sb);
      return (cjkEnd && cjkStart) ? `${sa}${sb}` : `${sa} ${sb}`;
    }

    function shiftLyric(idx, dir, focusInput = false) {
      const n = state.bars.length;
      const srcEl = document.getElementById(`lyric-${idx}`);
      // If text is highlighted inside this bar's lyric input, move ONLY that selection
      if (srcEl && typeof srcEl.selectionStart === 'number' && srcEl.selectionStart < srcEl.selectionEnd) {
        const s0 = srcEl.selectionStart;
        const s1 = srcEl.selectionEnd;
        const full = srcEl.value || '';
        const selected = full.slice(s0, s1);
        const targetIdx = idx + dir;
        if (targetIdx < 0 || targetIdx >= n || !selected.trim()) return;

        const remain = (full.slice(0, s0) + full.slice(s1)).replace(/\\s{2,}/g, ' ').trim();
        state.bars[idx].lyric = remain;
        srcEl.value = remain;

        const dstBar = state.bars[targetIdx];
        const nextTxt = dir < 0
          ? joinLyricParts(dstBar.lyric, selected)
          : joinLyricParts(selected, dstBar.lyric);
        dstBar.lyric = nextTxt;
        const dstEl = document.getElementById(`lyric-${targetIdx}`);
        if (dstEl) dstEl.value = nextTxt;

        setStatus(`已將「${selected.trim()}」移至 M${String(dstBar.bar).padStart(3, '0')}`);
        focusedIdx = targetIdx;
        highlight();
        if (focusInput && dstEl) {
          dstEl.focus();
          const pos = dir < 0 ? nextTxt.length : selected.trim().length;
          dstEl.setSelectionRange(pos, pos);
        }
        return;
      }

      if (dir < 0) {
        // Ripple PULL UP: pull idx and all following lines up by 1 bar
        if (idx <= 0) return;
        const first = (state.bars[idx].lyric || '').trim();
        const prev = (state.bars[idx - 1].lyric || '').trim();
        state.bars[idx - 1].lyric = prev && first ? `${prev} ${first}` : (prev || first);
        for (let i = idx; i < n - 1; i++) {
          state.bars[i].lyric = state.bars[i + 1].lyric || '';
        }
        state.bars[n - 1].lyric = '';
        for (let i = idx - 1; i < n; i++) {
          const el = document.getElementById(`lyric-${i}`);
          if (el) el.value = state.bars[i].lyric;
        }
        focusedIdx = idx - 1;
      } else {
        // Ripple PUSH DOWN: push idx and all following lines down by 1 bar
        if (idx >= n - 1) return;
        const last = (state.bars[n - 1].lyric || '').trim();
        for (let i = n - 1; i > idx; i--) {
          state.bars[i].lyric = state.bars[i - 1].lyric || '';
        }
        if (last) {
          const prev = (state.bars[n - 1].lyric || '').trim();
          state.bars[n - 1].lyric = prev ? `${prev} ${last}` : last;
        }
        state.bars[idx].lyric = '';
        for (let i = idx; i < n; i++) {
          const el = document.getElementById(`lyric-${i}`);
          if (el) el.value = state.bars[i].lyric;
        }
        focusedIdx = idx + 1;
      }
      highlight();
      const targetRow = document.getElementById(`row-${focusedIdx}`);
      if (targetRow) targetRow.scrollIntoView({ block: 'center', behavior: 'smooth' });
      if (focusInput) {
        const dstIn = document.getElementById(`lyric-${focusedIdx}`);
        if (dstIn) dstIn.focus();
      }
    }

    function render() {
      document.getElementById('songTitle').textContent = state.title || 'Listening 小節對齊工具';
      document.getElementById('songMeta').textContent = `調號：${state.key || '-'} · 共 ${state.bars.length} 小節`;
      document.getElementById('bpmIn').value = state.bpm;
      document.getElementById('offsetIn').value = state.barOffsetSec || 0;

      const tbody = document.getElementById('rows');
      tbody.innerHTML = '';
      const maxRms = Math.max(0.05, ...state.bars.map(b => b.vocalRms || 0));
      const sectionByStartBar = new Map();
      (state.sections || []).forEach(sec => {
        sectionByStartBar.set(Number(sec.startBar), sec);
      });

      function countLyricsInRange(srcStartBar, srcEndBar) {
        const barIdxByNum = new Map();
        state.bars.forEach((bb, bi) => barIdxByNum.set(Number(bb.bar), bi));
        let cnt = 0;
        for (let sb = srcStartBar; sb <= srcEndBar; sb++) {
          const si = barIdxByNum.get(sb);
          if (si !== undefined && (state.bars[si].lyric || '').trim()) cnt++;
        }
        return cnt;
      }

      function copyLyricsRange(srcStartBar, srcEndBar, dstStartBar) {
        const barIdxByNum = new Map();
        state.bars.forEach((bb, bi) => barIdxByNum.set(Number(bb.bar), bi));
        const available = countLyricsInRange(srcStartBar, srcEndBar);
        if (available === 0) {
          setStatus(`來源 M${String(srcStartBar).padStart(3,'0')}–M${String(srcEndBar).padStart(3,'0')} 目前沒有歌詞，未覆蓋現有內容`, true);
          return;
        }
        let copied = 0;
        for (let sb = srcStartBar; sb <= srcEndBar; sb++) {
          const off = sb - srcStartBar;
          const si = barIdxByNum.get(sb);
          const di = barIdxByNum.get(dstStartBar + off);
          if (si === undefined || di === undefined) continue;
          const txt = state.bars[si].lyric || '';
          if (!txt.trim()) continue;
          copied++;
          state.bars[di].lyric = txt;
          const el = document.getElementById(`lyric-${di}`);
          if (el) el.value = txt;
        }
        setStatus(`已從 M${String(srcStartBar).padStart(3,'0')}–M${String(srcEndBar).padStart(3,'0')} 複製 ${copied} 行歌詞到 M${String(dstStartBar).padStart(3,'0')}`);
      }

      state.bars.forEach((b, i) => {
        const sec = sectionByStartBar.get(Number(b.bar));
        if (sec) {
          const sr = document.createElement('tr');
          sr.className = 'section-row';
          const std = document.createElement('td');
          std.colSpan = 6;
          const wrap = document.createElement('div');
          wrap.className = 'sec-wrap';
          const left = document.createElement('div');
          left.innerHTML = `<span class="sec-name">${sec.name}</span><span class="sec-meta">M${String(sec.startBar).padStart(3,'0')}–M${String(sec.endBar).padStart(3,'0')} · 群組 ${sec.group || '-'} (×${sec.repeatCount || 1})</span>`;
          wrap.appendChild(left);
          if (sec.repeatOf) {
            const rep = sec.repeatOf;
            const avail = countLyricsInRange(rep.srcStartBar, rep.srcEndBar);
            const right = document.createElement('div');
            right.className = 'sec-rep';
            const txt = document.createElement('span');
            txt.textContent = `🔁 同 M${String(rep.srcStartBar).padStart(3,'0')}–M${String(rep.srcEndBar).padStart(3,'0')} (${Math.round((rep.similarity || 0) * 100)}%)`;
            const cBtn = document.createElement('button');
            cBtn.className = 'sec-copy-btn';
            cBtn.textContent = avail > 0 ? `📋 複製 ${avail} 行歌詞` : '來源尚無歌詞';
            cBtn.title = avail > 0
              ? '一鍵把前面重複段落的歌詞複製到此段（不會覆蓋空白）'
              : '來源段落目前是空的，無法複製';
            if (avail === 0) cBtn.style.opacity = '0.55';
            cBtn.addEventListener('click', (e) => {
              e.stopPropagation();
              copyLyricsRange(rep.srcStartBar, rep.srcEndBar, sec.startBar);
            });
            right.append(txt, cBtn);
            wrap.appendChild(right);
          }
          std.appendChild(wrap);
          sr.appendChild(std);
          tbody.appendChild(sr);
        }

        const tr = document.createElement('tr');
        tr.className = 'bar-row';
        tr.id = `row-${i}`;
        tr.addEventListener('click', () => { focusedIdx = i; highlight(); });

        const tdNum = document.createElement('td');
        const nBeats = b.beats || 4;
        tdNum.innerHTML = `<span class="bar-num">M${String(b.bar).padStart(3, '0')}</span>`;
        const mBtn = document.createElement('button');
        mBtn.className = `meter-btn ${nBeats === 2 ? 'is-half' : ''}`;
        mBtn.textContent = `${nBeats}/4`;
        mBtn.title = '切換此小節拍號（4/4 ↔ 2/4）';
        mBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          b.beats = (b.beats || 4) === 4 ? 2 : 4;
          mBtn.textContent = `${b.beats}/4`;
          mBtn.classList.toggle('is-half', b.beats === 2);
          recomputeTimes();
          setStatus(`M${String(b.bar).padStart(3, '0')} 已切換為 ${b.beats}/4`);
        });
        const tSpan = document.createElement('span');
        tSpan.className = 'bar-time';
        tSpan.id = `time-${i}`;
        tSpan.textContent = `${b.start.toFixed(1)}s`;
        tdNum.append(mBtn, tSpan);

        const tdPlay = document.createElement('td');
        tdPlay.className = 'play-col';
        const pBtn = document.createElement('button');
        pBtn.textContent = '▶';
        pBtn.title = '播放此小節';
        pBtn.addEventListener('click', (e) => { e.stopPropagation(); playBar(i, false); });
        const cBtn = document.createElement('button');
        cBtn.textContent = '⇥';
        cBtn.title = '從此小節連續播放';
        cBtn.addEventListener('click', (e) => { e.stopPropagation(); playBar(i, true); });
        tdPlay.append(pBtn, ' ', cBtn);

        const tdRms = document.createElement('td');
        tdRms.className = 'rms-col';
        const pct = Math.min(100, Math.round(((b.vocalRms || 0) / maxRms) * 100));
        tdRms.innerHTML = `<div class="rms-bg" title="人聲能量"><div class="rms-fill" style="width:${pct}%"></div></div>`;

        const tdChord = document.createElement('td');
        const cIn = document.createElement('input');
        cIn.className = 'chord-in';
        cIn.value = b.chord || '';
        cIn.placeholder = '和弦';
        cIn.addEventListener('input', () => { b.chord = cIn.value; });
        tdChord.appendChild(cIn);

        const tdLyric = document.createElement('td');
        const lIn = document.createElement('input');
        lIn.className = 'lyric-in';
        lIn.id = `lyric-${i}`;
        lIn.value = b.lyric || '';
        lIn.placeholder = '（此小節歌詞）';
        lIn.addEventListener('input', () => { b.lyric = lIn.value; });
        lIn.addEventListener('click', (e) => {
          e.stopPropagation();
          focusedIdx = i;
          playBar(i, false);
        });
        lIn.addEventListener('keydown', (e) => {
          if (e.key === 'Tab') {
            e.preventDefault();
            const nextIdx = e.shiftKey ? Math.max(0, i - 1) : Math.min(state.bars.length - 1, i + 1);
            focusedIdx = nextIdx;
            const nextRow = document.getElementById(`row-${nextIdx}`);
            if (nextRow) nextRow.scrollIntoView({ block: 'center', behavior: 'smooth' });
            const nextIn = document.getElementById(`lyric-${nextIdx}`);
            if (nextIn) nextIn.focus();
            playBar(nextIdx, false);
          } else if (e.altKey && e.key === 'ArrowUp') {
            e.preventDefault();
            shiftLyric(i, -1, true);
          } else if (e.altKey && e.key === 'ArrowDown') {
            e.preventDefault();
            shiftLyric(i, 1, true);
          }
        });
        tdLyric.appendChild(lIn);

        const tdOps = document.createElement('td');
        const upBtn = document.createElement('button');
        upBtn.className = 'shift-btn';
        upBtn.textContent = '↑';
        upBtn.title = '有反白文字＝只把反白字移到上一小節；未反白＝整行連同後續上拉';
        upBtn.addEventListener('mousedown', (e) => { e.preventDefault(); });
        upBtn.addEventListener('click', (e) => { e.stopPropagation(); shiftLyric(i, -1); });
        const dnBtn = document.createElement('button');
        dnBtn.className = 'shift-btn';
        dnBtn.textContent = '↓';
        dnBtn.title = '有反白文字＝只把反白字移到下一小節；未反白＝整行連同後續下推';
        dnBtn.addEventListener('mousedown', (e) => { e.preventDefault(); });
        dnBtn.addEventListener('click', (e) => { e.stopPropagation(); shiftLyric(i, 1); });
        tdOps.append(upBtn, ' ', dnBtn);

        tr.append(tdNum, tdPlay, tdRms, tdChord, tdLyric, tdOps);
        tbody.appendChild(tr);
      });
      highlight();
    }

    async function saveAll() {
      recomputeTimes();
      const resp = await fetch('/api/save', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(state),
      });
      const res = await resp.json();
      if (resp.ok) {
        setStatus(`已儲存 (${new Date().toLocaleTimeString()})`);
      } else {
        setStatus(res.error || '儲存失敗', true);
      }
    }

    document.querySelectorAll('#trackBtns button').forEach(btn => {
      btn.addEventListener('click', () => setTrack(btn.dataset.track));
    });
    document.getElementById('loopBtn').addEventListener('click', (e) => {
      loopBar = !loopBar;
      e.target.classList.toggle('active', loopBar);
    });
    document.getElementById('clickBtn').addEventListener('click', (e) => {
      clickOn = !clickOn;
      lastClickBeat = -1;
      e.target.classList.toggle('active', clickOn);
    });
    function nudgeBeats(delta) {
      const spb = 60.0 / (parseFloat(document.getElementById('bpmIn').value) || state.bpm || 120);
      const curOff = parseFloat(document.getElementById('offsetIn').value) || 0;
      const nextOff = Math.max(0, Number((curOff + delta * spb).toFixed(3)));
      document.getElementById('offsetIn').value = nextOff;
      recomputeTimes();
      setStatus(`偏移已調整為 ${nextOff.toFixed(3)}s`);
    }
    document.getElementById('beatBackBtn').addEventListener('click', () => nudgeBeats(-1));
    document.getElementById('beatFwdBtn').addEventListener('click', () => nudgeBeats(1));
    document.getElementById('stopBtn').addEventListener('click', stopAudio);
    document.getElementById('bpmIn').addEventListener('change', recomputeTimes);
    document.getElementById('offsetIn').addEventListener('change', recomputeTimes);
    document.getElementById('saveBtn').addEventListener('click', saveAll);

    document.addEventListener('keydown', (e) => {
      const tag = (e.target.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea') return;
      if (e.code === 'Space') {
        e.preventDefault();
        if (playingIdx >= 0) stopAudio();
        else playBar(focusedIdx, false);
      } else if (e.key === 'ArrowDown' && e.altKey) {
        e.preventDefault();
        playBar(Math.min(state.bars.length - 1, focusedIdx + 1), false);
      } else if (e.key === 'ArrowUp' && e.altKey) {
        e.preventDefault();
        playBar(Math.max(0, focusedIdx - 1), false);
      }
    });

    (async () => {
      const resp = await fetch('/api/data');
      state = await resp.json();
      player.src = '/audio/mix';
      render();
      loadPeaks('mix');
    })();
  </script>
</body>
</html>
"""


def write_markdown(data: dict, md_path: Path) -> None:
    sec_by_start = {int(s["startBar"]): s for s in (data.get("sections") or [])}
    lines = [
        f"# {data.get('title', 'Song')} — 小節對齊底稿",
        "",
        f"- BPM: {data.get('bpm')} | Key: {data.get('key', '')} | Bars: {len(data.get('bars', []))}",
        "",
        "| Bar | Chord | Lyrics |",
        "| --- | --- | --- |",
    ]
    for b in data.get("bars", []):
        bnum = int(b["bar"])
        sec = sec_by_start.get(bnum)
        if sec:
            rep = sec.get("repeatOf")
            rep_txt = f" (同 M{int(rep['srcStartBar']):03d}–M{int(rep['srcEndBar']):03d})" if rep else ""
            lines.append(f"| **{sec['name']}**{rep_txt} | | |")
        chord = str(b.get("chord") or "").replace("|", "/")
        lyric = str(b.get("lyric") or "").replace("|", "/")
        lines.append(f"| M{bnum:03d} | {chord} | {lyric} |")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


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
                # Fallback for non-16-bit PCM
                peak = max((abs(b - 128) for b in raw[:: max(1, n_channels * 8)]), default=0)
            peaks.append(round(peak / max_possible, 4))

    return {
        "peaks": peaks,
        "peaksPerSec": peaks_per_sec,
        "duration": round(duration, 3),
    }


def make_handler(json_path: Path, md_path: Path):
    peaks_cache: dict[str, dict] = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _send_json(self, code: int, payload: dict):
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _serve_audio(self, wav_path: Path):
            if not wav_path.exists():
                self.send_error(404, "Audio file not found")
                return
            size = wav_path.stat().st_size
            ctype = mimetypes.guess_type(str(wav_path))[0] or "audio/wav"
            range_hdr = self.headers.get("Range")
            if range_hdr and range_hdr.startswith("bytes="):
                rng = range_hdr.split("=", 1)[1].split("-", 1)
                start = int(rng[0]) if rng[0] else 0
                end = int(rng[1]) if len(rng) > 1 and rng[1] else size - 1
                end = min(end, size - 1)
                length = max(0, end - start + 1)
                self.send_response(206)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.send_header("Content-Length", str(length))
                self.end_headers()
                with wav_path.open("rb") as f:
                    f.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = f.read(min(65536, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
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
            if parsed.path == "/api/data":
                data = json.loads(json_path.read_text(encoding="utf-8"))
                self._send_json(200, data)
                return
            if parsed.path.startswith("/api/peaks/"):
                track = parsed.path.split("/", 3)[3]
                if track not in peaks_cache:
                    data = json.loads(json_path.read_text(encoding="utf-8"))
                    rel = (data.get("audio") or {}).get(track)
                    if not rel:
                        self.send_error(404, "Unknown audio track")
                        return
                    wav_path = (ROOT_DIR / rel).resolve()
                    if not wav_path.exists():
                        self.send_error(404, "Audio file not found")
                        return
                    peaks_cache[track] = compute_wav_peaks(wav_path)
                self._send_json(200, peaks_cache[track])
                return
            if parsed.path.startswith("/audio/"):
                track = parsed.path.split("/", 2)[2]
                data = json.loads(json_path.read_text(encoding="utf-8"))
                rel = (data.get("audio") or {}).get(track)
                if not rel:
                    self.send_error(404, "Unknown audio track")
                    return
                wav_path = (ROOT_DIR / rel).resolve()
                self._serve_audio(wav_path)
                return
            self.send_error(404, "Not found")

        def do_POST(self):
            if self.path == "/api/save":
                length = int(self.headers.get("Content-Length") or "0")
                body = self.rfile.read(length)
                try:
                    data = json.loads(body.decode("utf-8"))
                    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                    write_markdown(data, md_path)
                    self._send_json(200, {"ok": True})
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return
            self.send_error(404, "Not found")

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="Listening local bar-by-bar chord & lyric aligner GUI")
    parser.add_argument(
        "bars_json",
        nargs="?",
        default=str(ROOT_DIR / "lyrics" / "OnTheFrontline-bars.json"),
        help="Path to *-bars.json file",
    )
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    json_path = Path(args.bars_json).expanduser().resolve()
    if not json_path.exists():
        raise SystemExit(f"找不到小節檔：{json_path}")
    md_path = json_path.with_suffix(".md")

    url = f"http://127.0.0.1:{args.port}/"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(json_path, md_path))
    except OSError as exc:
        if exc.errno == 98:
            print(f"🎧 Listening 小節對齊工具已在執行中：{url}")
            if not args.no_browser:
                webbrowser.open(url)
            return 0
        raise
    print(f"🎧 Listening 小節對齊工具已啟動：{url}")
    print(f"   儲存目標：{json_path.name} / {md_path.name}")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已關閉。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
