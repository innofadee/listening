#!/usr/bin/env python3
"""
Interactive Piano Roll Lead-Vocal Editor & Lyric Aligner (localhost 127.0.0.1).
Features:
- Viewport-sized canvas (never exceeds browser GPU texture limits!)
- All MuScriptor MIDI tracks (Voice cyan, Guitar pink, Bass orange, Piano/Strings violet)
- Click to hear & select | Double-click empty cell to ADD a new Lead Vocal note
- Drag note body to move pitch/time (1/16 snap) | Drag right edge to RESIZE duration
- Draggable playhead handle in ruler | Delete/Backspace to remove selected note
- Ripple lyric push/pull (⇤ / ⇥) + Tab navigation + Undo (Ctrl+Z)
- Synced playback with REAL audio (Mix / Vocals / Inst) + 0.5x/0.75x/1.0x speed
- One-click Export to MusicXML 4.0 and PDF (via MuseScore)
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import shutil
import subprocess
import sys
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import mido

from listening.musicxml_builder import write_musicxml
from listening.transcription import (
    ChordEvent,
    NoteEvent,
    TranscriptionResult,
    split_word_to_syllables,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
PC_NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]

sys.path.insert(0, str(ROOT_DIR / "tools"))
from muscriptor_to_musicxml import compute_symbolic_chords, read_track_notes_beats  # noqa: E402

HTML_PAGE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <link rel="icon" href="/favicon.svg" type="image/svg+xml" />
  <title>Listening Piano Roll 編曲與填詞工作台</title>
  <style>
    :root {
      --bg: #101218;
      --panel: #181c26;
      --panel-2: #222735;
      --border: rgba(255,255,255,0.10);
      --text: #eef2f9;
      --muted: #93a0b8;
      --cyan: #22d3ee;
      --green: #34d399;
      --pink: #f472b6;
      --orange: #fb923c;
      --violet: #a78bfa;
      --amber: #fbbf24;
      --red: #f87171;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans TC", sans-serif;
      display: flex;
      flex-direction: column;
      height: 100vh;
      overflow: hidden;
      user-select: none;
    }
    header {
      background: var(--panel);
      border-bottom: 1px solid var(--border);
      padding: 8px 12px;
      display: flex;
      flex-wrap: wrap;
      gap: 6px 10px;
      align-items: center;
      justify-content: space-between;
      flex-shrink: 0;
    }
    .row { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; }
    button, input, select {
      background: var(--panel-2);
      border: 1px solid var(--border);
      color: var(--text);
      border-radius: 7px;
      padding: 4px 8px;
      font-size: 0.82rem;
      font-family: inherit;
    }
    button { cursor: pointer; font-weight: 600; }
    button:hover { border-color: var(--cyan); }
    button:disabled { opacity: 0.35; cursor: not-allowed; }
    button.active { background: #1e3b48; border-color: var(--cyan); color: #cffafe; }
    button.save { background: var(--green); color: #042118; border-color: var(--green); }
    button.export { background: var(--amber); color: #241802; border-color: var(--amber); }
    button.danger { border-color: rgba(248,113,113,0.45); color: #fecaca; }
    .layer-btn.voice.active { background: rgba(34,211,238,0.2); border-color: var(--cyan); color: #a5f3fc; }
    .layer-btn.game.active { background: rgba(74,222,128,0.22); border-color: #4ade80; color: #bbf7d0; }
    .layer-btn.guitar.active { background: rgba(244,114,182,0.2); border-color: var(--pink); color: #fbcfe8; }
    .layer-btn.bass.active { background: rgba(251,146,60,0.2); border-color: var(--orange); color: #fed7aa; }
    .layer-btn.other.active { background: rgba(167,139,250,0.2); border-color: var(--violet); color: #ddd6fe; }

    .selected-bar {
      background: #141923;
      border-bottom: 1px solid var(--border);
      padding: 6px 12px;
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
      flex-shrink: 0;
    }
    .selected-bar strong { color: var(--cyan); font-size: 0.85rem; }
    #lyricIn { width: 175px; font-size: 1.25rem; font-weight: 500; padding: 4px 10px; color: #fde68a; text-align: center; user-select: text; }
    #mixerPanel {
      position: fixed;
      top: 48px;
      right: 12px;
      width: 248px;
      background: rgba(20, 25, 35, 0.96);
      backdrop-filter: blur(10px);
      border: 1px solid rgba(255,255,255,0.16);
      border-radius: 12px;
      padding: 12px 14px;
      z-index: 60;
      box-shadow: 0 12px 32px rgba(0,0,0,0.45);
      display: none;
    }
    #mixerPanel.open { display: block; }
    .mix-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin: 7px 0; font-size: 0.8rem; }
    .mix-row input[type=range] { flex: 1; }
    #status { font-size: 0.8rem; font-weight: 600; color: var(--green); margin-left: auto; }

    .roll-container {
      flex: 1;
      display: flex;
      overflow: hidden;
      position: relative;
    }
    .keys-col {
      width: 58px;
      flex-shrink: 0;
      background: #16181f;
      border-right: 1px solid var(--border);
      position: relative;
      overflow: hidden;
    }
    .viewport {
      flex: 1;
      position: relative;
      overflow: hidden;
      background: #101218;
    }
    #rollCanvas {
      display: block;
      width: 100%;
      height: 100%;
      cursor: default;
    }
    .hscroll-wrap {
      height: 14px;
      background: #161a24;
      border-top: 1px solid var(--border);
      overflow-x: auto;
      overflow-y: hidden;
      flex-shrink: 0;
    }
    .hscroll-spacer { height: 1px; }
    .hint {
      background: var(--panel);
      border-top: 1px solid var(--border);
      padding: 4px 12px;
      font-size: 0.74rem;
      color: var(--muted);
      display: flex;
      justify-content: space-between;
      flex-shrink: 0;
    }
    #toast {
      position: fixed;
      bottom: 42px;
      left: 50%;
      transform: translateX(-50%) translateY(16px);
      background: #10b981;
      color: #041d15;
      font-weight: 800;
      padding: 8px 16px;
      border-radius: 999px;
      opacity: 0;
      pointer-events: none;
      transition: all 0.16s ease;
      z-index: 99;
    }
    #toast.show { opacity: 1; transform: translateX(-50%) translateY(0); }
    #toast.err { background: #f87171; color: #2a0606; }
  </style>
</head>
<body>
  <header>
    <div class="row">
      <strong style="font-size:0.92rem;">🎹 Piano Roll</strong>
      <button id="playBtn" class="active">▶ 播放</button>
      <button id="stopBtn">■</button>
      <button id="loopBtn" title="循環播放選取音符範圍（或目前小節）">🔁</button>
      <button id="undoBtn" title="復原 (Ctrl+Z)" disabled>↶</button>
      <button id="copyBtn" title="複製選取音符 (Ctrl+C)">📋 複製</button>
      <button id="pasteBtn" title="貼上到播放頭 (Ctrl+V)" disabled>📌 貼上</button>
      <select id="speedSel" title="播放速度">
        <option value="0.5">0.5×</option>
        <option value="0.75">0.75×</option>
        <option value="1" selected>1.0×</option>
      </select>
      <span class="row" id="audioBtns">
        <button data-track="mix" class="active">原曲</button>
        <button data-track="vocals">人聲</button>
        <button data-track="accompaniment">伴奏</button>
      </span>
      <button id="audioMuteBtn" class="active" title="開/關背景原曲音訊">🔊</button>
      <button id="synthBtn" class="active" title="同步播放所選主唱音符">♪</button>
      <label style="font-size:0.76rem;color:var(--muted);">BPM <input id="bpmIn" type="number" step="0.1" min="40" max="260" value="124" style="width:58px;padding:3px 5px;" /></label>
      <button id="tapBpmBtn" title="跟著音樂節拍連續點擊 4 下即可自動偵測 BPM" style="padding:3px 7px;font-size:0.76rem;">Tap</button>
      <label style="font-size:0.76rem;color:var(--muted);">偏移 <input id="audioOffIn" type="number" step="0.01" value="0" style="width:58px;padding:3px 5px;" /></label>
    </div>
    <div class="row">
      <button id="mixerBtn" title="開啟／收合迷你混音器">🎛 混音</button>
      <button class="save" id="saveBtn">💾 儲存</button>
      <button class="export" id="exportBtn">🎼 匯出 PDF</button>
    </div>
  </header>

  <div id="mixerPanel">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
      <strong style="font-size:0.86rem;color:#bfdbfe;">🎛 迷你混音器</strong>
      <div class="row" style="gap:4px;">
        <button id="mixVocalOnlyBtn" style="padding:2px 6px;font-size:0.72rem;">僅人聲</button>
        <button id="mixAllOnBtn" style="padding:2px 6px;font-size:0.72rem;">全顯</button>
      </div>
    </div>
    <div class="mix-row"><span>原曲/音訊</span><input id="mixVolAudio" type="range" min="0" max="1" step="0.05" value="1" /></div>
    <div class="mix-row"><span style="color:#4ade80;">GAME</span><input id="mixVolGame" type="range" min="0" max="2" step="0.1" value="1" /></div>
    <div class="mix-row"><span style="color:#22d3ee;">MuScriptor</span><input id="mixVolVoice" type="range" min="0" max="2" step="0.1" value="1" /></div>
    <div class="mix-row"><span style="color:#fbbf24;">✨ 建議</span><input id="mixVolSug" type="range" min="0" max="2" step="0.1" value="1" /></div>
    <div class="mix-row"><span style="color:#f472b6;">結他</span><input id="mixVolGuitar" type="range" min="0" max="2" step="0.1" value="1" /></div>
    <div class="mix-row"><span style="color:#fb923c;">Bass</span><input id="mixVolBass" type="range" min="0" max="2" step="0.1" value="1" /></div>
    <div class="mix-row"><span style="color:#a78bfa;">鋼琴/弦樂</span><input id="mixVolOther" type="range" min="0" max="2" step="0.1" value="1" /></div>
    <div style="font-size:0.72rem;color:var(--muted);margin-top:6px;">提示：點上方尺規的和弦字即可直接修改／刪除和弦</div>
  </div>

  <div id="exportModal" style="display:none;position:fixed;inset:0;background:rgba(0,0,0,0.62);z-index:80;align-items:center;justify-content:center;">
    <div style="width:min(620px,94vw);background:#171b26;border:1px solid rgba(255,255,255,0.16);border-radius:14px;padding:18px 20px;box-shadow:0 20px 50px rgba(0,0,0,0.55);">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
        <strong style="font-size:1rem;color:#bfdbfe;">🎼 最終匯出設定（MusicXML + PDF）</strong>
        <button id="expCloseBtn" style="padding:3px 9px;">✕</button>
      </div>
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;font-size:0.8rem;color:var(--muted);">
        <label style="grid-column:span 2;display:flex;flex-direction:column;gap:4px;">樂譜標題
          <input id="expTitleIn" type="text" />
        </label>
        <label style="display:flex;flex-direction:column;gap:4px;">最終調號
          <select id="expKeyIn">
            <option value="-5">Db 大調 (-5)</option><option value="-4">Ab 大調 (-4)</option>
            <option value="-3">Eb 大調 (-3)</option><option value="-2">Bb 大調 (-2)</option>
            <option value="-1">F 大調 (-1)</option><option value="0">C 大調 (0)</option>
            <option value="1">G 大調 (+1)</option><option value="2">D 大調 (+2)</option>
            <option value="3">A 大調 (+3)</option><option value="4">E 大調 (+4)</option>
            <option value="5">B 大調 (+5)</option>
          </select>
        </label>
        <label style="display:flex;flex-direction:column;gap:4px;">移調（半音）
          <input id="expTransIn" type="number" min="-12" max="12" value="0" />
        </label>
        <label style="display:flex;flex-direction:column;gap:4px;">起始小節
          <input id="expStartBarIn" type="number" min="1" value="1" />
        </label>
        <label style="display:flex;flex-direction:column;gap:4px;">結束小節
          <input id="expEndBarIn" type="number" min="1" value="120" />
        </label>
      </div>
      <div style="margin-top:10px;display:flex;flex-wrap:wrap;gap:14px;align-items:center;font-size:0.84rem;">
        <label style="display:inline-flex;align-items:center;gap:6px;"><input id="expVoltaIn" type="checkbox" /> 套用反覆記號（Volta 1／2 房）</label>
        <label style="display:inline-flex;align-items:center;gap:6px;"><input id="expPunctIn" type="checkbox" checked /> 從歌詞檔自動補標點</label>
        <span style="margin-left:auto;display:inline-flex;gap:4px;align-items:center;font-size:0.78rem;color:var(--muted);">
          BPM：<button id="bpmHalfBtn" style="padding:2px 7px;">÷2</button><button id="bpmDoubleBtn" style="padding:2px 7px;">×2</button>
        </span>
      </div>
      <div id="expVoltaGrid" style="display:none;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:8px;font-size:0.76rem;color:var(--muted);">
        <label style="display:flex;flex-direction:column;gap:3px;">前反覆 ||: <input id="expRepStartIn" type="number" min="1" value="22" /></label>
        <label style="display:flex;flex-direction:column;gap:3px;">1 房起 <input id="expE1SIn" type="number" min="1" value="52" /></label>
        <label style="display:flex;flex-direction:column;gap:3px;">1 房止 :|| <input id="expE1EIn" type="number" min="1" value="56" /></label>
        <label style="display:flex;flex-direction:column;gap:3px;">略過重複起 <input id="expSkipSIn" type="number" min="1" value="57" /></label>
        <label style="display:flex;flex-direction:column;gap:3px;">略過重複止 <input id="expSkipEIn" type="number" min="1" value="86" /></label>
        <label style="display:flex;flex-direction:column;gap:3px;">2 房起 <input id="expE2SIn" type="number" min="1" value="87" /></label>
      </div>
      <div style="display:flex;gap:8px;margin-top:14px;justify-content:flex-end;">
        <button id="expOpenMscoreBtn">📂 用 MuseScore 開啟</button>
        <button class="save" id="expConfirmBtn">✓ 確認匯出 MusicXML + PDF</button>
      </div>
    </div>
  </div>

  <div class="selected-bar">
    <strong id="selInfo">點音符試聽選取｜空白處雙擊＝新增主唱音</strong>
    <button id="toggleLeadBtn" disabled>切換主唱</button>
    <button id="flatBtn" disabled title="降半音 (♭ −1 semitone)">♭</button>
    <button id="sharpBtn" disabled title="升半音 (♯ +1 semitone)">♯</button>
    <button id="delBtn" class="danger" disabled title="刪除選取音符 (Del)">🗑 刪音</button>
    <label style="font-size:0.8rem;color:var(--muted);">歌詞
      <input id="lyricIn" placeholder="輸入歌詞" disabled />
    </label>
    <button id="pullLyrBtn" disabled title="刪此字並將後方主唱歌詞全部往左拉一格">⇤ 往左拉詞</button>
    <button id="pushLyrBtn" disabled title="此音留白並將後方主唱歌詞全部往右推一格">⇥ 往右推詞</button>
    <button id="prevLeadBtn" title="上一個主唱音">←</button>
    <button id="nextLeadBtn" title="下一個主唱音 (Tab)">→</button>
    <span id="status"></span>
  </div>

  <div style="display:flex;background:#101218;border-bottom:1px solid var(--border);flex-shrink:0;">
    <div id="waveLabel" style="width:58px;flex:0 0 58px;background:#16181f;color:var(--muted);font-size:0.68rem;display:flex;align-items:center;justify-content:center;border-right:1px solid var(--border);">波形</div>
    <canvas id="waveCanvas" height="52" style="flex:1;height:52px;display:block;cursor:pointer;"></canvas>
  </div>

  <div class="roll-container">
    <div class="keys-col"><canvas id="keysCanvas"></canvas></div>
    <div class="viewport" id="viewport"><canvas id="rollCanvas"></canvas></div>
  </div>
  <div class="hscroll-wrap" id="hscroll"><div class="hscroll-spacer" id="hspacer"></div></div>

  <div class="selected-bar" style="border-top:1px solid var(--border);border-bottom:none;justify-content:space-between;">
    <div class="row">
      <button class="layer-btn voice active" data-layer="voice">MuScriptor</button>
      <button class="layer-btn game active" data-layer="game">GAME</button>
      <button class="layer-btn suggested active" data-layer="suggested">✨ 建議</button>
      <button class="layer-btn guitar active" data-layer="guitar">結他</button>
      <button class="layer-btn bass active" data-layer="bass">Bass</button>
      <button class="layer-btn other" data-layer="other">鋼琴/弦樂</button>
    </div>
    <div class="row">
      <button id="scaleOnlyBtn" class="active" title="只顯示目前調性的音列（隱藏調外半音列）">🎼 調內音</button>
      <button id="selectAllLayersBtn" title="開啟後，框選會包含所有目前顯示中的樂器圖層（結他/Bass/鋼琴弦樂）">⬚ 框選全層</button>
      <button id="linkTailBtn" class="active" title="調整音符右緣時，自動連動相鄰下一顆音的起點（防重疊）">🧲 連動尾音</button>
      <button id="gameBackBtn" title="將綠色 GAME 圖層整體往前移 0.5 拍">G◀−½</button>
      <button id="gameFwdBtn" title="將綠色 GAME 圖層整體往後移 0.5 拍">G+½▶</button>
      <button id="waveBackBeatBtn" title="波形／音訊第一拍往前移 1 拍">W◀−1拍</button>
      <button id="waveBackFineBtn" title="波形／音訊偏移微調 −0.02s">−.02</button>
      <button id="waveFwdFineBtn" title="波形／音訊偏移微調 +0.02s">+.02</button>
      <button id="waveFwdBeatBtn" title="波形／音訊第一拍往後移 1 拍">W+1拍▶</button>
      <label style="font-size:0.74rem;color:var(--muted);" title="雙擊新增音符時的目標圖層">新增層
        <select id="editLayerSel" style="padding:2px 4px;font-size:0.74rem;">
          <option value="game" selected>GAME</option>
          <option value="voice">MuScriptor</option>
          <option value="suggested">✨ 建議</option>
        </select>
      </label>
      <button id="lrSplitBtn" title="一鍵左右分離：原曲左耳 / MIDI 右耳">🎧 左音右譜</button>
      <label style="font-size:0.72rem;color:var(--muted);">音L/R <input id="audioPanIn" type="range" min="-1" max="1" step="0.05" value="0" style="width:52px;vertical-align:middle;" /></label>
      <label style="font-size:0.72rem;color:var(--muted);">MIDIL/R <input id="midiPanIn" type="range" min="-1" max="1" step="0.05" value="0" style="width:52px;vertical-align:middle;" /></label>
      <button id="zoomOutBtn" title="縮小水平比例">H−</button>
      <button id="zoomInBtn" title="放大水平比例">H+</button>
      <button id="vZoomOutBtn" title="縮小垂直音高列高">V−</button>
      <button id="vZoomInBtn" title="放大垂直音高列高">V+</button>
    </div>
  </div>

  <div class="hint">
    <span><strong>拖曳音符</strong>＝移動音高／位置｜<strong>拖曳右緣</strong>＝改音長｜<strong>空白處雙擊</strong>＝新增主唱音｜<strong>雙擊音符</strong>＝切換主唱／和聲｜<strong>拖曳上方綠三角</strong>＝移動播放頭｜<code>Del</code> 刪音｜<code>Ctrl+Z</code> 復原</span>
    <span id="leadCount">主唱音：0</span>
  </div>

  <audio id="player" preload="auto"></audio>
  <div id="toast"></div>

  <script>
    let data = null;
    let selectedId = null;
    let selectedIds = new Set();
    let clipboardNotes = [];
    let audioCtx = null;
    let audioPanNode = null;
    let midiPanNode = null;
    let audioSourceNode = null;
    let activeEditLayer = 'game';
    let lrSplitOn = false;
    let activeTrack = 'mix';
    let playbackSpeed = 1.0;
    let synthOn = true;
    let audioOn = true;
    let audioOffsetSec = 0.0;
    let playStartCtx = 0;
    let playStartBeat = 0;
    let isPlaying = false;
    let loopOn = false;
    let loopStartBeat = 0;
    let loopEndBeat = 4;
    let tapTimes = [];
    let curBeat = 48; // Start right at M13!
    let viewLeftBeat = 46;
    let viewTopMidi = 72; // Highest visible MIDI row
    let scaleOnly = true;
    let linkTail = true;
    let boxSelectAllLayers = false;
    const mixerGains = { audio: 1.0, game: 1.0, voice: 1.0, suggested: 1.0, guitar: 1.0, bass: 1.0, other: 1.0 };
    const CHORD_NAME_TO_PC = { C:0,'C#':1,Db:1,D:2,'D#':3,Eb:3,E:4,F:5,'F#':6,Gb:6,G:7,'G#':8,Ab:8,A:9,'A#':10,Bb:10,B:11 };
    function parseChordInput(label) {
      const s = (label || '').trim();
      const m = s.match(/^([A-G][#b]?)(m?)(maj7|m7|7)?/i);
      if (!m) return null;
      const rootKey = m[1][0].toUpperCase() + (m[1][1] || '');
      const rootPc = CHORD_NAME_TO_PC[rootKey];
      if (rootPc === undefined) return null;
      const isMin = (m[2] || '').toLowerCase() === 'm';
      const ext = (m[3] || '').toLowerCase();
      let quality = isMin ? 'minor' : 'major';
      if (ext === 'maj7') quality = 'major-seventh';
      else if (ext === 'm7') quality = 'minor-seventh';
      else if (ext === '7') quality = 'dominant';
      return { rootPc, quality, label: s };
    }
    const FIFTHS_TO_TONIC_PC = { 0:0, 1:7, 2:2, 3:9, 4:4, 5:11, 6:6, '-1':5, '-2':10, '-3':3, '-4':8, '-5':1, '-6':6 };
    const MAJOR_SCALE_IVS = new Set([0, 2, 4, 5, 7, 9, 11]);
    let rafId = null;
    let triggeredIds = new Set();
    let visibleLayers = { voice: true, game: true, suggested: true, guitar: true, bass: true, other: false };
    let nextNewId = 100000;
    const undoStack = [];
    const MAX_UNDO = 50;

    // Drag state: 'move' | 'resize' | 'playhead' | null
    let drag = null;

    const MIN_MIDI = 36; // C2
    const MAX_MIDI = 84; // C6
    let ROW_H = 22;
    let BEAT_W = 62;
    const RULER_H = 40;
    const RESIZE_EDGE_PX = 8;
    const PC_NAMES = ['C','Db','D','Eb','E','F','Gb','G','Ab','A','Bb','B'];
    const IS_BLACK = [false,true,false,true,false,false,true,false,true,false,true,false];

    const player = document.getElementById('player');
    const viewport = document.getElementById('viewport');
    const rollCanvas = document.getElementById('rollCanvas');
    const keysCanvas = document.getElementById('keysCanvas');
    const hscroll = document.getElementById('hscroll');
    const hspacer = document.getElementById('hspacer');
    const waveCanvas = document.getElementById('waveCanvas');
    const wCtx = waveCanvas.getContext('2d');
    let peaksData = { peaks: [], peaksPerSec: 60, duration: 0 };

    async function loadPeaks(track) {
      const resp = await fetch(`/api/peaks/${track}`);
      if (resp.ok) {
        peaksData = await resp.json();
        const lbl = track === 'vocals' ? '人聲' : track === 'accompaniment' ? '伴奏' : '原曲';
        document.getElementById('waveLabel').textContent = lbl;
        drawWave();
      }
    }

    function drawWave() {
      if (!data) return;
      const vw = Math.max(300, Math.round(waveCanvas.clientWidth || viewport.clientWidth));
      const vh = 52;
      const dpr = window.devicePixelRatio || 1;
      if (waveCanvas.width !== vw * dpr || waveCanvas.height !== vh * dpr) {
        waveCanvas.width = vw * dpr;
        waveCanvas.height = vh * dpr;
      }
      wCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
      wCtx.fillStyle = '#0f1219';
      wCtx.fillRect(0, 0, vw, vh);

      // Center line
      wCtx.strokeStyle = 'rgba(255,255,255,0.08)';
      wCtx.beginPath();
      wCtx.moveTo(0, vh / 2);
      wCtx.lineTo(vw, vh / 2);
      wCtx.stroke();

      const spb = 60.0 / (data.bpm || 124);
      const rightBeat = xToBeat(vw);

      // Bar & beat lines aligned 1:1 with the Piano Roll below
      for (let b = Math.max(0, Math.floor(viewLeftBeat)); b <= Math.ceil(rightBeat); b++) {
        const x = beatToX(b);
        const isBar = b % 4 === 0;
        wCtx.strokeStyle = isBar ? 'rgba(96,165,250,0.45)' : 'rgba(255,255,255,0.07)';
        wCtx.lineWidth = isBar ? 1.2 : 1;
        wCtx.beginPath();
        wCtx.moveTo(x, 0);
        wCtx.lineTo(x, vh);
        wCtx.stroke();
      }

      // Waveform peaks aligned using audioOffsetSec
      if (peaksData.peaks && peaksData.peaks.length) {
        const pps = peaksData.peaksPerSec || 60;
        const winStartSec = viewLeftBeat * spb + (audioOffsetSec || 0);
        const winEndSec = rightBeat * spb + (audioOffsetSec || 0);
        const i0 = Math.max(0, Math.floor(winStartSec * pps));
        const i1 = Math.min(peaksData.peaks.length, Math.ceil(winEndSec * pps));
        wCtx.fillStyle = activeTrack === 'vocals' ? 'rgba(74,222,128,0.72)' : 'rgba(251,191,36,0.65)';
        for (let i = i0; i < i1; i++) {
          const sec = i / pps;
          const b = (sec - (audioOffsetSec || 0)) / spb;
          const x = beatToX(b);
          const amp = peaksData.peaks[i] * (vh * 0.46);
          if (amp > 0.4) {
            wCtx.fillRect(x, vh / 2 - amp, Math.max(1.2, (spb / pps) * BEAT_W), amp * 2);
          }
        }
      }

      // Playhead line
      const px = beatToX(curBeat);
      if (px >= -2 && px <= vw + 2) {
        wCtx.strokeStyle = '#34d399';
        wCtx.lineWidth = 2;
        wCtx.beginPath();
        wCtx.moveTo(px, 0);
        wCtx.lineTo(px, vh);
        wCtx.stroke();
      }
    }

    let waveDrag = null;
    waveCanvas.style.cursor = 'grab';
    waveCanvas.addEventListener('mousedown', (e) => {
      if (!data) return;
      const rect = waveCanvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      waveDrag = {
        startX: mx,
        origOffset: audioOffsetSec || 0,
        moved: false,
      };
      waveCanvas.style.cursor = 'grabbing';
    });
    window.addEventListener('mousemove', (e) => {
      if (!waveDrag || !data) return;
      const rect = waveCanvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const dx = mx - waveDrag.startX;
      if (Math.abs(dx) > 3) waveDrag.moved = true;
      if (waveDrag.moved) {
        const spb = 60.0 / (data.bpm || 124);
        const dt = -(dx / BEAT_W) * spb;
        applyAudioOffset(waveDrag.origOffset + dt);
      }
    });
    window.addEventListener('mouseup', (e) => {
      if (!waveDrag) return;
      if (!waveDrag.moved && data) {
        const rect = waveCanvas.getBoundingClientRect();
        setPlayheadBeat(xToBeat(e.clientX - rect.left));
        drawAll();
      }
      waveDrag = null;
      waveCanvas.style.cursor = 'grab';
    });
    const rCtx = rollCanvas.getContext('2d');
    const kCtx = keysCanvas.getContext('2d');
    const lyricIn = document.getElementById('lyricIn');
    const toastEl = document.getElementById('toast');
    let toastTimer = null;

    function showToast(msg, isErr = false) {
      toastEl.textContent = msg;
      toastEl.classList.toggle('err', isErr);
      toastEl.classList.add('show');
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => toastEl.classList.remove('show'), 2000);
    }

    function pushUndo() {
      if (!data) return;
      undoStack.push(JSON.stringify(data.notes));
      if (undoStack.length > MAX_UNDO) undoStack.shift();
      document.getElementById('undoBtn').disabled = false;
    }

    function doUndo() {
      if (!undoStack.length || !data) return;
      data.notes = JSON.parse(undoStack.pop());
      document.getElementById('undoBtn').disabled = undoStack.length === 0;
      drawAll();
      showToast('↶ 已復原');
    }

    function ensureAudioCtx() {
      if (!audioCtx) {
        audioCtx = new (window.AudioContext || window.webkitAudioContext)();
        audioPanNode = audioCtx.createStereoPanner();
        midiPanNode = audioCtx.createStereoPanner();
        audioPanNode.connect(audioCtx.destination);
        midiPanNode.connect(audioCtx.destination);
        try {
          audioSourceNode = audioCtx.createMediaElementSource(player);
          audioSourceNode.connect(audioPanNode);
        } catch (err) {
          console.warn('MediaElementSource attach skipped:', err);
        }
      }
      if (audioCtx.state === 'suspended') audioCtx.resume();
    }

    function playTone(midi, durSec = 0.22, gainLevel = 0.22, waveType = 'triangle') {
      ensureAudioCtx();
      const now = audioCtx.currentTime;
      const osc = audioCtx.createOscillator();
      const g = audioCtx.createGain();
      osc.type = waveType;
      osc.frequency.setValueAtTime(440 * Math.pow(2, (midi - 69) / 12), now);
      g.gain.setValueAtTime(0.001, now);
      g.gain.linearRampToValueAtTime(gainLevel, now + 0.012);
      g.gain.exponentialRampToValueAtTime(0.001, now + Math.max(0.09, durSec));
      osc.connect(g);
      g.connect(midiPanNode || audioCtx.destination);
      osc.start(now);
      osc.stop(now + Math.max(0.10, durSec) + 0.02);
    }

    function midiToLabel(m) {
      return `${PC_NAMES[((m % 12) + 12) % 12]}${Math.floor(m / 12) - 1}`;
    }

    function getTonicPc() {
      const kf = data?.keyFifths ?? -1;
      return FIFTHS_TO_TONIC_PC[String(kf)] ?? 5;
    }

    function isInScale(m) {
      const tonic = getTonicPc();
      return MAJOR_SCALE_IVS.has((((m - tonic) % 12) + 12) % 12);
    }

    function getVisibleMidis() {
      const arr = [];
      for (let m = MIN_MIDI; m <= MAX_MIDI; m++) {
        if (!scaleOnly || isInScale(m)) arr.push(m);
      }
      return arr;
    }

    function midiToRowIdx(m) {
      if (!scaleOnly) return m;
      const list = getVisibleMidis();
      const exact = list.indexOf(m);
      if (exact >= 0) return exact;
      // Chromatic out-of-scale note sits neatly between its neighboring scale rows
      for (let i = 0; i < list.length; i++) {
        if (list[i] > m) return i - 0.5;
      }
      return list.length - 0.5;
    }

    function snapMidiToScale(m) {
      if (!scaleOnly) return Math.max(MIN_MIDI, Math.min(MAX_MIDI, m));
      const list = getVisibleMidis();
      let best = list[0], bestDist = 999;
      for (const sm of list) {
        const dist = Math.abs(sm - m);
        if (dist < bestDist) { bestDist = dist; best = sm; }
      }
      return best;
    }

    function stepScaleMidi(origMidi, dRows) {
      if (!scaleOnly) return Math.max(MIN_MIDI, Math.min(MAX_MIDI, origMidi + dRows));
      if (dRows === 0) return origMidi;
      const list = getVisibleMidis();
      let idx = list.indexOf(origMidi);
      if (idx < 0) {
        // Snap chromatic note into the scale first in the drag direction
        idx = list.findIndex(sm => sm > origMidi);
        if (idx < 0) idx = list.length - 1;
        if (dRows < 0) idx = Math.max(0, idx - 1);
        const target = Math.max(0, Math.min(list.length - 1, idx + (dRows > 0 ? dRows - 1 : dRows + 1)));
        return list[target];
      }
      return list[Math.max(0, Math.min(list.length - 1, idx + dRows))];
    }

    function beatToX(b) { return (b - viewLeftBeat) * BEAT_W; }
    function xToBeat(x) { return viewLeftBeat + x / BEAT_W; }
    function midiToY(m) {
      if (!scaleOnly) return RULER_H + (viewTopMidi - m) * ROW_H;
      const topIdx = midiToRowIdx(snapMidiToScale(viewTopMidi));
      return RULER_H + (topIdx - midiToRowIdx(m)) * ROW_H;
    }
    function yToMidi(y) {
      if (!scaleOnly) return Math.floor(viewTopMidi - (y - RULER_H) / ROW_H);
      const list = getVisibleMidis();
      const topIdx = midiToRowIdx(snapMidiToScale(viewTopMidi));
      const idx = Math.floor(topIdx - (y - RULER_H) / ROW_H + 0.001);
      return list[Math.max(0, Math.min(list.length - 1, idx))];
    }

    function resizeCanvases() {
      const vw = Math.max(300, viewport.clientWidth);
      const vh = Math.max(200, viewport.clientHeight);
      const dpr = window.devicePixelRatio || 1;
      rollCanvas.width = vw * dpr;
      rollCanvas.height = vh * dpr;
      rollCanvas.style.width = `${vw}px`;
      rollCanvas.style.height = `${vh}px`;
      rCtx.setTransform(dpr, 0, 0, dpr, 0, 0);

      keysCanvas.width = 58 * dpr;
      keysCanvas.height = vh * dpr;
      keysCanvas.style.width = '58px';
      keysCanvas.style.height = `${vh}px`;
      kCtx.setTransform(dpr, 0, 0, dpr, 0, 0);

      if (data) {
        hspacer.style.width = `${Math.ceil(((data.totalBeats || 420) + 12) * BEAT_W)}px`;
      }
      drawAll();
    }

    function drawAll() {
      if (!data) return;
      const vw = viewport.clientWidth;
      const vh = viewport.clientHeight;
      const rightBeat = xToBeat(vw);

      // 1. Piano keys column
      const visMidis = getVisibleMidis();
      const tonicPc = getTonicPc();
      kCtx.fillStyle = '#16181f';
      kCtx.fillRect(0, 0, 58, vh);
      for (const m of visMidis) {
        const y = midiToY(m);
        if (y + ROW_H < RULER_H || y > vh) continue;
        const isTonic = (((m % 12) + 12) % 12) === tonicPc;
        const black = IS_BLACK[m % 12];
        if (scaleOnly) {
          kCtx.fillStyle = isTonic ? '#dbeafe' : '#e5e7eb';
          kCtx.fillRect(0, y, 57, ROW_H - 1);
          kCtx.fillStyle = isTonic ? '#1e3a8a' : '#111827';
          kCtx.font = isTonic ? 'bold 11px system-ui, sans-serif' : '10px system-ui, sans-serif';
          kCtx.fillText(midiToLabel(m), 6, y + ROW_H - 5);
        } else {
          kCtx.fillStyle = black ? '#222631' : '#e5e7eb';
          kCtx.fillRect(0, y, black ? 38 : 57, ROW_H - 1);
          if (m % 12 === 0 || m % 12 === 5) {
            kCtx.fillStyle = '#111827';
            kCtx.font = 'bold 10px system-ui, sans-serif';
            kCtx.fillText(midiToLabel(m), 5, y + ROW_H - 5);
          }
        }
      }
      kCtx.fillStyle = '#181c26';
      kCtx.fillRect(0, 0, 58, RULER_H);

      // 2. Roll background & horizontal lanes
      rCtx.fillStyle = '#101218';
      rCtx.fillRect(0, 0, vw, vh);
      for (const m of visMidis) {
        const y = midiToY(m);
        if (y + ROW_H < RULER_H || y > vh) continue;
        const isTonic = (((m % 12) + 12) % 12) === tonicPc;
        const black = IS_BLACK[m % 12];
        if (scaleOnly) {
          rCtx.fillStyle = isTonic ? 'rgba(96,165,250,0.11)' : 'rgba(255,255,255,0.045)';
        } else {
          rCtx.fillStyle = black ? 'rgba(255,255,255,0.025)' : 'rgba(255,255,255,0.055)';
        }
        rCtx.fillRect(0, y, vw, ROW_H - 1);
      }

      // 3. Beat & Bar grid lines
      const b0 = Math.max(0, Math.floor(viewLeftBeat * 4) / 4);
      for (let b = Math.floor(b0); b <= Math.ceil(rightBeat); b++) {
        const x = beatToX(b);
        const isBar = b % 4 === 0;
        rCtx.strokeStyle = isBar ? 'rgba(96,165,250,0.50)' : 'rgba(255,255,255,0.10)';
        rCtx.lineWidth = isBar ? 1.5 : 1;
        rCtx.beginPath();
        rCtx.moveTo(x, isBar ? 0 : RULER_H);
        rCtx.lineTo(x, vh);
        rCtx.stroke();
        // Faint 1/8 subdivisions
        const xHalf = beatToX(b + 0.5);
        rCtx.strokeStyle = 'rgba(255,255,255,0.04)';
        rCtx.lineWidth = 1;
        rCtx.beginPath();
        rCtx.moveTo(xHalf, RULER_H);
        rCtx.lineTo(xHalf, vh);
        rCtx.stroke();
      }

      // 4. Draw notes (background instruments first, voice on top)
      const drawNote = (n, fill, stroke, textCol, isVoice) => {
        if (n.endBeat < viewLeftBeat - 0.5 || n.startBeat > rightBeat + 0.5) return;
        const y = midiToY(n.midi) + 1;
        if (y + ROW_H < RULER_H || y > vh) return;
        const x = beatToX(n.startBeat);
        const nw = Math.max(10, (n.endBeat - n.startBeat) * BEAT_W - 1);
        rCtx.fillStyle = fill;
        rCtx.fillRect(x, y, nw, ROW_H - 3);
        if (stroke) {
          rCtx.strokeStyle = stroke;
          rCtx.lineWidth = n.id === selectedId ? 2.2 : 1.2;
          rCtx.strokeRect(x, y, nw, ROW_H - 3);
        }
        // Subtle resize grip bar on right edge of selected note
        if (isVoice && n.id === selectedId && nw >= 14) {
          rCtx.fillStyle = '#fde68a';
          rCtx.fillRect(x + nw - 4, y + 2, 3, ROW_H - 7);
        }
        if (n.lyric) {
          rCtx.fillStyle = textCol;
          rCtx.font = 'bold 12px "Noto Sans TC", sans-serif';
          rCtx.fillText(n.lyric, x + 4, y + ROW_H - 5);
        }
      };

      data.notes.forEach(n => {
        if (n.layer === 'voice' || n.layer === 'game' || n.layer === 'suggested' || !visibleLayers[n.layer]) return;
        const isSel = n.id === selectedId || selectedIds.has(n.id);
        const col = n.layer === 'guitar' ? (isSel ? 'rgba(244,114,182,0.82)' : 'rgba(244,114,182,0.28)')
          : n.layer === 'bass' ? (isSel ? 'rgba(251,146,60,0.85)' : 'rgba(251,146,60,0.34)')
          : (isSel ? 'rgba(167,139,250,0.82)' : 'rgba(167,139,250,0.25)');
        drawNote(n, col, isSel ? '#fde68a' : null, '#e2e8f0', false);
      });

      if (visibleLayers.voice) {
        data.notes.forEach(n => {
          if (n.layer !== 'voice') return;
          const isSel = n.id === selectedId || selectedIds.has(n.id);
          const fill = n.isLead ? 'rgba(34,211,238,0.72)' : 'rgba(100,116,139,0.40)';
          const stroke = isSel ? '#fde68a' : (n.isLead ? '#a5f3fc' : null);
          drawNote(n, fill, stroke, n.isLead ? '#051e26' : '#e2e8f0', true);
        });
      }

      // User's edited GAME reference score overlay (bright emerald green, slightly inset)
      if (visibleLayers.game) {
        data.notes.forEach(n => {
          if (n.layer !== 'game') return;
          if (n.endBeat < viewLeftBeat - 0.5 || n.startBeat > rightBeat + 0.5) return;
          const y = midiToY(n.midi) + 3;
          if (y + ROW_H < RULER_H || y > vh) return;
          const x = beatToX(n.startBeat);
          const nw = Math.max(10, (n.endBeat - n.startBeat) * BEAT_W - 1);
          const h = Math.max(8, ROW_H - 7);
          const isSel = n.id === selectedId || selectedIds.has(n.id);
          rCtx.fillStyle = isSel ? 'rgba(74,222,128,0.95)' : 'rgba(74,222,128,0.68)';
          rCtx.fillRect(x, y, nw, h);
          rCtx.strokeStyle = isSel ? '#fde68a' : '#86efac';
          rCtx.lineWidth = isSel ? 2 : 1.2;
          rCtx.strokeRect(x, y, nw, h);
          if (n.lyric) {
            rCtx.fillStyle = '#052e16';
            rCtx.font = '14px "Noto Sans TC", sans-serif';
            rCtx.fillText(n.lyric, x + 3, y + h - 2);
          }
        });
      }

      // Suggested / uncertain cross-referenced candidate notes (amber/gold)
      if (visibleLayers.suggested) {
        data.notes.forEach(n => {
          if (n.layer !== 'suggested') return;
          if (n.endBeat < viewLeftBeat - 0.5 || n.startBeat > rightBeat + 0.5) return;
          const y = midiToY(n.midi) + 1;
          if (y + ROW_H < RULER_H || y > vh) return;
          const x = beatToX(n.startBeat);
          const nw = Math.max(10, (n.endBeat - n.startBeat) * BEAT_W - 1);
          const h = Math.max(8, ROW_H - 3);
          const isSel = n.id === selectedId || selectedIds.has(n.id);
          rCtx.save();
          if (!n.isLead) rCtx.setLineDash([4, 3]);
          rCtx.fillStyle = n.isLead ? 'rgba(251,191,36,0.92)' : 'rgba(251,191,36,0.42)';
          rCtx.fillRect(x, y, nw, h);
          rCtx.strokeStyle = isSel ? '#ffffff' : '#fcd34d';
          rCtx.lineWidth = isSel ? 2.2 : 1.4;
          rCtx.strokeRect(x, y, nw, h);
          rCtx.restore();
          if (n.lyric) {
            rCtx.fillStyle = n.isLead ? '#422006' : '#fef3c7';
            rCtx.font = '14px "Noto Sans TC", sans-serif';
            rCtx.fillText(n.lyric, x + 3, y + h - 3);
          }
        });
      }

      // Rubber-band box selection overlay
      if (drag && drag.mode === 'box') {
        const bx = Math.min(drag.startX, drag.curX);
        const by = Math.min(drag.startY, drag.curY);
        const bw = Math.abs(drag.curX - drag.startX);
        const bh = Math.abs(drag.curY - drag.startY);
        rCtx.fillStyle = 'rgba(96, 165, 250, 0.16)';
        rCtx.fillRect(bx, by, bw, bh);
        rCtx.strokeStyle = '#60a5fa';
        rCtx.lineWidth = 1.5;
        rCtx.strokeRect(bx, by, bw, bh);
      }

      // 5. Ruler & Chord strip on top
      rCtx.fillStyle = '#181c26';
      rCtx.fillRect(0, 0, vw, RULER_H);
      rCtx.strokeStyle = 'rgba(255,255,255,0.14)';
      rCtx.beginPath();
      rCtx.moveTo(0, RULER_H);
      rCtx.lineTo(vw, RULER_H);
      rCtx.stroke();

      for (let b = Math.floor(b0); b <= Math.ceil(rightBeat); b++) {
        if (b % 4 === 0) {
          const x = beatToX(b);
          rCtx.fillStyle = '#bfdbfe';
          rCtx.font = 'bold 11px system-ui, sans-serif';
          rCtx.fillText(`M${String(Math.floor(b / 4) + 1).padStart(2, '0')}`, x + 4, 15);
        }
      }
      (data.chords || []).forEach(ch => {
        if (ch.startBeat > rightBeat || ch.endBeat < viewLeftBeat) return;
        const x = beatToX(ch.startBeat);
        rCtx.fillStyle = '#fde68a';
        rCtx.font = 'bold 12px system-ui, sans-serif';
        rCtx.fillText(ch.label, x + 4, 32);
      });

      if (loopOn && loopEndBeat > loopStartBeat) {
        const lx0 = beatToX(loopStartBeat);
        const lx1 = beatToX(loopEndBeat);
        rCtx.fillStyle = 'rgba(52, 211, 153, 0.20)';
        rCtx.fillRect(lx0, 0, Math.max(2, lx1 - lx0), RULER_H);
      }

      // 6. Prominent draggable Playhead with triangle handle
      const px = beatToX(curBeat);
      if (px >= -10 && px <= vw + 10) {
        rCtx.strokeStyle = '#34d399';
        rCtx.lineWidth = 2.5;
        rCtx.beginPath();
        rCtx.moveTo(px, 0);
        rCtx.lineTo(px, vh);
        rCtx.stroke();
        // Top triangle handle
        rCtx.fillStyle = '#34d399';
        rCtx.beginPath();
        rCtx.moveTo(px - 8, 0);
        rCtx.lineTo(px + 8, 0);
        rCtx.lineTo(px, 14);
        rCtx.closePath();
        rCtx.fill();
      }

      const leads = data.notes.filter(n => n.isLead).length;
      const lyrs = data.notes.filter(n => n.isLead && (n.lyric || '').trim()).length;
      document.getElementById('leadCount').textContent = `主唱音：${leads} · 已填詞：${lyrs}`;
      drawWave();
    }

    function hitTestNote(mx, my) {
      if (!data || my < RULER_H) return null;
      const order = ['suggested', 'game', 'voice', 'guitar', 'bass', 'other'];
      for (const lyr of order) {
        if (!visibleLayers[lyr]) continue;
        for (let i = data.notes.length - 1; i >= 0; i--) {
          const n = data.notes[i];
          if (n.layer !== lyr) continue;
          const x0 = beatToX(n.startBeat);
          const x1 = x0 + Math.max(10, (n.endBeat - n.startBeat) * BEAT_W);
          const y0 = midiToY(n.midi);
          const y1 = y0 + ROW_H;
          if (mx >= x0 && mx <= x1 && my >= y0 && my <= y1) {
            return { note: n, onRightEdge: (lyr === 'voice' || lyr === 'suggested' || lyr === 'game') && (mx >= x1 - RESIZE_EDGE_PX) };
          }
        }
      }
      return null;
    }

    function updateSelectedBar() {
      const n = data?.notes.find(x => x.id === selectedId);
      const hasSel = Boolean(n);
      document.getElementById('toggleLeadBtn').disabled = !hasSel;
      document.getElementById('flatBtn').disabled = !hasSel;
      document.getElementById('sharpBtn').disabled = !hasSel;
      document.getElementById('delBtn').disabled = !hasSel;
      document.getElementById('pullLyrBtn').disabled = !(hasSel && n.isLead);
      document.getElementById('pushLyrBtn').disabled = !(hasSel && n.isLead);
      // Allow typing a lyric on ANY selected note (e.g. suggested/harmony) to confirm it as lead
      lyricIn.disabled = !hasSel;
      if (!n) {
        document.getElementById('selInfo').textContent = '點音符試聽選取｜空白處雙擊＝新增主唱音';
        lyricIn.value = '';
        return;
      }
      const bar = Math.floor(n.startBeat / 4) + 1;
      const bt = (n.startBeat % 4) + 1;
      const dur = (n.endBeat - n.startBeat).toFixed(2);
      document.getElementById('selInfo').textContent = `M${String(bar).padStart(2,'0')}.${bt.toFixed(1)} · ${midiToLabel(n.midi)} · ${dur}拍 · ${n.isLead ? '主唱✓' : '和聲/略過'}`;
      lyricIn.value = n.lyric || '';
    }

    function setPlayheadBeat(b) {
      curBeat = Math.max(0, Math.min((data?.totalBeats || 400), b));
      const spb = 60.0 / (data?.bpm || 124);
      player.currentTime = Math.max(0, curBeat * spb + audioOffsetSec);
      triggeredIds.clear();
      drawAll();
    }

    // Pointer interactions: playhead drag, move note, resize note edge
    rollCanvas.addEventListener('mousedown', (e) => {
      if (!data) return;
      const rect = rollCanvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const px = beatToX(curBeat);

      // Click on chord strip inside the ruler (20px..RULER_H) -> edit/add/delete chord!
      if (my >= 20 && my <= RULER_H) {
        const clickBeat = Math.max(0, xToBeat(mx));
        const chords = data.chords || [];
        const existingIdx = chords.findIndex(ch => clickBeat >= ch.startBeat && clickBeat < ch.endBeat);
        const curLbl = existingIdx >= 0 ? chords[existingIdx].label : '';
        const input = window.prompt(
          existingIdx >= 0
            ? `修改和弦（留空則刪除「${curLbl}」）:`
            : `在第 ${(Math.floor(clickBeat / 4) + 1)} 小節新增和弦（例如 F、Dm、Bb、C7）:`,
          curLbl
        );
        if (input === null) return;
        const trimmed = input.trim();
        pushUndo();
        if (!trimmed) {
          if (existingIdx >= 0) {
            chords.splice(existingIdx, 1);
            showToast(`已刪除和弦 ${curLbl}`);
          }
        } else {
          const parsed = parseChordInput(trimmed);
          if (!parsed) {
            showToast('無法辨識和弦名稱（範例：F、Dm、Bb、C7）', true);
            return;
          }
          if (existingIdx >= 0) {
            chords[existingIdx].rootPc = parsed.rootPc;
            chords[existingIdx].quality = parsed.quality;
            chords[existingIdx].label = parsed.label;
            showToast(`和弦已改為 ${parsed.label}`);
          } else {
            const st = Math.floor(clickBeat / 2) * 2;
            chords.push({ startBeat: st, endBeat: st + 2, rootPc: parsed.rootPc, quality: parsed.quality, label: parsed.label });
            chords.sort((a, b) => a.startBeat - b.startBeat);
            showToast(`已新增和弦 ${parsed.label}`);
          }
        }
        data.chords = chords;
        drawAll();
        return;
      }

      // Only grab playhead from the top RULER strip so it never blocks note editing!
      if (my <= RULER_H) {
        drag = { mode: 'playhead' };
        setPlayheadBeat(xToBeat(mx));
        return;
      }

      const hit = hitTestNote(mx, my);
      if (hit) {
        const n = hit.note;
        if (e.shiftKey) {
          if (selectedIds.has(n.id)) selectedIds.delete(n.id);
          else selectedIds.add(n.id);
          selectedId = n.id;
        } else if (!selectedIds.has(n.id)) {
          selectedIds.clear();
          selectedIds.add(n.id);
          selectedId = n.id;
        } else {
          selectedId = n.id;
        }
        updateSelectedBar();
        playTone(n.midi, 0.22, 0.20);
        if (n.layer === 'voice' || n.layer === 'game' || n.layer === 'suggested') {
          activeEditLayer = n.layer;
          document.getElementById('editLayerSel').value = activeEditLayer;
          pushUndo();
          if (hit.onRightEdge && selectedIds.size <= 1) {
            // Find an immediately following note in the same layer to link legatowise
            let linkedNext = null;
            if (linkTail) {
              let bestGap = 0.36;
              for (const other of data.notes) {
                if (other.id === n.id || other.layer !== n.layer) continue;
                const gap = other.startBeat - n.endBeat;
                if (gap >= -0.25 && gap < bestGap && other.endBeat > n.startBeat + 0.5) {
                  bestGap = gap;
                  linkedNext = other;
                }
              }
            }
            drag = {
              mode: 'resize',
              note: n,
              origStartBeat: n.startBeat,
              origEndBeat: n.endBeat,
              linkedNext,
              nextOrigEndBeat: linkedNext ? linkedNext.endBeat : null,
            };
          } else {
            const group = data.notes
              .filter(item => selectedIds.has(item.id) && (item.layer === 'voice' || item.layer === 'game' || item.layer === 'suggested'))
              .map(item => ({ note: item, origStart: item.startBeat, origEnd: item.endBeat, origMidi: item.midi }));
            drag = {
              mode: 'moveGroup',
              group,
              startX: mx,
              startY: my,
              anchorOrigMidi: n.midi,
              lastPlayedMidi: n.midi,
            };
          }
        }
        drawAll();
      } else {
        if (!e.shiftKey) selectedIds.clear();
        selectedId = null;
        drag = { mode: 'box', startX: mx, startY: my, curX: mx, curY: my };
        updateSelectedBar();
        drawAll();
      }
    });

    window.addEventListener('mousemove', (e) => {
      if (!data) return;
      const rect = rollCanvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;

      if (!drag) {
        if (my <= RULER_H) { rollCanvas.style.cursor = 'ew-resize'; return; }
        const hit = hitTestNote(mx, my);
        if (hit && hit.onRightEdge) rollCanvas.style.cursor = 'ew-resize';
        else if (hit && (hit.note.layer === 'voice' || hit.note.layer === 'game' || hit.note.layer === 'suggested')) rollCanvas.style.cursor = 'grab';
        else rollCanvas.style.cursor = 'crosshair';
        return;
      }

      if (drag.mode === 'box') {
        drag.curX = mx;
        drag.curY = my;
        const bx0 = Math.min(drag.startX, mx), bx1 = Math.max(drag.startX, mx);
        const by0 = Math.min(drag.startY, my), by1 = Math.max(drag.startY, my);
        const bStart = xToBeat(bx0), bEnd = xToBeat(bx1);
        const mHi = yToMidi(by0), mLo = yToMidi(by1);
        selectedIds.clear();
        data.notes.forEach(item => {
          const isVocal = item.layer === 'voice' || item.layer === 'game' || item.layer === 'suggested';
          if ((boxSelectAllLayers || isVocal) && visibleLayers[item.layer]) {
            if (item.endBeat >= bStart && item.startBeat <= bEnd && item.midi >= mLo && item.midi <= mHi) {
              selectedIds.add(item.id);
              selectedId = item.id;
            }
          }
        });
        drawAll();
        return;
      }
      if (drag.mode === 'playhead') {
        setPlayheadBeat(xToBeat(mx));
        return;
      }
      if (drag.mode === 'resize') {
        const minEnd = drag.origStartBeat + 0.25;
        const maxEnd = drag.linkedNext ? Math.max(minEnd, drag.nextOrigEndBeat - 0.25) : Infinity;
        const rawEnd = Math.round(xToBeat(mx) * 4) / 4;
        const snappedEnd = Math.max(minEnd, Math.min(maxEnd, rawEnd));
        drag.note.endBeat = Number(snappedEnd.toFixed(3));
        if (drag.linkedNext) {
          drag.linkedNext.startBeat = Number(snappedEnd.toFixed(3));
        }
        updateSelectedBar();
        drawAll();
        return;
      }
      if (drag.mode === 'moveGroup') {
        const dBeats = Math.round(((mx - drag.startX) / BEAT_W) * 4) / 4;
        const dRows = Math.round((drag.startY - my) / ROW_H);
        drag.group.forEach(g => {
          const dur = g.origEnd - g.origStart;
          const ns = Math.max(0, g.origStart + dBeats);
          g.note.startBeat = Number(ns.toFixed(3));
          g.note.endBeat = Number((ns + dur).toFixed(3));
          g.note.midi = stepScaleMidi(g.origMidi, dRows);
        });
        const newAnchorMidi = stepScaleMidi(drag.anchorOrigMidi, dRows);
        if (newAnchorMidi !== drag.lastPlayedMidi) {
          drag.lastPlayedMidi = newAnchorMidi;
          playTone(newAnchorMidi, 0.14, 0.18);
        }
        updateSelectedBar();
        drawAll();
      }
    });

    window.addEventListener('mouseup', () => {
      if (drag && drag.mode === 'box' && selectedIds.size > 0) {
        updateSelectedBar();
        showToast(`已框選 ${selectedIds.size} 顆音符（可直接整批拖曳或按 Del 刪除）`);
      }
      drag = null;
      drawAll();
    });

    // Double-click: empty space = ADD new Lead Vocal note; existing note = toggle Lead/Harmony
    rollCanvas.addEventListener('dblclick', (e) => {
      if (!data) return;
      const rect = rollCanvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      if (my <= RULER_H) return;
      const hit = hitTestNote(mx, my);
      pushUndo();
      if (hit) {
        hit.note.isLead = !hit.note.isLead;
        selectedId = hit.note.id;
        updateSelectedBar();
        drawAll();
        return;
      }
      // Create new note on the active working layer, snapped to 1/4 beat (0.5 beat duration)
      const targetLayer = visibleLayers[activeEditLayer] ? activeEditLayer : (visibleLayers.game ? 'game' : (visibleLayers.voice ? 'voice' : 'suggested'));
      const st = Math.max(0, Math.round(xToBeat(mx) * 4) / 4);
      const midi = Math.max(MIN_MIDI, Math.min(MAX_MIDI, yToMidi(my)));
      const newNote = {
        id: nextNewId++,
        layer: targetLayer,
        midi,
        startBeat: Number(st.toFixed(3)),
        endBeat: Number((st + 0.5).toFixed(3)),
        isLead: targetLayer !== 'suggested',
        lyric: '',
      };
      data.notes.push(newNote);
      selectedIds.clear();
      selectedIds.add(newNote.id);
      selectedId = newNote.id;
      playTone(midi, 0.24, 0.22);
      updateSelectedBar();
      drawAll();
      lyricIn.focus();
      const lyrName = targetLayer === 'game' ? 'GAME' : (targetLayer === 'suggested' ? '建議' : 'MuScriptor');
      showToast(`已在「${lyrName}」新增音符 ${midiToLabel(midi)}`);
    });

    // Mouse wheel: Ctrl+wheel = horizontal zoom, vertical scroll = pitch, shift+wheel/horiz = time
    function handleRollWheel(e) {
      e.preventDefault();
      if (e.ctrlKey || e.metaKey) {
        const rect = viewport.getBoundingClientRect();
        const mx = Math.max(0, e.clientX - rect.left);
        const anchorBeat = xToBeat(mx);
        const factor = e.deltaY < 0 ? 1.18 : 0.85;
        const nextW = Math.max(24, Math.min(180, Math.round(BEAT_W * factor)));
        if (nextW === BEAT_W) return;
        BEAT_W = nextW;
        hspacer.style.width = `${Math.ceil((((data?.totalBeats || 420) + 12) * BEAT_W))}px`;
        viewLeftBeat = Math.max(0, anchorBeat - mx / BEAT_W);
        hscroll.scrollLeft = Math.max(0, viewLeftBeat * BEAT_W);
        drawAll();
        return;
      }
      if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
        const dx = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
        hscroll.scrollLeft = Math.max(0, hscroll.scrollLeft + dx);
      } else {
        const step = -Math.sign(e.deltaY);
        viewTopMidi = scaleOnly
          ? stepScaleMidi(snapMidiToScale(viewTopMidi), step)
          : Math.max(MIN_MIDI + 12, Math.min(MAX_MIDI, viewTopMidi + step));
        drawAll();
      }
    }
    viewport.addEventListener('wheel', handleRollWheel, { passive: false });
    waveCanvas.addEventListener('wheel', handleRollWheel, { passive: false });

    function shiftGameLayer(deltaBeats) {
      if (!data) return;
      pushUndo();
      let count = 0;
      data.notes.forEach(n => {
        if (n.layer === 'game') {
          n.startBeat = Number(Math.max(0, n.startBeat + deltaBeats).toFixed(3));
          n.endBeat = Number(Math.max(0.25, n.endBeat + deltaBeats).toFixed(3));
          count++;
        }
      });
      drawAll();
      showToast(`GAME 圖層已移動 ${deltaBeats > 0 ? '+' : ''}${deltaBeats} 拍（${count} 音）`);
    }
    document.getElementById('gameBackBtn').addEventListener('click', () => shiftGameLayer(-0.5));
    document.getElementById('gameFwdBtn').addEventListener('click', () => shiftGameLayer(0.5));
    document.getElementById('zoomOutBtn').addEventListener('click', () => {
      BEAT_W = Math.max(24, BEAT_W - 12);
      hspacer.style.width = `${Math.ceil((((data?.totalBeats || 420) + 12) * BEAT_W))}px`;
      hscroll.scrollLeft = Math.max(0, viewLeftBeat * BEAT_W);
      drawAll();
    });
    document.getElementById('zoomInBtn').addEventListener('click', () => {
      BEAT_W = Math.min(150, BEAT_W + 12);
      hspacer.style.width = `${Math.ceil((((data?.totalBeats || 420) + 12) * BEAT_W))}px`;
      hscroll.scrollLeft = Math.max(0, viewLeftBeat * BEAT_W);
      drawAll();
    });
    document.getElementById('vZoomOutBtn').addEventListener('click', () => {
      ROW_H = Math.max(11, ROW_H - 3);
      drawAll();
    });
    document.getElementById('vZoomInBtn').addEventListener('click', () => {
      ROW_H = Math.min(36, ROW_H + 3);
      drawAll();
    });

    hscroll.addEventListener('scroll', () => {
      viewLeftBeat = hscroll.scrollLeft / BEAT_W;
      drawAll();
    });

    // Lyric reallocation (ripple push / pull across Lead Vocal notes!)
    function getSortedLeads() {
      return data.notes.filter(n => n.isLead).sort((a, b) => a.startBeat - b.startBeat);
    }

    function shiftLyrics(dir) {
      const leads = getSortedLeads();
      const idx = leads.findIndex(n => n.id === selectedId);
      if (idx < 0) return;
      pushUndo();
      if (dir > 0) {
        // Push right: insert blank at idx
        for (let i = leads.length - 1; i > idx; i--) {
          leads[i].lyric = leads[i - 1].lyric || '';
        }
        leads[idx].lyric = '';
      } else {
        // Pull left: remove idx and pull following lyrics left
        for (let i = idx; i < leads.length - 1; i++) {
          leads[i].lyric = leads[i + 1].lyric || '';
        }
        leads[leads.length - 1].lyric = '';
      }
      updateSelectedBar();
      drawAll();
    }

    document.getElementById('pullLyrBtn').addEventListener('click', () => shiftLyrics(-1));
    document.getElementById('pushLyrBtn').addEventListener('click', () => shiftLyrics(1));
    document.getElementById('undoBtn').addEventListener('click', doUndo);

    function nudgeSemitone(delta) {
      if (!data) return;
      const targets = selectedIds.size > 0
        ? data.notes.filter(n => selectedIds.has(n.id))
        : (selectedId !== null ? data.notes.filter(n => n.id === selectedId) : []);
      if (!targets.length) return;
      pushUndo();
      targets.forEach(n => {
        n.midi = Math.max(MIN_MIDI, Math.min(MAX_MIDI, n.midi + delta));
      });
      const sample = targets[0];
      playTone(sample.midi, 0.2, 0.22);
      updateSelectedBar();
      drawAll();
      const noteTag = midiToLabel(sample.midi);
      const outTag = isInScale(sample.midi) ? '' : '（調外臨時音）';
      showToast(`${delta < 0 ? '♭' : '♯'} 已調整為 ${noteTag}${outTag}`);
    }

    document.getElementById('flatBtn').addEventListener('click', () => nudgeSemitone(-1));
    document.getElementById('sharpBtn').addEventListener('click', () => nudgeSemitone(1));
    document.getElementById('selectAllLayersBtn').addEventListener('click', (e) => {
      boxSelectAllLayers = !boxSelectAllLayers;
      e.target.classList.toggle('active', boxSelectAllLayers);
      showToast(boxSelectAllLayers ? '⬚ 框選模式：包含所有可見圖層（結他/Bass/鋼琴弦樂）' : '⬚ 框選模式：僅限人聲圖層');
    });
    document.getElementById('linkTailBtn').addEventListener('click', (e) => {
      linkTail = !linkTail;
      e.target.classList.toggle('active', linkTail);
      showToast(linkTail ? '🧲 連動尾音：開啟（拉尾音自動推拉下一顆音）' : '連動尾音：關閉（可自由留休止符）');
    });
    document.getElementById('scaleOnlyBtn').addEventListener('click', (e) => {
      scaleOnly = !scaleOnly;
      e.target.classList.toggle('active', scaleOnly);
      if (scaleOnly) viewTopMidi = snapMidiToScale(viewTopMidi);
      drawAll();
      showToast(scaleOnly ? '已切換為：只顯示調內音（F 大調）' : '已切換為：顯示完整半音階');
    });

    document.getElementById('toggleLeadBtn').addEventListener('click', () => {
      const n = data?.notes.find(x => x.id === selectedId);
      if (!n) return;
      pushUndo();
      n.isLead = !n.isLead;
      updateSelectedBar();
      drawAll();
    });

    function deleteSelected() {
      if (selectedIds.size > 0) {
        pushUndo();
        const cnt = selectedIds.size;
        data.notes = data.notes.filter(n => !selectedIds.has(n.id));
        selectedIds.clear();
        selectedId = null;
        updateSelectedBar();
        drawAll();
        showToast(`已刪除 ${cnt} 顆音符`);
        return;
      }
      const idx = data?.notes.findIndex(x => x.id === selectedId);
      if (idx === undefined || idx < 0) return;
      pushUndo();
      data.notes.splice(idx, 1);
      selectedId = null;
      updateSelectedBar();
      drawAll();
      showToast('已刪除音符');
    }
    document.getElementById('delBtn').addEventListener('click', deleteSelected);

    lyricIn.addEventListener('input', () => {
      const n = data?.notes.find(x => x.id === selectedId);
      if (!n) return;
      n.lyric = lyricIn.value;
      // Typing a word confirms the note as part of the lead vocal!
      if (n.lyric.trim()) n.isLead = true;
      updateSelectedBar();
      drawAll();
    });

    function jumpLead(dir) {
      const leads = getSortedLeads();
      if (!leads.length) return;
      let idx = leads.findIndex(n => n.id === selectedId);
      idx = idx < 0 ? 0 : Math.max(0, Math.min(leads.length - 1, idx + dir));
      const target = leads[idx];
      selectedId = target.id;
      updateSelectedBar();
      playTone(target.midi, 0.2, 0.2);
      const vw = viewport.clientWidth;
      if (beatToX(target.startBeat) < 40 || beatToX(target.startBeat) > vw - 100) {
        hscroll.scrollLeft = Math.max(0, (target.startBeat - 4) * BEAT_W);
      }
      drawAll();
      lyricIn.focus();
      lyricIn.select();
    }

    document.getElementById('prevLeadBtn').addEventListener('click', () => jumpLead(-1));
    document.getElementById('nextLeadBtn').addEventListener('click', () => jumpLead(1));
    lyricIn.addEventListener('keydown', (e) => {
      if (e.key === 'Tab') { e.preventDefault(); jumpLead(e.shiftKey ? -1 : 1); }
    });

    function stopPlay() {
      isPlaying = false;
      player.pause();
      if (rafId) cancelAnimationFrame(rafId);
      rafId = null;
      document.getElementById('playBtn').textContent = '▶ 播放';
    }

    function tickPlay() {
      if (!isPlaying) return;
      const spb = 60.0 / (data.bpm || 124);
      if (audioOn) {
        curBeat = Math.max(0, (player.currentTime - audioOffsetSec) / spb);
      } else {
        ensureAudioCtx();
        curBeat = playStartBeat + ((audioCtx.currentTime - playStartCtx) * playbackSpeed) / spb;
      }
      if (loopOn && loopEndBeat > loopStartBeat && curBeat >= loopEndBeat) {
        setPlayheadBeat(loopStartBeat);
        triggeredIds.clear();
        ensureAudioCtx();
        playStartBeat = loopStartBeat;
        playStartCtx = audioCtx.currentTime;
      }
      if (synthOn) {
        data.notes.forEach(n => {
          if (!visibleLayers[n.layer]) return;
          if (n.layer === 'voice' && !n.isLead) return;
          if (!triggeredIds.has(n.id) && curBeat >= n.startBeat && curBeat < n.startBeat + 0.6) {
            triggeredIds.add(n.id);
            const dur = Math.min(0.8, Math.max(0.12, (n.endBeat - n.startBeat) * spb / playbackSpeed));
            if (n.layer === 'voice') playTone(n.midi, dur, 0.22 * mixerGains.voice, 'triangle');
            else if (n.layer === 'game') playTone(n.midi, dur, 0.16 * mixerGains.game, 'sine');
            else if (n.layer === 'suggested') playTone(n.midi, dur, 0.14 * mixerGains.suggested, 'triangle');
            else if (n.layer === 'bass') playTone(n.midi, dur, 0.10 * mixerGains.bass, 'sine');
            else if (n.layer === 'guitar') playTone(n.midi, Math.min(0.28, dur), 0.045 * mixerGains.guitar, 'triangle');
            else playTone(n.midi, dur, 0.055 * mixerGains.other, 'triangle');
          }
        });
      }
      const px = beatToX(curBeat);
      if (px > viewport.clientWidth * 0.85 || px < 0) {
        hscroll.scrollLeft = Math.max(0, (curBeat - 2) * BEAT_W);
      }
      drawAll();
      rafId = requestAnimationFrame(tickPlay);
    }

    function startPlay() {
      if (!data) return;
      ensureAudioCtx();
      isPlaying = true;
      triggeredIds.clear();
      const spb = 60.0 / (data.bpm || 124);
      playStartBeat = curBeat;
      playStartCtx = audioCtx.currentTime;
      if (audioOn) {
        player.muted = false;
        player.playbackRate = playbackSpeed;
        player.currentTime = Math.max(0, curBeat * spb + audioOffsetSec);
        player.play().catch(() => {});
      } else {
        player.pause();
      }
      document.getElementById('playBtn').textContent = '⏸ 暫停';
      rafId = requestAnimationFrame(tickPlay);
    }

    document.getElementById('audioMuteBtn').addEventListener('click', (e) => {
      audioOn = !audioOn;
      e.target.classList.toggle('active', audioOn);
      e.target.textContent = audioOn ? '🔊 音訊' : '🔇 靜音';
      player.muted = !audioOn;
      if (!audioOn) {
        player.pause();
        if (isPlaying) {
          ensureAudioCtx();
          playStartBeat = curBeat;
          playStartCtx = audioCtx.currentTime;
        }
      } else if (isPlaying) {
        const spb = 60.0 / (data.bpm || 124);
        player.playbackRate = playbackSpeed;
        player.currentTime = Math.max(0, curBeat * spb + audioOffsetSec);
        player.play().catch(() => {});
      }
    });
    document.getElementById('bpmIn').addEventListener('input', (e) => {
      const v = parseFloat(e.target.value);
      if (!data || isNaN(v) || v < 40 || v > 260) return;
      data.bpm = Number(v.toFixed(2));
      drawWave();
      drawAll();
    });

    document.getElementById('tapBpmBtn').addEventListener('click', () => {
      const now = performance.now();
      if (tapTimes.length && now - tapTimes[tapTimes.length - 1] > 2500) tapTimes = [];
      tapTimes.push(now);
      if (tapTimes.length > 8) tapTimes.shift();
      if (tapTimes.length >= 2) {
        const diffs = [];
        for (let i = 1; i < tapTimes.length; i++) diffs.push(tapTimes[i] - tapTimes[i - 1]);
        const avgMs = diffs.reduce((a, b) => a + b, 0) / diffs.length;
        const est = Math.max(40, Math.min(260, Number((60000 / avgMs).toFixed(1))));
        if (data) {
          data.bpm = est;
          document.getElementById('bpmIn').value = est;
          drawWave();
          drawAll();
        }
        showToast(`Tap BPM：${est}（${tapTimes.length} 下）`);
      } else {
        showToast('繼續跟著節拍點 Tap...');
      }
    });

    document.getElementById('loopBtn').addEventListener('click', (e) => {
      loopOn = !loopOn;
      if (loopOn && data) {
        const sel = data.notes.filter(n => selectedIds.has(n.id));
        if (sel.length > 0) {
          loopStartBeat = Math.floor(Math.min(...sel.map(n => n.startBeat)) / 4) * 4;
          loopEndBeat = Math.ceil(Math.max(...sel.map(n => n.endBeat)) / 4) * 4;
        } else {
          loopStartBeat = Math.floor(curBeat / 4) * 4;
          loopEndBeat = loopStartBeat + 4;
        }
        const m0 = Math.floor(loopStartBeat / 4) + 1;
        const m1 = Math.floor((loopEndBeat - 0.01) / 4) + 1;
        showToast(`🔁 已循環 M${String(m0).padStart(2,'0')}–M${String(m1).padStart(2,'0')}`);
      } else {
        showToast('已關閉循環播放');
      }
      e.target.classList.toggle('active', loopOn);
      drawAll();
    });

    function applyAudioOffset(val) {
      audioOffsetSec = Number(Number(val).toFixed(3));
      document.getElementById('audioOffIn').value = audioOffsetSec;
      if (data) data.audioOffsetSec = audioOffsetSec;
      if (isPlaying && audioOn && data) {
        const spb = 60.0 / (data.bpm || 124);
        player.currentTime = Math.max(0, curBeat * spb + audioOffsetSec);
      }
      drawWave();
      showToast(`波形／音訊偏移：${audioOffsetSec.toFixed(3)}s`);
    }

    document.getElementById('audioOffIn').addEventListener('input', (e) => {
      applyAudioOffset(parseFloat(e.target.value) || 0);
    });
    document.getElementById('waveBackBeatBtn').addEventListener('click', () => {
      const spb = 60.0 / (data?.bpm || 124);
      applyAudioOffset(audioOffsetSec - spb);
    });
    document.getElementById('waveFwdBeatBtn').addEventListener('click', () => {
      const spb = 60.0 / (data?.bpm || 124);
      applyAudioOffset(audioOffsetSec + spb);
    });
    document.getElementById('waveBackFineBtn').addEventListener('click', () => applyAudioOffset(audioOffsetSec - 0.02));
    document.getElementById('waveFwdFineBtn').addEventListener('click', () => applyAudioOffset(audioOffsetSec + 0.02));

    document.getElementById('editLayerSel').addEventListener('change', (e) => {
      activeEditLayer = e.target.value;
      if (!visibleLayers[activeEditLayer]) {
        visibleLayers[activeEditLayer] = true;
        document.querySelectorAll(`.layer-btn[data-layer="${activeEditLayer}"]`).forEach(b => b.classList.add('active'));
        drawAll();
      }
      showToast(`雙擊新增圖層：${activeEditLayer}`);
    });

    function setPanValues(aPan, mPan) {
      ensureAudioCtx();
      if (audioPanNode) audioPanNode.pan.value = aPan;
      if (midiPanNode) midiPanNode.pan.value = mPan;
      document.getElementById('audioPanIn').value = aPan;
      document.getElementById('midiPanIn').value = mPan;
    }

    document.getElementById('audioPanIn').addEventListener('input', (e) => {
      ensureAudioCtx();
      if (audioPanNode) audioPanNode.pan.value = parseFloat(e.target.value) || 0;
      lrSplitOn = false;
      document.getElementById('lrSplitBtn').classList.remove('active');
    });
    document.getElementById('midiPanIn').addEventListener('input', (e) => {
      ensureAudioCtx();
      if (midiPanNode) midiPanNode.pan.value = parseFloat(e.target.value) || 0;
      lrSplitOn = false;
      document.getElementById('lrSplitBtn').classList.remove('active');
    });
    document.getElementById('lrSplitBtn').addEventListener('click', (e) => {
      lrSplitOn = !lrSplitOn;
      e.target.classList.toggle('active', lrSplitOn);
      if (lrSplitOn) {
        setPanValues(-0.85, 0.85);
        showToast('🎧 已切換：原曲在左耳 / MIDI 在右耳');
      } else {
        setPanValues(0, 0);
        showToast('已恢復置中 (L/R = 0)');
      }
    });

    document.getElementById('playBtn').addEventListener('click', () => isPlaying ? stopPlay() : startPlay());
    document.getElementById('stopBtn').addEventListener('click', () => { stopPlay(); setPlayheadBeat(0); hscroll.scrollLeft = 0; });
    document.getElementById('speedSel').addEventListener('change', (e) => {
      playbackSpeed = parseFloat(e.target.value) || 1.0;
      player.playbackRate = playbackSpeed;
    });
    document.getElementById('synthBtn').addEventListener('click', (e) => {
      synthOn = !synthOn;
      e.target.classList.toggle('active', synthOn);
    });

    document.querySelectorAll('#audioBtns button').forEach(btn => {
      btn.addEventListener('click', () => {
        activeTrack = btn.dataset.track;
        document.querySelectorAll('#audioBtns button').forEach(b => b.classList.toggle('active', b.dataset.track === activeTrack));
        const t = player.currentTime || 0;
        const wasPlaying = isPlaying;
        player.src = `/audio/${activeTrack}`;
        loadPeaks(activeTrack);
        player.addEventListener('loadedmetadata', () => {
          player.currentTime = t;
          player.playbackRate = playbackSpeed;
          if (wasPlaying) player.play().catch(() => {});
        }, { once: true });
      });
    });

    document.querySelectorAll('.layer-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        const lyr = btn.dataset.layer;
        visibleLayers[lyr] = !visibleLayers[lyr];
        btn.classList.toggle('active', visibleLayers[lyr]);
        drawAll();
      });
    });

    async function saveState() {
      const resp = await fetch('/api/save', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data),
      });
      if (resp.ok) showToast('✓ 已儲存進度！');
      else showToast('儲存失敗', true);
      return resp.ok;
    }

    document.getElementById('mixerBtn').addEventListener('click', (e) => {
      const panel = document.getElementById('mixerPanel');
      const open = panel.classList.toggle('open');
      e.target.classList.toggle('active', open);
    });
    document.getElementById('mixVolAudio').addEventListener('input', (e) => {
      const v = parseFloat(e.target.value);
      mixerGains.audio = isNaN(v) ? 1 : v;
      player.volume = mixerGains.audio;
    });
    [
      ['mixVolGame', 'game'], ['mixVolVoice', 'voice'], ['mixVolSug', 'suggested'],
      ['mixVolGuitar', 'guitar'], ['mixVolBass', 'bass'], ['mixVolOther', 'other'],
    ].forEach(([elId, key]) => {
      document.getElementById(elId).addEventListener('input', (e) => {
        const v = parseFloat(e.target.value);
        mixerGains[key] = isNaN(v) ? 1 : v;
      });
    });
    function applyLayerPreset(map) {
      Object.entries(map).forEach(([k, v]) => {
        visibleLayers[k] = v;
        document.querySelectorAll(`.layer-btn[data-layer="${k}"]`).forEach(b => b.classList.toggle('active', v));
      });
      drawAll();
    }
    document.getElementById('mixVocalOnlyBtn').addEventListener('click', () => {
      applyLayerPreset({ voice: true, game: true, suggested: true, guitar: false, bass: false, other: false });
      showToast('僅顯示人聲圖層');
    });
    document.getElementById('mixAllOnBtn').addEventListener('click', () => {
      applyLayerPreset({ voice: true, game: true, suggested: true, guitar: true, bass: true, other: true });
      showToast('已顯示全部圖層');
    });

    document.getElementById('saveBtn').addEventListener('click', saveState);
    const exportModal = document.getElementById('exportModal');
    const expVoltaIn = document.getElementById('expVoltaIn');
    const expVoltaGrid = document.getElementById('expVoltaGrid');
    expVoltaIn.addEventListener('change', () => {
      expVoltaGrid.style.display = expVoltaIn.checked ? 'grid' : 'none';
    });
    document.getElementById('expCloseBtn').addEventListener('click', () => { exportModal.style.display = 'none'; });
    document.getElementById('bpmHalfBtn').addEventListener('click', () => {
      if (!data) return;
      data.bpm = Number(((data.bpm || 120) / 2).toFixed(2));
      document.getElementById('bpmIn').value = data.bpm;
      drawAll();
      showToast(`BPM 已調整為 ${data.bpm}`);
    });
    document.getElementById('bpmDoubleBtn').addEventListener('click', () => {
      if (!data) return;
      data.bpm = Number(((data.bpm || 120) * 2).toFixed(2));
      document.getElementById('bpmIn').value = data.bpm;
      drawAll();
      showToast(`BPM 已調整為 ${data.bpm}`);
    });
    document.getElementById('exportBtn').addEventListener('click', () => {
      if (!data) return;
      const totalBars = Math.max(1, Math.ceil((data.totalBeats || 64) / 4));
      document.getElementById('expTitleIn').value = data.title || 'Untitled';
      document.getElementById('expKeyIn').value = String(data.keyFifths ?? -1);
      document.getElementById('expTransIn').value = '0';
      document.getElementById('expStartBarIn').value = '1';
      document.getElementById('expEndBarIn').value = String(totalBars);
      exportModal.style.display = 'flex';
    });
    document.getElementById('expConfirmBtn').addEventListener('click', async () => {
      if (!(await saveState())) return;
      const cfg = {
        title: document.getElementById('expTitleIn').value.trim() || 'Untitled',
        keyFifths: parseInt(document.getElementById('expKeyIn').value, 10) || 0,
        transpose: parseInt(document.getElementById('expTransIn').value, 10) || 0,
        startBar: parseInt(document.getElementById('expStartBarIn').value, 10) || 1,
        endBar: parseInt(document.getElementById('expEndBarIn').value, 10) || 120,
        useVolta: expVoltaIn.checked,
        restorePunct: document.getElementById('expPunctIn').checked,
        repeatStart: parseInt(document.getElementById('expRepStartIn').value, 10) || 22,
        end1Start: parseInt(document.getElementById('expE1SIn').value, 10) || 52,
        end1End: parseInt(document.getElementById('expE1EIn').value, 10) || 56,
        skipStart: parseInt(document.getElementById('expSkipSIn').value, 10) || 57,
        skipEnd: parseInt(document.getElementById('expSkipEIn').value, 10) || 86,
        end2Start: parseInt(document.getElementById('expE2SIn').value, 10) || 87,
      };
      showToast('正在匯出 MusicXML + PDF...');
      const resp = await fetch('/api/export', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(cfg),
      });
      const res = await resp.json();
      if (resp.ok) {
        exportModal.style.display = 'none';
        showToast(`✓ 已匯出 ${res.xmlName}${res.pdfName ? ' + PDF' : ''}（${res.notes} 音 / ${res.lyrics} 詞）`);
      } else {
        showToast(res.error || '匯出失敗', true);
      }
    });
    document.getElementById('expOpenMscoreBtn').addEventListener('click', async () => {
      const resp = await fetch('/api/open-musescore', { method: 'POST' });
      const res = await resp.json();
      if (resp.ok) showToast('已交給 MuseScore 開啟');
      else showToast(res.error || '無法開啟 MuseScore', true);
    });

    function copySelected() {
      if (!data) return;
      const targets = selectedIds.size > 0
        ? data.notes.filter(n => selectedIds.has(n.id))
        : (selectedId !== null ? data.notes.filter(n => n.id === selectedId) : []);
      if (targets.length === 0) {
        showToast('請先框選或點選要複製的音符', true);
        return;
      }
      const minStart = Math.min(...targets.map(n => n.startBeat));
      clipboardNotes = targets
        .map(n => ({
          layer: n.layer || 'game',
          midi: n.midi,
          relStart: Math.round((n.startBeat - minStart) * 4) / 4,
          dur: Math.max(0.25, Math.round((n.endBeat - n.startBeat) * 4) / 4),
          isLead: !!n.isLead,
          lyric: n.lyric || '',
        }))
        .sort((a, b) => a.relStart - b.relStart || b.midi - a.midi);
      document.getElementById('pasteBtn').disabled = false;
      showToast(`已複製 ${clipboardNotes.length} 顆音符（移到播放頭按 Ctrl+V 貼上）`);
    }

    function pasteAtPlayhead() {
      if (!data || clipboardNotes.length === 0) {
        showToast('剪貼簿是空的，請先按 Ctrl+C 複製音符', true);
        return;
      }
      pushUndo();
      const baseBeat = Math.max(0, Math.round(curBeat * 4) / 4);
      const newIds = [];
      let maxEnd = data.totalBeats || 0;
      clipboardNotes.forEach(cn => {
        const id = nextNewId++;
        const st = Math.round((baseBeat + cn.relStart) * 4) / 4;
        const en = Math.round((st + cn.dur) * 4) / 4;
        const fromInst = (cn.layer === 'guitar' || cn.layer === 'bass' || cn.layer === 'other');
        const dstLayer = fromInst ? (activeEditLayer || 'game') : cn.layer;
        data.notes.push({
          id,
          layer: dstLayer,
          midi: cn.midi,
          startBeat: st,
          endBeat: en,
          isLead: fromInst ? true : cn.isLead,
          lyric: cn.lyric,
        });
        newIds.push(id);
        if (en > maxEnd) maxEnd = en;
      });
      data.totalBeats = maxEnd;
      data.notes.sort((a, b) => a.startBeat - b.startBeat || b.midi - a.midi);
      selectedIds = new Set(newIds);
      selectedId = newIds[0] ?? null;
      updateSelectedBar();
      drawAll();
      const barNum = Math.floor(baseBeat / 4) + 1;
      showToast(`✓ 已在 M${String(barNum).padStart(3, '0')} (${baseBeat.toFixed(2)} 拍) 貼上 ${newIds.length} 顆音符`);
    }

    document.getElementById('copyBtn').addEventListener('click', copySelected);
    document.getElementById('pasteBtn').addEventListener('click', pasteAtPlayhead);

    document.addEventListener('keydown', (e) => {
      const mod = e.ctrlKey || e.metaKey;
      if (mod && e.key.toLowerCase() === 's') { e.preventDefault(); saveState(); return; }
      if (mod && e.key.toLowerCase() === 'z') { e.preventDefault(); doUndo(); return; }
      const tag = (e.target.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'select') return;
      if (mod && e.key.toLowerCase() === 'c') { e.preventDefault(); copySelected(); return; }
      if (mod && e.key.toLowerCase() === 'v') { e.preventDefault(); pasteAtPlayhead(); return; }
      if (e.code === 'Space') { e.preventDefault(); isPlaying ? stopPlay() : startPlay(); }
      else if (e.key === 'Tab') { e.preventDefault(); jumpLead(e.shiftKey ? -1 : 1); }
      else if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); deleteSelected(); }
    });

    window.addEventListener('resize', resizeCanvases);

    (async () => {
      const resp = await fetch('/api/data');
      data = await resp.json();
      audioOffsetSec = Number(data.audioOffsetSec || 0);
      document.getElementById('audioOffIn').value = audioOffsetSec;
      document.getElementById('bpmIn').value = Number(data.bpm || 124).toFixed(2);
      nextNewId = Math.max(10000, ...data.notes.map(n => n.id || 0)) + 1;
      player.src = '/audio/mix';
      resizeCanvases();
      hscroll.scrollLeft = Math.max(0, 46 * BEAT_W); // Jump to M12-M13!
      curBeat = 48;
      drawAll();
      loadPeaks('mix');
    })();
  </script>
</body>
</html>
"""


def _load_lyrics_units_simple(lyrics_path: Path) -> list[str]:
    if not lyrics_path.exists():
        return []
    units: list[str] = []
    for raw in lyrics_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        for part in line.split():
            for tok in split_word_to_syllables(part, 0.0, 1.0):
                cleaned = tok.text.strip("，。、！？,.!?;:；：\"'「」『』()（）[]")
                if cleaned:
                    units.append(cleaned)
    return units


def build_initial_state(mid_path: Path, lyrics_path: Path | None, key_fifths: int = -1) -> dict:
    mid = mido.MidiFile(str(mid_path))
    tpb = mid.ticks_per_beat
    bpm = 124.0
    for tr in mid.tracks:
        for msg in tr:
            if msg.type == "set_tempo":
                bpm = round(mido.tempo2bpm(msg.tempo), 2)
                break

    all_notes, harm_notes, bass_notes, voice_notes_only = [], [], [], []
    total_beats = 0.0
    nid = 1
    for tr in mid.tracks:
        t_name = " ".join(m.name for m in tr if m.type == "track_name").lower()
        if "drum" in t_name or "perc" in t_name:
            continue
        raw = read_track_notes_beats(tr, tpb)
        if not raw:
            continue
        total_beats = max(total_beats, max(n[1] for n in raw))
        layer = "voice" if "voice" in t_name else "guitar" if "guitar" in t_name else "bass" if "bass" in t_name else "other"
        if layer != "voice":
            harm_notes.extend(raw)
        if layer == "bass":
            bass_notes.extend(raw)
        for st, en, midi in raw:
            item = {"id": nid, "layer": layer, "midi": midi, "startBeat": round(st, 3), "endBeat": round(en, 3), "isLead": False, "lyric": ""}
            all_notes.append(item)
            if layer == "voice":
                voice_notes_only.append(item)
            nid += 1

    voice_notes_only.sort(key=lambda x: (x["startBeat"], -x["midi"]))
    lead_list, cur_cluster = [], []
    for n in voice_notes_only:
        if cur_cluster and abs(n["startBeat"] - cur_cluster[0]["startBeat"]) <= 0.18:
            cur_cluster.append(n)
        else:
            if cur_cluster:
                winner = max(cur_cluster, key=lambda x: x["midi"])
                winner["isLead"] = True
                lead_list.append(winner)
            cur_cluster = [n]
    if cur_cluster:
        winner = max(cur_cluster, key=lambda x: x["midi"])
        winner["isLead"] = True
        lead_list.append(winner)

    if lyrics_path and lyrics_path.exists():
        for i, u in enumerate(_load_lyrics_units_simple(lyrics_path)):
            if i >= len(lead_list):
                break
            lead_list[i]["lyric"] = u

    tonic_pc = {0: 0, -1: 5, 1: 7, 2: 2, -2: 10}.get(key_fifths, 5)
    chords_ev = compute_symbolic_chords(harm_notes, bass_notes, total_beats, bpm, tonic_pc, beats_per_window=2)
    spb = 60.0 / bpm
    chords_out = [
        {
            "startBeat": round(ch.start / spb, 2),
            "endBeat": round(ch.end / spb, 2),
            "rootPc": ch.root_pc,
            "quality": ch.quality,
            "label": PC_NAMES[ch.root_pc] + ("m" if ch.quality == "minor" else ""),
        }
        for ch in chords_ev
    ]
    return {
        "title": "【一激重奏】Frontline《On The Frontline》",
        "bpm": bpm,
        "keyFifths": key_fifths,
        "totalBeats": round(total_beats, 2),
        "audio": {
            "mix": "_work/source.wav",
            "vocals": "_work/demucs/htdemucs_ft/source/vocals.wav",
            "accompaniment": "_work/demucs/htdemucs_ft/source/no_vocals.wav",
        },
        "chords": chords_out,
        "notes": all_notes,
    }


def export_musicxml_and_pdf(data: dict, out_xml: Path) -> tuple[Path, Path | None]:
    bpm = float(data.get("bpm") or 124.0)
    spb = 60.0 / bpm
    leads = sorted([n for n in data.get("notes", []) if n.get("isLead")], key=lambda x: x["startBeat"])
    note_events = [
        NoteEvent(
            start=float(n["startBeat"]) * spb,
            end=max(float(n["startBeat"]) + 0.25, float(n["endBeat"])) * spb,
            midi=int(n["midi"]),
            lyric=(n.get("lyric") or "").strip() or None,
        )
        for n in leads
    ]
    chord_events = [
        ChordEvent(start=float(c["startBeat"]) * spb, end=float(c["endBeat"]) * spb, root_pc=int(c["rootPc"]), quality=str(c["quality"]))
        for c in data.get("chords", [])
    ]
    res = TranscriptionResult(bpm=bpm, key_fifths=int(data.get("keyFifths") or -1), key_mode="major", duration=float(data.get("totalBeats") or 16) * spb, notes=note_events, chords=chord_events, lyrics=[])
    write_musicxml(res, out_xml, title=str(data.get("title") or out_xml.stem), divisions=4)

    pdf_path: Path | None = None
    mscore = shutil.which("mscore") or shutil.which("musescore")
    if mscore:
        pdf_cand = out_xml.with_suffix(".pdf")
        subprocess.run([mscore, "-o", str(pdf_cand), str(out_xml)], check=True)
        pdf_path = pdf_cand
    return out_xml, pdf_path


def _compute_wav_peaks(wav_path: Path, peaks_per_sec: int = 60) -> dict:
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


def make_handler(state_path: Path, out_xml: Path):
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
            if parsed.path == "/favicon.svg":
                icon_path = ROOT_DIR / "assets" / "listening.svg"
                if icon_path.exists():
                    raw = icon_path.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/svg+xml")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                self.send_error(404)
                return
            if parsed.path == "/api/data":
                self._json(200, json.loads(state_path.read_text(encoding="utf-8")))
                return
            if parsed.path.startswith("/api/peaks/"):
                track = parsed.path.split("/", 3)[3]
                if track not in peaks_cache:
                    data = json.loads(state_path.read_text(encoding="utf-8"))
                    rel = (data.get("audio") or {}).get(track)
                    if not rel:
                        self.send_error(404)
                        return
                    wav_path = (ROOT_DIR / rel).resolve()
                    if not wav_path.exists():
                        self.send_error(404)
                        return
                    peaks_cache[track] = _compute_wav_peaks(wav_path)
                self._json(200, peaks_cache[track])
                return
            if parsed.path.startswith("/audio/"):
                track = parsed.path.split("/", 2)[2]
                data = json.loads(state_path.read_text(encoding="utf-8"))
                rel = (data.get("audio") or {}).get(track)
                if not rel:
                    self.send_error(404)
                    return
                self._serve_wav((ROOT_DIR / rel).resolve())
                return
            self.send_error(404)

        def do_POST(self):
            if self.path == "/api/save":
                length = int(self.headers.get("Content-Length") or "0")
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                if state_path.exists():
                    state_path.with_suffix(".json.bak").write_bytes(state_path.read_bytes())
                state_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                self._json(200, {"ok": True})
                return
            if self.path == "/api/open-musescore":
                mscore = shutil.which("mscore") or shutil.which("musescore")
                if not mscore:
                    self._json(400, {"error": "找不到 mscore / musescore"})
                    return
                if not out_xml.exists():
                    self._json(400, {"error": "請先執行一次匯出。"})
                    return
                subprocess.Popen([mscore, str(out_xml)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._json(200, {"ok": True})
                return
            if self.path == "/api/export":
                length = int(self.headers.get("Content-Length") or "0")
                cfg = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
                try:
                    sys.path.insert(0, str(ROOT_DIR / "tools"))
                    from finalize_score import restore_punctuation_on_notes, write_polyphonic_musicxml
                    data = json.loads(state_path.read_text(encoding="utf-8"))
                    bpm = float(data.get("bpm") or 124.0)
                    key_fifths = int(cfg.get("keyFifths", data.get("keyFifths", -1)))
                    transpose = int(cfg.get("transpose", 0))
                    title = str(cfg.get("title") or data.get("title") or out_xml.stem)
                    raw_notes = [dict(n) for n in data.get("notes", []) if n.get("isLead") or (n.get("lyric") or "").strip()]
                    raw_notes.sort(key=lambda x: (float(x["startBeat"]), -int(x["midi"])))
                    if transpose != 0:
                        for n in raw_notes:
                            n["midi"] = max(24, min(108, int(n["midi"]) + transpose))
                    chords = [dict(c) for c in data.get("chords", [])]
                    if transpose != 0:
                        for c in chords:
                            c["rootPc"] = (int(c["rootPc"]) + transpose) % 12
                    if cfg.get("restorePunct", True):
                        lyr_cand = state_path.parent / "lyrics.md"
                        if not lyr_cand.exists():
                            lyr_cand = ROOT_DIR / "lyrics" / "OnTheFrontline.md"
                        if lyr_cand.exists():
                            restore_punctuation_on_notes(raw_notes, lyr_cand)
                    total_b = max(1, int((max((float(n["endBeat"]) for n in raw_notes), default=float(data.get("totalBeats") or 64.0)) + 3.999) // 4))
                    s_bar = max(1, int(cfg.get("startBar", 1)))
                    e_bar = max(s_bar, min(total_b, int(cfg.get("endBar", total_b))))
                    use_volta = bool(cfg.get("useVolta", False))
                    if use_volta:
                        sk0, sk1 = int(cfg.get("skipStart", 57)), int(cfg.get("skipEnd", 86))
                        kept_bars = [b for b in range(s_bar, e_bar + 1) if not (sk0 <= b <= sk1)]
                        rep_s = int(cfg.get("repeatStart", 22))
                        e1 = (int(cfg.get("end1Start", 52)), int(cfg.get("end1End", 56)))
                        e2 = int(cfg.get("end2Start", 87))
                    else:
                        kept_bars = list(range(s_bar, e_bar + 1))
                        rep_s, e1, e2 = None, None, None
                    write_polyphonic_musicxml(
                        out_xml=out_xml, title=title, bpm=bpm, key_fifths=key_fifths,
                        notes=raw_notes, chords=chords, kept_song_bars=kept_bars,
                        section_labels={}, repeat_start=rep_s, ending1_range=e1, ending2_start=e2, divisions=4,
                    )
                    pdf_name = ""
                    mscore = shutil.which("mscore") or shutil.which("musescore")
                    if mscore:
                        pdf_p = out_xml.with_suffix(".pdf")
                        subprocess.run([mscore, "-o", str(pdf_p), str(out_xml)], check=True)
                        pdf_name = pdf_p.name
                    self._json(200, {
                        "ok": True,
                        "xmlName": out_xml.name,
                        "pdfName": pdf_name,
                        "notes": len(raw_notes),
                        "lyrics": sum(1 for n in raw_notes if (n.get("lyric") or "").strip()),
                    })
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            self.send_error(404)

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="Interactive Piano Roll lead vocal & lyric aligner")
    parser.add_argument("input", nargs="?", type=Path, help="Optional .mid file to open directly")
    parser.add_argument("--midi", type=Path, default=None)
    parser.add_argument("--lyrics", type=Path, default=ROOT_DIR / "lyrics" / "OnTheFrontline.md")
    parser.add_argument("--state", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--key-fifths", type=int, default=-1)
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    # Support opening a .mid file directly (e.g. from Yazi) without overwriting song state
    direct_mid = args.input if (args.input and args.input.suffix.lower() in {".mid", ".midi"}) else None
    midi_path = direct_mid or args.midi or (ROOT_DIR / "_work" / "On-The-Frontline.mid")
    if direct_mid and args.state is None:
        args.state = direct_mid.with_name(f"{direct_mid.stem}-pianoroll.json")
        args.output = args.output or direct_mid.with_name(f"{direct_mid.stem}-pianoroll.musicxml")
    else:
        args.state = args.state or (ROOT_DIR / "output" / "On-The-Frontline-pianoroll.json")
        args.output = args.output or (ROOT_DIR / "output" / "On-The-Frontline-pianoroll.musicxml")

    if args.rebuild or not args.state.exists():
        args.state.parent.mkdir(parents=True, exist_ok=True)
        init_data = build_initial_state(midi_path, args.lyrics if not direct_mid else None, key_fifths=args.key_fifths)
        # If opening a MIDI inside a song folder containing source.wav, wire its audio automatically
        if direct_mid and (direct_mid.parent / "source.wav").exists():
            def _rel(p: Path) -> str:
                try:
                    return str(p.resolve().relative_to(ROOT_DIR.resolve()))
                except ValueError:
                    return str(p.resolve())
            voc = direct_mid.parent / "demucs" / "htdemucs_ft" / "source" / "vocals.wav"
            inst = direct_mid.parent / "demucs" / "htdemucs_ft" / "source" / "no_vocals.wav"
            init_data["audio"] = {
                "mix": _rel(direct_mid.parent / "source.wav"),
                "vocals": _rel(voc if voc.exists() else direct_mid.parent / "source.wav"),
                "accompaniment": _rel(inst if inst.exists() else direct_mid.parent / "source.wav"),
            }
        args.state.write_text(json.dumps(init_data, ensure_ascii=False, indent=2), encoding="utf-8")

    url = f"http://127.0.0.1:{args.port}/"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(args.state, args.output))
    except OSError as exc:
        if exc.errno == 98:  # EADDRINUSE: already running in background
            print(f"🎹 Piano Roll 已在執行中：{url}")
            if not args.no_browser:
                webbrowser.open(url)
            return 0
        raise
    print(f"🎹 Piano Roll 已啟動：{url}")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已關閉。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
