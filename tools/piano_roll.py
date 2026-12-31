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
import xml.etree.ElementTree as ET
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from listening.musicxml_builder import write_musicxml
from listening.postprocess import (
    apply_backing_beat_shift,
    apply_repeat_consensus,
    clean_melody_notes,
    compute_vocal_range,
    estimate_audio_beat_shift,
    estimate_backing_beat_shift,
    fill_empty_chords,
)
from listening.transcription import (
    ChordEvent,
    NoteEvent,
    TranscriptionResult,
    split_word_to_syllables,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
PC_NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]

if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
sys.path.insert(0, str(ROOT_DIR / "tools"))
from listening.paths import flake_ref, get_data_dir, get_songs_dir, get_venv_dir, open_folder_in_file_manager, resolve_audio_path  # noqa: E402

HTML_PAGE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <link rel="icon" href="/favicon.svg" type="image/svg+xml" />
  <title>Listening Piano Roll 編曲與填詞工作台</title>
  <style>
    :root {
      /* Catppuccin Mocha (Blue) — matches ~/nixos theme */
      --bg: #1e1e2e;
      --panel: #181825;
      --panel-2: #313244;
      --border: rgba(205,214,244,0.12);
      --text: #cdd6f4;
      --muted: #a6adc8;
      --blue: #89b4fa;
      --cyan: #89dceb;
      --green: #a6e3a1;
      --pink: #f5c2e7;
      --orange: #fab387;
      --violet: #cba6f7;
      --amber: #f9e2af;
      --red: #f38ba8;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font-family: "Noto Sans", "Noto Sans CJK TC", "Noto Sans TC", "Noto Color Emoji", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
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
      <button id="projectBtn" title="切換歌曲、匯入 YouTube / 音檔、建立骨架（取消／命名）">📁 專案</button>
      <button id="lyricsModalBtn" title="編輯歌詞原稿 (lyrics.md) 並一鍵自動填入主唱音符">📝 歌詞</button>
      <button id="mixerBtn" title="開啟／收合迷你混音器">🎛 混音</button>
      <button id="autoRefineBtn" title="自動校正主唱軌：鬼音過濾、音域八度修正、調性/和弦 Viterbi 平滑與重複段多數決">✨ 自動校正</button>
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
    <div class="mix-row"><span>原曲/音訊</span><input id="mixVolAudio" type="range" min="0" max="1" step="0.01" value="0.12" /></div>
    <div class="mix-row"><span style="color:#89dceb;">人聲</span><input id="mixVolVoice" type="range" min="0" max="2" step="0.1" value="1" /></div>
    <div class="mix-row"><span style="color:#fbbf24;">✨ 建議</span><input id="mixVolSug" type="range" min="0" max="2" step="0.1" value="1" /></div>
    <div class="mix-row"><span style="color:#f472b6;">結他</span><input id="mixVolGuitar" type="range" min="0" max="2" step="0.1" value="1" /></div>
    <div class="mix-row"><span style="color:#fb923c;">Bass</span><input id="mixVolBass" type="range" min="0" max="2" step="0.1" value="1" /></div>
    <div class="mix-row"><span style="color:#a78bfa;">鋼琴/弦樂</span><input id="mixVolOther" type="range" min="0" max="2" step="0.1" value="1" /></div>
    <div style="font-size:0.72rem;color:var(--muted);margin-top:6px;">提示：點上方尺規的和弦字即可直接修改／刪除和弦</div>
  </div>

  <div id="promptModal" style="display:none;position:fixed;inset:0;background:rgba(0,0,0,0.65);z-index:95;align-items:center;justify-content:center;">
    <div style="width:min(420px,92vw);background:#171b26;border:1px solid rgba(255,255,255,0.18);border-radius:12px;padding:16px 18px;box-shadow:0 20px 50px rgba(0,0,0,0.62);">
      <div id="promptModalTitle" style="font-size:0.9rem;color:#cdd6f4;margin-bottom:10px;"></div>
      <input id="promptModalInput" type="text" style="width:100%;box-sizing:border-box;margin-bottom:12px;" />
      <div class="row" style="justify-content:flex-end;gap:8px;">
        <button id="promptModalCancel">取消</button>
        <button id="promptModalOk" class="save">確定</button>
      </div>
    </div>
  </div>

  <div id="lyricsModal" style="display:none;position:fixed;inset:0;background:rgba(0,0,0,0.65);z-index:86;align-items:center;justify-content:center;">
    <div style="width:min(640px,94vw);background:#181825;border:1px solid var(--border);border-radius:14px;padding:18px 20px;box-shadow:0 20px 50px rgba(0,0,0,0.58);">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
        <strong style="font-size:1rem;color:var(--blue);">📝 歌詞原稿與一鍵自動填詞（lyrics.md）</strong>
        <button id="lmCloseBtn" style="padding:3px 9px;">✕</button>
      </div>
      <div style="font-size:0.78rem;color:var(--muted);margin-bottom:8px;">
        貼上歌詞後按「⚡ 自動填詞」，會自動把中文拆單字、英文留整字（略過標題與標點），從<strong>目前選取的音符</strong>（未選則從第一顆主唱音）依序填入。可用 <code>Ctrl+Z</code> 復原，並搭配 <code>⇤ / ⇥</code> 微調。
      </div>
      <textarea id="lmTextIn" placeholder="貼上完整歌詞（可保留標點與 # 段落標題，匯出 PDF 時會自動補回標點）..." style="width:100%;min-height:220px;background:#11111b;border:1px solid var(--border);color:var(--text);border-radius:10px;padding:10px 12px;font-size:0.9rem;line-height:1.55;resize:vertical;font-family:inherit;user-select:text;"></textarea>
      <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:12px;justify-content:space-between;align-items:center;">
        <button id="lmClearBtn" class="danger">清空主唱歌詞</button>
        <div class="row" style="gap:8px;">
          <button id="lmSaveBtn">💾 儲存 lyrics.md</button>
          <button id="lmAutoFillBtn" class="save">⚡ 自動填詞</button>
        </div>
      </div>
    </div>
  </div>

  <div id="projectModal" style="display:none;position:fixed;inset:0;background:rgba(0,0,0,0.65);z-index:85;align-items:center;justify-content:center;">
    <div style="width:min(680px,95vw);background:#171b26;border:1px solid rgba(255,255,255,0.16);border-radius:14px;padding:18px 20px;box-shadow:0 20px 50px rgba(0,0,0,0.58);">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
        <strong style="font-size:1rem;color:#bfdbfe;">📁 專案管理與匯入</strong>
        <button id="pmCloseBtn" style="padding:3px 9px;">✕</button>
      </div>
      <div class="row" style="margin-bottom:10px;justify-content:space-between;">
        <div class="row">
          <label style="font-size:0.8rem;color:var(--muted);">目前歌曲</label>
          <select id="pmSongSel" style="min-width:190px;"></select>
          <button id="pmOpenSongBtn">開啟</button>
          <button id="pmOpenFolderBtn" title="使用檔案總管 (luciole) 開啟專案資料夾 (Ctrl+O)">📂 開啟資料夾</button>
        </div>
        <div class="row" style="gap:8px;">
          <span id="pmGpuBadge" style="font-size:0.74rem;padding:2px 8px;border-radius:999px;background:rgba(137,180,250,0.16);color:#89b4fa;">GPU –</span>
          <span id="pmJobBadge" style="font-size:0.75rem;color:var(--muted);">待命中</span>
        </div>
      </div>
      <div id="pmStepBadges" class="row" style="margin-bottom:6px;gap:6px;font-size:0.74rem;">
        <span id="pmB_fetch" style="padding:2px 8px;border-radius:999px;background:var(--panel-2);color:var(--muted);">1 音訊</span>
        <span id="pmB_muscriptor" style="padding:2px 8px;border-radius:999px;background:var(--panel-2);color:var(--muted);">2 MuScriptor</span>
        <span id="pmB_analyze" style="padding:2px 8px;border-radius:999px;background:var(--panel-2);color:var(--muted);">3 分析</span>
        <span id="pmB_separate" style="padding:2px 8px;border-radius:999px;background:var(--panel-2);color:var(--muted);">4 分離人聲</span>
        <span id="pmB_roll" style="padding:2px 8px;border-radius:999px;background:var(--panel-2);color:var(--muted);">5 Piano Roll</span>
      </div>
      <div id="pmNextHintWrap" style="display:flex;gap:8px;align-items:center;justify-content:space-between;margin-bottom:10px;padding:6px 10px;border-radius:8px;background:rgba(137,180,250,0.12);border:1px solid rgba(137,180,250,0.28);font-size:0.78rem;color:#cdd6f4;">
        <span id="pmNextHint">💡 下一步建議：載入歌曲後會自動提示該按哪一顆按鈕。</span>
        <button id="pmSetupMlBtn" style="display:none;flex-shrink:0;padding:3px 9px;font-size:0.74rem;background:var(--amber);border-color:var(--amber);color:#11111b;" title="在 ~/.local/share/listening/ 建立 ML 環境並自動 clone/patch MuScriptor">🛠 安裝 ML 環境</button>
      </div>
      <div id="pmProgWrap" style="display:none;margin-bottom:10px;">
        <div style="display:flex;justify-content:space-between;font-size:0.76rem;color:#f9e2af;margin-bottom:4px;">
          <span id="pmProgText">處理中...</span>
          <span id="pmProgPct"></span>
        </div>
        <div style="height:8px;border-radius:999px;background:rgba(205,214,244,0.10);overflow:hidden;">
          <div id="pmProgBar" style="height:100%;width:15%;background:linear-gradient(90deg,#89b4fa,#a6e3a1);border-radius:999px;transition:width 0.35s ease;"></div>
        </div>
      </div>
      <div style="background:#11111b;border:1px solid var(--border);border-radius:10px;padding:10px 12px;margin-bottom:10px;">
        <div style="font-size:0.78rem;color:var(--muted);margin-bottom:6px;">1. 匯入 YouTube 連結或本地音檔（點擊後會彈出視窗命名專案）</div>
        <div class="row">
          <input id="pmUrlIn" placeholder="貼上 YouTube 連結或本地音檔路徑 (.mp3 / .wav / .mp4)" style="flex:1;min-width:240px;" />
          <button class="save" id="pmFetchBtn">匯入音訊</button>
        </div>
        <div class="row" style="margin-top:8px;padding-top:8px;border-top:1px solid var(--border);font-size:0.76rem;color:var(--muted);">
          <span>✂️ 裁剪音訊（可選）：</span>
          <input id="pmTrimStartIn" placeholder="起點 00:00" style="width:92px;" title="例如 00:30 或 30（留空從頭）" />
          <span>–</span>
          <input id="pmTrimEndIn" placeholder="終點 03:30" style="width:92px;" title="例如 03:30 或 210（留空到結尾）" />
          <button id="pmTrimPlayBtn" title="試聽裁剪範圍內的音訊">▶ 試聽</button>
          <button id="pmTrimBtn" title="自動備份原曲至 source.full.wav 後裁剪 source.wav">裁剪</button>
          <button id="pmTrimRestoreBtn" title="從 source.full.wav 還原完整音訊">還原原曲</button>
        </div>
        <canvas id="pmTrimWave" height="38" style="width:100%;height:38px;margin-top:6px;border-radius:6px;background:#181825;display:block;cursor:pointer;" title="點擊波形可快速跳轉試聽"></canvas>
      </div>
      <div style="background:#11111b;border:1px solid var(--border);border-radius:10px;padding:10px 12px;margin-bottom:10px;">
        <div style="font-size:0.78rem;color:var(--muted);margin-bottom:6px;">2. 推薦順序：MuScriptor 吃原曲 →（選用）分離人聲提升波形 → 🎤 人聲強化（吃 vocals.wav）</div>
        <div class="row">
          <button id="pmAutoAllBtn" style="background:var(--blue);border-color:var(--blue);color:#11111b;">⚡ 一鍵補齊</button>
          <button id="pmMuscBtn">MuScriptor + 分析</button>
          <button id="pmVoiceBtn" title="使用 MuScriptor-large --instruments voice（自動優先吃 vocals.wav，絕對秒數投影 + 0.25 拍對齊）">🎤 人聲強化</button>
          <button id="pmRestoreVoiceBtn" title="從 .voice.bak / .pre-vocals.bak 還原強化前的人聲版本">↩ 還原人聲</button>
          <button id="pmSepBtn">分離人聲 / 伴奏</button>
          <button id="pmFastBtn">快速網格</button>
          <button id="pmCancelBtn" class="danger" style="margin-left:auto;display:none;">✕ 取消執行</button>
        </div>
        <div class="row" style="margin-top:8px;padding-top:8px;border-top:1px solid var(--border);font-size:0.76rem;color:var(--muted);">
          <span>弱 GPU 備案：</span>
          <button id="pmOpenMuscWebBtn" title="在瀏覽器開啟 muscriptor.kyutai.org，將 source.wav 拖上去轉檔">🌐 開啟 MuScriptor 網頁</button>
          <button id="pmImportMidBtn" title="匯入從網頁版下載的 .mid（自動存為 muscriptor.mid 並分析對齊）">📥 匯入 .mid</button>
          <input id="pmImportMidIn" type="file" accept=".mid,.midi" style="display:none;" />
        </div>
      </div>
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;">
        <span style="font-size:0.74rem;color:var(--muted);">執行日誌（可反白複製）</span>
        <button id="pmCopyLogBtn" style="padding:2px 8px;font-size:0.72rem;" title="複製日誌內容">📋 複製日誌</button>
      </div>
      <div id="pmLog" style="background:#11111b;border:1px solid var(--border);border-radius:8px;padding:8px 10px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:0.75rem;color:#cdd6f4;height:130px;overflow-y:auto;white-space:pre-wrap;user-select:text;-webkit-user-select:text;cursor:text;">尚未執行任何工作。</div>
    </div>
  </div>

  <div id="exportModal" style="display:none;position:fixed;inset:0;background:rgba(0,0,0,0.62);z-index:80;align-items:center;justify-content:center;">
    <div style="width:min(740px,95vw);max-height:92vh;overflow-y:auto;background:#181825;border:1px solid var(--border);border-radius:14px;padding:18px 20px;box-shadow:0 20px 50px rgba(0,0,0,0.55);">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
        <strong style="font-size:1rem;color:var(--blue);">🎼 最終匯出設定（MusicXML + PDF）</strong>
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
      <div style="margin-top:12px;background:#11111b;border:1px solid var(--border);border-radius:10px;padding:10px 12px;">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;font-size:0.8rem;">
          <strong style="color:var(--blue);">📋 小節內容與歌詞預覽</strong>
          <span id="expPreviewSummary" style="color:var(--muted);font-size:0.75rem;"></span>
        </div>
        <div id="expBarPreview" style="max-height:220px;overflow-y:auto;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:0.76rem;line-height:1.5;"></div>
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

  <div style="display:flex;background:#181825;border-bottom:1px solid var(--border);flex-shrink:0;">
    <div style="width:58px;flex:0 0 58px;background:#11111b;color:var(--amber);font-size:0.68rem;display:flex;align-items:center;justify-content:center;border-right:1px solid var(--border);">和弦</div>
    <canvas id="chordCanvas" height="24" style="flex:1;height:24px;display:block;cursor:pointer;" title="點擊新增／修改／刪除和弦"></canvas>
  </div>

  <div style="display:flex;background:#101218;border-bottom:1px solid var(--border);flex-shrink:0;">
    <div id="waveLabel" style="width:58px;flex:0 0 58px;background:#181825;color:var(--muted);font-size:0.68rem;display:flex;align-items:center;justify-content:center;border-right:1px solid var(--border);">波形</div>
    <canvas id="waveCanvas" height="52" style="flex:1;height:52px;display:block;cursor:pointer;"></canvas>
  </div>

  <div class="roll-container">
    <div class="keys-col"><canvas id="keysCanvas"></canvas></div>
    <div class="viewport" id="viewport"><canvas id="rollCanvas"></canvas></div>
  </div>
  <div class="hscroll-wrap" id="hscroll"><div class="hscroll-spacer" id="hspacer"></div></div>

  <div class="selected-bar" style="border-top:1px solid var(--border);border-bottom:none;justify-content:space-between;">
    <div class="row">
      <button class="layer-btn voice active" data-layer="voice">人聲</button>
      <button class="layer-btn suggested active" data-layer="suggested">✨ 建議</button>
      <button class="layer-btn guitar active" data-layer="guitar">結他</button>
      <button class="layer-btn bass active" data-layer="bass">Bass</button>
      <button class="layer-btn other" data-layer="other">鋼琴/弦樂</button>
    </div>
    <div class="row">
      <button id="scaleOnlyBtn" class="active" title="只顯示目前調性的音列（隱藏調外半音列）">🎼 調內音</button>
      <button id="selectAllLayersBtn" title="開啟後，框選會包含所有目前顯示中的樂器圖層（結他/Bass/鋼琴弦樂）">⬚ 框選全層</button>
      <button id="linkTailBtn" class="active" title="調整音符右緣時，自動連動相鄰下一顆音的起點（防重疊）">🧲 連動尾音</button>
      <button id="voiceBackBtn" title="只將人聲 (Vocal) 圖層整體往前移 0.25 拍">V◀−¼</button>
      <button id="voiceFwdBtn" title="只將人聲 (Vocal) 圖層整體往後移 0.25 拍">V+¼▶</button>
      <button id="midiBackBtn" title="將所有伴奏／MIDI 圖層與和弦整體往前移 0.25 拍">M◀−¼</button>
      <button id="midiFwdBtn" title="將所有伴奏／MIDI 圖層與和弦整體往後移 0.25 拍">M+¼▶</button>
      <button id="waveBackBeatBtn" title="波形／音訊第一拍往前移 1 拍">W◀−1拍</button>
      <button id="waveBackFineBtn" title="波形／音訊偏移微調 −0.02s">−.02</button>
      <button id="waveFwdFineBtn" title="波形／音訊偏移微調 +0.02s">+.02</button>
      <button id="waveFwdBeatBtn" title="波形／音訊第一拍往後移 1 拍">W+1拍▶</button>
      <label style="font-size:0.74rem;color:var(--muted);" title="雙擊新增音符時的目標圖層">新增層
        <select id="editLayerSel" style="padding:2px 4px;font-size:0.74rem;">
          <option value="voice" selected>人聲</option>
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
    const mixerGains = { audio: 0.12, game: 1.0, voice: 1.0, suggested: 1.0, guitar: 1.0, bass: 1.0, other: 1.0 };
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
    const chordCanvas = document.getElementById('chordCanvas');
    const cCtx = chordCanvas.getContext('2d');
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

    function drawChords() {
      if (!data || !chordCanvas) return;
      const vw = Math.max(300, Math.round(chordCanvas.clientWidth || viewport.clientWidth));
      const vh = 24;
      const dpr = window.devicePixelRatio || 1;
      if (chordCanvas.width !== vw * dpr || chordCanvas.height !== vh * dpr) {
        chordCanvas.width = vw * dpr;
        chordCanvas.height = vh * dpr;
      }
      cCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
      cCtx.fillStyle = '#181825';
      cCtx.fillRect(0, 0, vw, vh);

      const rightBeat = xToBeat(vw);
      for (let b = Math.max(0, Math.floor(viewLeftBeat)); b <= Math.ceil(rightBeat); b++) {
        if (b % 4 === 0) {
          const x = beatToX(b);
          cCtx.strokeStyle = 'rgba(137,180,250,0.28)';
          cCtx.lineWidth = 1;
          cCtx.beginPath();
          cCtx.moveTo(x, 0);
          cCtx.lineTo(x, vh);
          cCtx.stroke();
        }
      }
      (data.chords || []).forEach(ch => {
        if (ch.startBeat > rightBeat || ch.endBeat < viewLeftBeat) return;
        const x = beatToX(ch.startBeat);
        cCtx.fillStyle = '#f9e2af';
        cCtx.font = 'bold 12px system-ui, sans-serif';
        cCtx.fillText(ch.label, x + 4, 16);
      });
      const px = beatToX(curBeat);
      if (px >= -2 && px <= vw + 2) {
        cCtx.strokeStyle = '#a6e3a1';
        cCtx.lineWidth = 2;
        cCtx.beginPath();
        cCtx.moveTo(px, 0);
        cCtx.lineTo(px, vh);
        cCtx.stroke();
      }
    }

    chordCanvas.addEventListener('click', async (e) => {
      if (!data) return;
      const rect = chordCanvas.getBoundingClientRect();
      const clickBeat = Math.max(0, xToBeat(e.clientX - rect.left));
      const chords = data.chords || [];
      const existingIdx = chords.findIndex(ch => clickBeat >= ch.startBeat && clickBeat < ch.endBeat);
      const curLbl = existingIdx >= 0 ? chords[existingIdx].label : '';
      const input = await showPromptDialog(
        existingIdx >= 0
          ? `修改和弦（留空則刪除「${curLbl}」）:`
          : `在第 ${(Math.floor(clickBeat / 4) + 1)} 小節新增和弦（例如 F、Dm、Bb、C7）:`,
        curLbl,
        'F / Dm / Bb / C7'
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
          Object.assign(chords[existingIdx], parsed);
          showToast(`已更新和弦為 ${parsed.label}`);
        } else {
          const b0 = Math.floor(clickBeat / 2) * 2;
          chords.push({ startBeat: b0, endBeat: b0 + 2, ...parsed });
          chords.sort((a, b) => a.startBeat - b.startBeat);
          showToast(`已新增和弦 ${parsed.label}`);
        }
      }
      drawAll();
    });

    function drawWave() {
      if (!data) return;
      drawChords();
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

    function showPromptDialog(message, defaultValue = '', placeholder = '') {
      return new Promise((resolve) => {
        const modal = document.getElementById('promptModal');
        const titleEl = document.getElementById('promptModalTitle');
        const inputEl = document.getElementById('promptModalInput');
        const okBtn = document.getElementById('promptModalOk');
        const cancelBtn = document.getElementById('promptModalCancel');

        titleEl.textContent = message;
        inputEl.value = defaultValue;
        inputEl.placeholder = placeholder;
        modal.style.display = 'flex';

        const finish = (val) => {
          modal.style.display = 'none';
          okBtn.removeEventListener('click', onOk);
          cancelBtn.removeEventListener('click', onCancel);
          inputEl.removeEventListener('keydown', onKey);
          modal.removeEventListener('click', onBackdrop);
          resolve(val);
        };
        const onOk = () => finish(inputEl.value);
        const onCancel = () => finish(null);
        const onKey = (ev) => {
          ev.stopPropagation();
          if (ev.key === 'Enter') { ev.preventDefault(); onOk(); }
          else if (ev.key === 'Escape') { ev.preventDefault(); onCancel(); }
        };
        const onBackdrop = (ev) => {
          if (ev.target === modal) onCancel();
        };

        okBtn.addEventListener('click', onOk);
        cancelBtn.addEventListener('click', onCancel);
        inputEl.addEventListener('keydown', onKey);
        modal.addEventListener('click', onBackdrop);
        setTimeout(() => { inputEl.focus(); inputEl.select(); }, 0);
      });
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

      // 1. Piano keys column (Catppuccin Mocha theme)
      const visMidis = getVisibleMidis();
      const tonicPc = getTonicPc();
      kCtx.fillStyle = '#181825';
      kCtx.fillRect(0, 0, 58, vh);
      for (const m of visMidis) {
        const y = midiToY(m);
        if (y + ROW_H < RULER_H || y > vh) continue;
        const isTonic = (((m % 12) + 12) % 12) === tonicPc;
        const black = IS_BLACK[m % 12];
        if (scaleOnly) {
          kCtx.fillStyle = isTonic ? '#89b4fa' : '#313244';
          kCtx.fillRect(0, y, 57, ROW_H - 1);
          kCtx.fillStyle = isTonic ? '#11111b' : '#cdd6f4';
          kCtx.font = isTonic ? 'bold 11px system-ui, sans-serif' : '10px system-ui, sans-serif';
          kCtx.fillText(midiToLabel(m), 6, y + ROW_H - 5);
        } else {
          kCtx.fillStyle = isTonic
            ? (black ? '#3b4a70' : '#586e9c')
            : (black ? '#11111b' : '#45475a');
          kCtx.fillRect(0, y, black ? 38 : 57, ROW_H - 1);
          if (m % 12 === 0 || m % 12 === 5 || isTonic) {
            kCtx.fillStyle = (m % 12 === 0) ? '#89b4fa' : '#cdd6f4';
            kCtx.font = (m % 12 === 0 || isTonic) ? 'bold 10px system-ui, sans-serif' : '10px system-ui, sans-serif';
            kCtx.fillText(midiToLabel(m), 5, y + ROW_H - 5);
          }
        }
      }
      kCtx.fillStyle = '#181825';
      kCtx.fillRect(0, 0, 58, RULER_H);

      // 2. Roll background & horizontal lanes
      rCtx.fillStyle = '#1e1e2e';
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

      // 5. Ruler on top (chords are now in dedicated strip above the waveform)
      rCtx.fillStyle = '#181825';
      rCtx.fillRect(0, 0, vw, RULER_H);
      rCtx.strokeStyle = 'rgba(205,214,244,0.14)';
      rCtx.beginPath();
      rCtx.moveTo(0, RULER_H);
      rCtx.lineTo(vw, RULER_H);
      rCtx.stroke();

      for (let b = Math.floor(b0); b <= Math.ceil(rightBeat); b++) {
        if (b % 4 === 0) {
          const x = beatToX(b);
          rCtx.fillStyle = '#89b4fa';
          rCtx.font = 'bold 11px system-ui, sans-serif';
          rCtx.fillText(`M${String(Math.floor(b / 4) + 1).padStart(2, '0')}`, x + 4, 24);
        }
      }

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

    function setPlayheadBeat(b, { fromLoopReset = false } = {}) {
      curBeat = Math.max(0, Math.min((data?.totalBeats || 400), b));
      const spb = 60.0 / (data?.bpm || 124);
      // If user explicitly seeks outside an active loop, disable loop so it won't snap back
      if (!fromLoopReset && loopOn && loopEndBeat > loopStartBeat && (curBeat < loopStartBeat || curBeat >= loopEndBeat)) {
        loopOn = false;
        const lb = document.getElementById('loopBtn');
        if (lb) lb.classList.remove('active');
        showToast('已跳出循環範圍（循環已關閉）');
      }
      if (audioCtx) {
        playStartBeat = curBeat;
        playStartCtx = audioCtx.currentTime;
      }
      if (audioOn) {
        player.currentTime = Math.max(0, curBeat * spb + audioOffsetSec);
        if (isPlaying && player.paused) {
          player.play().catch(() => {});
        }
      }
      triggeredIds.clear();
      drawAll();
    }

    // Pointer interactions: playhead drag, move note, resize note edge
    rollCanvas.addEventListener('mousedown', async (e) => {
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
        const input = await showPromptDialog(
          existingIdx >= 0
            ? `修改和弦（留空則刪除「${curLbl}」）:`
            : `在第 ${(Math.floor(clickBeat / 4) + 1)} 小節新增和弦（例如 F、Dm、Bb、C7）:`,
          curLbl,
          'F / Dm / Bb / C7'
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
    function shiftVoiceLayer(deltaBeats) {
      if (!data) return;
      pushUndo();
      let count = 0;
      data.notes.forEach(n => {
        if (n.layer === 'voice') {
          n.startBeat = Number(Math.max(0, n.startBeat + deltaBeats).toFixed(3));
          n.endBeat = Number(Math.max(n.startBeat + 0.05, n.endBeat + deltaBeats).toFixed(3));
          count++;
        }
      });
      drawAll();
      showToast(`人聲 (Vocal) 已移動 ${deltaBeats > 0 ? '+' : ''}${deltaBeats} 拍（${count} 音）`);
    }
    document.getElementById('voiceBackBtn').addEventListener('click', () => shiftVoiceLayer(-0.25));
    document.getElementById('voiceFwdBtn').addEventListener('click', () => shiftVoiceLayer(0.25));
    function shiftBackingLayers(deltaBeats) {
      if (!data) return;
      pushUndo();
      let count = 0;
      data.notes.forEach(n => {
        if (n.layer !== 'game') {
          n.startBeat = Number(Math.max(0, n.startBeat + deltaBeats).toFixed(3));
          n.endBeat = Number(Math.max(n.startBeat + 0.05, n.endBeat + deltaBeats).toFixed(3));
          count++;
        }
      });
      (data.chords || []).forEach(c => {
        c.startBeat = Number(Math.max(0, c.startBeat + deltaBeats).toFixed(3));
        c.endBeat = Number(Math.max(c.startBeat + 0.25, c.endBeat + deltaBeats).toFixed(3));
      });
      drawAll();
      showToast(`伴奏/MIDI 與和弦已移動 ${deltaBeats > 0 ? '+' : ''}${deltaBeats} 拍（${count} 音）`);
    }
    document.getElementById('midiBackBtn').addEventListener('click', () => shiftBackingLayers(-0.25));
    document.getElementById('midiFwdBtn').addEventListener('click', () => shiftBackingLayers(0.25));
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
        setPlayheadBeat(loopStartBeat, { fromLoopReset: true });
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
    player.volume = mixerGains.audio;
    document.getElementById('mixVolAudio').addEventListener('input', (e) => {
      const v = parseFloat(e.target.value);
      mixerGains.audio = isNaN(v) ? 0.12 : v;
      player.volume = mixerGains.audio;
    });
    [
      ['mixVolVoice', 'voice'], ['mixVolSug', 'suggested'],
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
    function renderExportPreview() {
      if (!data) return;
      const box = document.getElementById('expBarPreview');
      const sumEl = document.getElementById('expPreviewSummary');
      if (!box || !sumEl) return;

      const sBar = Math.max(1, parseInt(document.getElementById('expStartBarIn').value, 10) || 1);
      const eBar = Math.max(sBar, parseInt(document.getElementById('expEndBarIn').value, 10) || 1);
      const useVolta = expVoltaIn.checked;
      const repS = parseInt(document.getElementById('expRepStartIn').value, 10) || 0;
      const e1S = parseInt(document.getElementById('expE1SIn').value, 10) || 0;
      const e1E = parseInt(document.getElementById('expE1EIn').value, 10) || 0;
      const skS = parseInt(document.getElementById('expSkipSIn').value, 10) || 0;
      const skE = parseInt(document.getElementById('expSkipEIn').value, 10) || 0;
      const e2S = parseInt(document.getElementById('expE2SIn').value, 10) || 0;

      const leads = (data.notes || []).filter(n => n.isLead || (n.lyric || '').trim());
      const chords = data.chords || [];
      let keptBars = 0, skippedBars = 0, totalNotes = 0, totalLyrics = 0;

      const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
      const rowsHtml = [];
      for (let b = sBar; b <= eBar; b++) {
        const b0 = (b - 1) * 4, b1 = b * 4;
        const barNotes = leads.filter(n => n.startBeat >= b0 - 0.02 && n.startBeat < b1 - 0.02)
          .sort((a, c) => a.startBeat - c.startBeat);
        const barChords = chords.filter(c => c.startBeat < b1 - 0.02 && c.endBeat > b0 + 0.02)
          .map(c => c.label).filter(Boolean);
        const uniqueChords = [...new Set(barChords)].join(' / ') || '–';
        const lyrText = barNotes.map(n => (n.lyric || '').trim()).filter(Boolean).join('');

        let tag = '';
        let dim = false;
        if (useVolta) {
          if (b >= skS && b <= skE) { tag = '略過'; dim = true; skippedBars++; }
          else {
            keptBars++;
            if (b === repS) tag = '||:';
            else if (b === e1S) tag = '1.';
            else if (b === e1E) tag = ':||';
            else if (b === e2S) tag = '2.';
          }
        } else {
          keptBars++;
        }
        if (!dim) {
          totalNotes += barNotes.length;
          totalLyrics += barNotes.filter(n => (n.lyric || '').trim()).length;
        }
        const tagBadge = tag
          ? `<span style="padding:1px 6px;border-radius:999px;font-size:0.68rem;background:${dim ? 'rgba(243,139,168,0.18)' : 'rgba(137,180,250,0.2)'};color:${dim ? '#f38ba8' : '#89b4fa'};">${tag}</span>`
          : '';
        const lyrDisp = lyrText ? esc(lyrText) : (barNotes.length ? '<span style="color:#6c7086;">(無歌詞)</span>' : '<span style="color:#585b70;">(空 / 間奏)</span>');
        rowsHtml.push(
          `<div data-jump-bar="${b}" style="display:grid;grid-template-columns:52px 86px 42px 1fr 48px;gap:6px;align-items:center;padding:3px 6px;border-radius:5px;cursor:pointer;opacity:${dim ? '0.45' : '1'};border-bottom:1px solid rgba(205,214,244,0.06);">` +
            `<span style="color:#89b4fa;font-weight:700;">M${String(b).padStart(3, '0')}</span>` +
            `<span style="color:#f9e2af;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(uniqueChords)}</span>` +
            `<span style="color:#a6adc8;text-align:right;">${barNotes.length}音</span>` +
            `<span style="color:#cdd6f4;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${lyrDisp}</span>` +
            `<span style="text-align:right;">${tagBadge}</span>` +
          `</div>`
        );
      }
      box.innerHTML = rowsHtml.join('') || '<div style="color:var(--muted);">沒有符合的小節範圍。</div>';
      sumEl.textContent = `保留 ${keptBars} 小節${skippedBars ? `（略過 ${skippedBars}）` : ''} · ${totalNotes} 音 · ${totalLyrics} 詞`;
      box.querySelectorAll('[data-jump-bar]').forEach(el => {
        el.addEventListener('click', () => {
          const bn = parseInt(el.getAttribute('data-jump-bar'), 10);
          if (bn > 0) {
            const beat = (bn - 1) * 4;
            setPlayheadBeat(beat);
            hscroll.scrollLeft = Math.max(0, (beat - 1) * BEAT_W);
            exportModal.style.display = 'none';
            showToast(`已跳至 M${String(bn).padStart(3, '0')}`);
          }
        });
      });
    }

    ['expStartBarIn','expEndBarIn','expVoltaIn','expRepStartIn','expE1SIn','expE1EIn','expSkipSIn','expSkipEIn','expE2SIn'].forEach(id => {
      const el = document.getElementById(id);
      if (el) el.addEventListener('input', renderExportPreview);
      if (el) el.addEventListener('change', renderExportPreview);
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
      renderExportPreview();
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
    document.getElementById('autoRefineBtn').addEventListener('click', async () => {
      if (!data) return;
      pushUndo();
      showToast('正在自動校正主唱音軌（可按 Ctrl+Z 復原）...');
      const resp = await fetch('/api/auto-refine', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ state: data }),
      });
      const res = await resp.json();
      if (resp.ok && res.ok) {
        data.notes = res.notes;
        selectedId = null;
        selectedIds.clear();
        drawAll();
        showToast(
          `✓ 自動校正 [${res.layer}]：${res.before}→${res.after} 音 | 移除 ${res.removed} 鬼音 | 修正 ${res.pitchChanged} 音高 | 重複投票 ${res.repeatVotesChanged} 處${res.midiShiftBeats ? ` | MIDI 對齊 ${res.midiShiftBeats > 0 ? '+' : ''}${res.midiShiftBeats} 拍` : ''}（Ctrl+Z 可復原）`
        );
      } else {
        showToast(res.error || '自動校正失敗', true);
      }
    });

    // ---- Integrated Project / Dashboard Modal ----
    const projectModal = document.getElementById('projectModal');
    let pmSlug = '';
    let pmTimer = null;

    function pmSlugify(s) {
      return (s || '').trim().toLowerCase().replace(/[^a-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '');
    }

    async function pmRefresh() {
      const q = pmSlug ? `?slug=${encodeURIComponent(pmSlug)}` : '';
      const resp = await fetch(`/api/projects${q}`);
      if (!resp.ok) return;
      const st = await resp.json();
      const sel = document.getElementById('pmSongSel');
      sel.innerHTML = '';
      (st.songs || []).forEach(sg => {
        const opt = document.createElement('option');
        opt.value = sg;
        opt.textContent = sg;
        sel.appendChild(opt);
      });
      if (!pmSlug) pmSlug = st.currentSlug || (st.songs && st.songs[0]) || '';
      if (pmSlug) sel.value = pmSlug;

      const gpuEl = document.getElementById('pmGpuBadge');
      if (typeof st.gpuPct === 'number') {
        gpuEl.textContent = `GPU ${st.gpuPct}%`;
        gpuEl.style.color = st.gpuPct >= 60 ? '#a6e3a1' : '#89b4fa';
      } else {
        gpuEl.textContent = 'GPU –';
      }

      const steps = st.steps || {};
      const stepLabels = {
        fetch: '1 音訊',
        muscriptor: '2 MuScriptor',
        analyze: '3 分析',
        separate: '4 分離人聲',
        roll: '5 Piano Roll',
      };
      Object.entries(stepLabels).forEach(([k, lbl]) => {
        const el = document.getElementById(`pmB_${k}`);
        if (!el) return;
        const done = !!steps[k];
        el.textContent = done ? `✓ ${lbl}` : lbl;
        el.style.background = done ? 'rgba(166,227,161,0.18)' : 'var(--panel-2)';
        el.style.color = done ? '#a6e3a1' : 'var(--muted)';
      });
      const job = st.job || {};
      const setupBtn = document.getElementById('pmSetupMlBtn');
      const hintEl = document.getElementById('pmNextHint');
      const mlReady = st.mlReady !== false;
      if (setupBtn) {
        setupBtn.style.display = mlReady ? 'none' : 'inline-block';
        setupBtn.disabled = !!job.running;
      }
      if (hintEl) {
        if (!mlReady) {
          hintEl.textContent = '⚠️ 尚未安裝本機 ML 環境：點右側「🛠 安裝 ML 環境」自動建置，或改用下方「🌐 網頁 MuScriptor + 📥 匯入 .mid」';
        } else if (!steps.fetch) {
          hintEl.textContent = '💡 下一步：① 貼上 YouTube 連結或音檔路徑 → 按「匯入音訊」';
        } else if (!steps.muscriptor || !steps.analyze || !steps.separate) {
          hintEl.textContent = '💡 下一步：② 直接按「⚡ 一鍵補齊」（會跑 MuScriptor large + 分析 + 分離人聲）';
        } else if (!steps.roll) {
          hintEl.textContent = '💡 下一步：③ 按「開啟」建立 Piano Roll，再按「🎤 人聲強化」（~3.4 分鐘，抓齊主唱旋律）';
        } else {
          hintEl.textContent = '💡 全部就緒：可按「🎤 人聲強化」（MuScriptor voice 專攻）→ 主畫面「✨ 自動校正」→「🎼 匯出 PDF」';
        }
      }

      const badge = document.getElementById('pmJobBadge');
      const cancelBtn = document.getElementById('pmCancelBtn');
      const progWrap = document.getElementById('pmProgWrap');
      const logEl = document.getElementById('pmLog');
      if (job.running) {
        badge.textContent = `執行中：${job.label}`;
        badge.style.color = '#f9e2af';
        cancelBtn.style.display = 'inline-block';
        progWrap.style.display = 'block';
        const pct = typeof job.progressPct === 'number' ? job.progressPct : 25;
        document.getElementById('pmProgText').textContent = job.progressText || `正在執行：${job.label}`;
        document.getElementById('pmProgPct').textContent = typeof job.progressPct === 'number' ? `${pct}%` : '';
        document.getElementById('pmProgBar').style.width = `${Math.max(8, Math.min(100, pct))}%`;
      } else if (job.lastError) {
        badge.textContent = `失敗：${job.label}`;
        badge.style.color = '#f38ba8';
        cancelBtn.style.display = 'none';
        progWrap.style.display = 'none';
      } else {
        badge.textContent = '待命中';
        badge.style.color = 'var(--muted)';
        cancelBtn.style.display = 'none';
        progWrap.style.display = 'none';
      }
      if (job.log) {
        logEl.textContent = job.log;
        logEl.scrollTop = logEl.scrollHeight;
      }
      ['pmFetchBtn', 'pmAutoAllBtn', 'pmMuscBtn', 'pmVoiceBtn', 'pmRestoreVoiceBtn', 'pmFastBtn', 'pmSepBtn'].forEach(id => {
        document.getElementById(id).disabled = !!job.running;
      });
      if (job.running && !pmTimer) pmTimer = setInterval(pmRefresh, 1200);
      else if (!job.running && pmTimer) { clearInterval(pmTimer); pmTimer = null; }
    }

    let pmGpuTimer = null;
    let pmTrimStopTimer = null;

    function parseTimeSec(raw) {
      const s = String(raw || '').trim();
      if (!s) return null;
      if (s.includes(':')) {
        const parts = s.split(':').map(Number);
        if (parts.some(isNaN)) return null;
        if (parts.length === 2) return Math.max(0, parts[0] * 60 + parts[1]);
        if (parts.length === 3) return Math.max(0, parts[0] * 3600 + parts[1] * 60 + parts[2]);
      }
      const v = Number(s);
      return isNaN(v) ? null : Math.max(0, v);
    }

    function drawTrimWave() {
      const cv = document.getElementById('pmTrimWave');
      if (!cv) return;
      const vw = Math.max(200, Math.round(cv.clientWidth || 580));
      const vh = 38;
      const dpr = window.devicePixelRatio || 1;
      if (cv.width !== vw * dpr || cv.height !== vh * dpr) {
        cv.width = vw * dpr;
        cv.height = vh * dpr;
      }
      const ctx = cv.getContext('2d');
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = '#181825';
      ctx.fillRect(0, 0, vw, vh);

      const peaks = peaksData.peaks || [];
      const pps = peaksData.peaksPerSec || 60;
      const dur = peaks.length ? peaks.length / pps : ((data?.totalBeats || 64) * 60 / (data?.bpm || 120));
      const sSec = parseTimeSec(document.getElementById('pmTrimStartIn').value) ?? 0;
      const eSec = parseTimeSec(document.getElementById('pmTrimEndIn').value) ?? dur;
      const x0 = Math.max(0, Math.min(vw, (sSec / Math.max(0.1, dur)) * vw));
      const x1 = Math.max(x0, Math.min(vw, (eSec / Math.max(0.1, dur)) * vw));

      ctx.fillStyle = 'rgba(137, 180, 250, 0.18)';
      ctx.fillRect(x0, 0, x1 - x0, vh);

      if (peaks.length) {
        const step = Math.max(1, Math.floor(peaks.length / vw));
        ctx.fillStyle = '#89dceb';
        for (let x = 0; x < vw; x++) {
          const idx = Math.min(peaks.length - 1, Math.floor((x / vw) * peaks.length));
          let maxV = 0;
          for (let k = idx; k < Math.min(peaks.length, idx + step); k++) {
            if (peaks[k] > maxV) maxV = peaks[k];
          }
          const h = Math.max(1, maxV * (vh * 0.84));
          ctx.fillStyle = (x >= x0 && x <= x1) ? '#a6e3a1' : '#585b70';
          ctx.fillRect(x, (vh - h) / 2, 1, h);
        }
      }
      ctx.strokeStyle = '#f9e2af';
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(x0, 0); ctx.lineTo(x0, vh);
      ctx.moveTo(x1, 0); ctx.lineTo(x1, vh);
      ctx.stroke();
    }

    document.getElementById('pmTrimStartIn').addEventListener('input', drawTrimWave);
    document.getElementById('pmTrimEndIn').addEventListener('input', drawTrimWave);
    document.getElementById('pmTrimWave').addEventListener('click', (e) => {
      const cv = e.currentTarget;
      const rect = cv.getBoundingClientRect();
      const peaks = peaksData.peaks || [];
      const pps = peaksData.peaksPerSec || 60;
      const dur = peaks.length ? peaks.length / pps : ((data?.totalBeats || 64) * 60 / (data?.bpm || 120));
      const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
      const sec = ratio * dur;
      player.currentTime = sec;
      if (player.paused) player.play().catch(() => {});
      document.getElementById('pmTrimPlayBtn').textContent = '⏹ 停止';
    });
    document.getElementById('pmTrimPlayBtn').addEventListener('click', () => {
      const btn = document.getElementById('pmTrimPlayBtn');
      if (pmTrimStopTimer) { clearTimeout(pmTrimStopTimer); pmTrimStopTimer = null; }
      if (!player.paused) {
        player.pause();
        btn.textContent = '▶ 試聽';
        return;
      }
      const sSec = parseTimeSec(document.getElementById('pmTrimStartIn').value) ?? 0;
      const eSec = parseTimeSec(document.getElementById('pmTrimEndIn').value);
      player.currentTime = sSec;
      player.play().catch(() => {});
      btn.textContent = '⏹ 停止';
      if (eSec !== null && eSec > sSec) {
        pmTrimStopTimer = setTimeout(() => {
          player.pause();
          btn.textContent = '▶ 試聽';
          pmTrimStopTimer = null;
        }, (eSec - sSec) * 1000);
      }
    });

    document.getElementById('projectBtn').addEventListener('click', () => {
      projectModal.style.display = 'flex';
      pmRefresh();
      drawTrimWave();
      if (!pmGpuTimer) {
        pmGpuTimer = setInterval(() => {
          if (projectModal.style.display === 'none') {
            clearInterval(pmGpuTimer); pmGpuTimer = null; return;
          }
          if (!pmTimer) pmRefresh();
        }, 2500);
      }
    });
    document.getElementById('pmCloseBtn').addEventListener('click', () => {
      projectModal.style.display = 'none';
      if (pmGpuTimer) { clearInterval(pmGpuTimer); pmGpuTimer = null; }
      if (pmTrimStopTimer) { clearTimeout(pmTrimStopTimer); pmTrimStopTimer = null; }
    });
    document.getElementById('pmCopyLogBtn').addEventListener('click', async () => {
      const txt = document.getElementById('pmLog').textContent || '';
      try {
        const resp = await fetch('/api/copy-clipboard', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text: txt }),
        });
        const res = await resp.json();
        if (resp.ok && res.ok) {
          showToast('已複製日誌');
          return;
        }
      } catch (_) {}
      try {
        await navigator.clipboard.writeText(txt);
        showToast('已複製日誌');
      } catch (_) {
        showToast('複製失敗，請手動反白複製', true);
      }
    });
    document.getElementById('pmSongSel').addEventListener('change', (e) => { pmSlug = e.target.value; pmRefresh(); });
    async function openProjectFolder(slugOverride = '') {
      const slug = slugOverride || pmSlug || (document.getElementById('pmSongSel')?.value || '');
      const resp = await fetch('/api/project/open-folder', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ slug }),
      });
      const res = await resp.json();
      if (resp.ok && res.ok) showToast(`已用 ${res.opener} 開啟資料夾：${res.folder}`);
      else showToast(res.error || '無法開啟資料夾', true);
    }
    document.getElementById('pmOpenFolderBtn').addEventListener('click', () => openProjectFolder());
    document.getElementById('pmOpenSongBtn').addEventListener('click', async () => {
      const slug = document.getElementById('pmSongSel').value;
      if (!slug) return;
      const resp = await fetch('/api/project/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ step: 'switch', slug }),
      });
      const res = await resp.json();
      if (resp.ok && res.ok) {
        projectModal.style.display = 'none';
        location.reload();
      } else {
        showToast(res.error || '無法開啟歌曲', true);
      }
    });
    document.getElementById('pmFetchBtn').addEventListener('click', async () => {
      const v = (document.getElementById('pmUrlIn').value || '').trim();
      if (!v) { showToast('請貼上 YouTube 連結或本地音檔路徑', true); return; }
      const chosen = await showPromptDialog(
        '請輸入專案名稱（取消則不匯入）：',
        pmSlug || 'my-song',
        'my-song'
      );
      if (chosen === null) return;
      const slug = pmSlugify(chosen);
      if (!slug) { showToast('名稱無效，請使用英文、數字或連字號', true); return; }
      pmSlug = slug;
      const payload = { step: 'fetch', slug };
      if (v.startsWith('http://') || v.startsWith('https://')) payload.url = v;
      else payload.audio = v;
      const resp = await fetch('/api/project/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const res = await resp.json();
      if (!resp.ok) showToast(res.error || '匯入失敗', true);
      else showToast(`已開始匯入專案「${slug}」...`);
      pmRefresh();
    });
    async function pmRunStep(step) {
      const slug = pmSlug || document.getElementById('pmSongSel').value || '';
      if (!slug && step !== 'setup_ml') { showToast('請先選擇或匯入一首歌', true); return; }
      const resp = await fetch('/api/project/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ step, slug }),
      });
      const res = await resp.json();
      if (!resp.ok) showToast(res.error || '執行失敗', true);
      else if (step === 'setup_ml') showToast('已開始在背景安裝 ML 環境，請查看下方日誌...');
      pmRefresh();
    }
    document.getElementById('pmAutoAllBtn').addEventListener('click', () => pmRunStep('auto_all'));
    async function pmTrimAudio(restore = false) {
      const slug = pmSlug || document.getElementById('pmSongSel').value || '';
      if (!slug) { showToast('請先選擇或匯入一首歌', true); return; }
      const start = (document.getElementById('pmTrimStartIn').value || '').trim();
      const end = (document.getElementById('pmTrimEndIn').value || '').trim();
      if (!restore && !start && !end) { showToast('請輸入起點或終點（例如 00:30 / 03:30）', true); return; }
      const resp = await fetch('/api/project/trim', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ slug, start, end, restore }),
      });
      const res = await resp.json();
      if (resp.ok && res.ok) {
        showToast(restore ? `已還原 ${slug} 完整音訊` : `已裁剪 ${slug} 的 source.wav`);
        pmRefresh();
      } else {
        showToast(res.error || '裁剪失敗', true);
      }
    }
    document.getElementById('pmTrimBtn').addEventListener('click', () => pmTrimAudio(false));
    document.getElementById('pmTrimRestoreBtn').addEventListener('click', () => pmTrimAudio(true));
    document.getElementById('pmMuscBtn').addEventListener('click', () => pmRunStep('auto_ai'));
    document.getElementById('pmFastBtn').addEventListener('click', () => pmRunStep('fast'));
    document.getElementById('pmSepBtn').addEventListener('click', () => pmRunStep('separate'));
    document.getElementById('pmVoiceBtn').addEventListener('click', () => pmRunStep('voice'));
    document.getElementById('pmRestoreVoiceBtn').addEventListener('click', async () => {
      const slug = pmSlug || document.getElementById('pmSongSel').value || '';
      if (!slug) { showToast('請先選擇歌曲', true); return; }
      const resp = await fetch('/api/project/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ step: 'restore_voice', slug }),
      });
      const res = await resp.json();
      if (resp.ok && res.ok) {
        showToast(`✓ 已還原人聲備份：${res.restoredFrom}`);
        projectModal.style.display = 'none';
        location.reload();
      } else {
        showToast(res.error || '找不到可還原的人聲備份', true);
      }
    });
    document.getElementById('pmSetupMlBtn').addEventListener('click', () => pmRunStep('setup_ml'));
    document.getElementById('pmCancelBtn').addEventListener('click', async () => {
      await fetch('/api/project/cancel', { method: 'POST' });
      showToast('已送出取消請求');
      pmRefresh();
    });
    document.getElementById('pmOpenMuscWebBtn').addEventListener('click', () => {
      window.open('https://muscriptor.kyutai.org', '_blank', 'noopener');
      showToast('已開啟 MuScriptor 網頁（可按 Ctrl+O 開資料夾拖入 source.wav）');
    });
    document.getElementById('pmImportMidBtn').addEventListener('click', () => {
      const slug = pmSlug || document.getElementById('pmSongSel').value;
      if (!slug) { showToast('請先選擇或匯入一首歌', true); return; }
      document.getElementById('pmImportMidIn').click();
    });
    document.getElementById('pmImportMidIn').addEventListener('change', async (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      const slug = pmSlug || document.getElementById('pmSongSel').value;
      const buf = await file.arrayBuffer();
      const bytes = new Uint8Array(buf);
      let bin = '';
      for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
      const b64 = btoa(bin);
      showToast(`正在匯入 ${file.name} 並分析對齊...`);
      const resp = await fetch('/api/project/import-midi', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ slug, filename: file.name, dataBase64: b64 }),
      });
      const res = await resp.json();
      e.target.value = '';
      if (resp.ok && res.ok) {
        projectModal.style.display = 'none';
        location.reload();
      } else {
        showToast(res.error || '匯入 MIDI 失敗', true);
      }
    });

    // ---- Integrated Lyrics Editor & Auto-Fill Modal ----
    const lyricsModal = document.getElementById('lyricsModal');
    const lmTextIn = document.getElementById('lmTextIn');

    function tokenizeLyricsText(raw) {
      const units = [];
      let text = String(raw || '');
      if (text.startsWith('---')) {
        const parts = text.split('---');
        if (parts.length >= 3) text = parts.slice(2).join('---');
      }
      for (const rawLine of text.split(/\\r?\\n/)) {
        let line = rawLine.trim();
        if (!line || line.startsWith('#') || line.startsWith('<!--') || /^[-*_]{3,}$/.test(line)) continue;
        line = line.replace(/^[>\\-\\*\\+]\\s+/, '').replace(/\\*\\*|__|`/g, '').trim();
        if (!line) continue;
        const matches = line.match(/[A-Za-z]+(?:'[A-Za-z]+)?|[\\u4e00-\\u9fff\\u3400-\\u4dbf]/g);
        if (matches) units.push(...matches);
      }
      return units;
    }

    document.getElementById('lyricsModalBtn').addEventListener('click', async () => {
      lyricsModal.style.display = 'flex';
      const resp = await fetch('/api/project/lyrics');
      if (resp.ok) {
        const res = await resp.json();
        lmTextIn.value = res.text || '';
      }
      lmTextIn.focus();
    });
    document.getElementById('lmCloseBtn').addEventListener('click', () => {
      lyricsModal.style.display = 'none';
    });
    document.getElementById('lmSaveBtn').addEventListener('click', async () => {
      const resp = await fetch('/api/project/lyrics', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: lmTextIn.value }),
      });
      if (resp.ok) showToast('✓ 已儲存歌詞原稿（lyrics.md）');
      else showToast('儲存歌詞失敗', true);
    });
    document.getElementById('lmClearBtn').addEventListener('click', () => {
      if (!data) return;
      pushUndo();
      let cleared = 0;
      data.notes.forEach(n => {
        if (n.isLead && n.lyric) { n.lyric = ''; cleared++; }
      });
      drawAll();
      showToast(`已清空 ${cleared} 顆主唱歌詞（Ctrl+Z 可復原）`);
    });
    document.getElementById('lmAutoFillBtn').addEventListener('click', async () => {
      if (!data) return;
      const units = tokenizeLyricsText(lmTextIn.value);
      if (units.length === 0) {
        showToast('沒有可填入的歌詞字詞', true);
        return;
      }
      // Save lyrics.md in the background too so PDF punctuation restore stays in sync
      fetch('/api/project/lyrics', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: lmTextIn.value }),
      });
      const leads = data.notes
        .filter(n => n.isLead)
        .sort((a, b) => a.startBeat - b.startBeat || b.midi - a.midi);
      if (leads.length === 0) {
        showToast('找不到主唱音符（isLead），請先選取或產生主唱軌', true);
        return;
      }
      let startIdx = 0;
      if (selectedId !== null) {
        const found = leads.findIndex(n => n.id === selectedId);
        if (found >= 0) startIdx = found;
      }
      pushUndo();
      let placed = 0;
      for (let i = 0; i < units.length && (startIdx + i) < leads.length; i++) {
        leads[startIdx + i].lyric = units[i];
        placed++;
      }
      lyricsModal.style.display = 'none';
      drawAll();
      showToast(`✓ 已自動填入 ${placed}/${units.length} 字（從第 ${startIdx + 1} 顆主唱音開始，Ctrl+Z 可復原）`);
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

    window.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        const openModals = [
          document.getElementById('lyricsModal'),
          document.getElementById('projectModal'),
          document.getElementById('exportModal'),
        ];
        for (const m of openModals) {
          if (m && m.style.display && m.style.display !== 'none') {
            m.style.display = 'none';
            return;
          }
        }
        const mp = document.getElementById('mixerPanel');
        if (mp && mp.classList.contains('open')) {
          mp.classList.remove('open');
          document.getElementById('mixerBtn')?.classList.remove('active');
          return;
        }
        if (isPlaying) { stopPlay(); return; }
        if (selectedId !== null || selectedIds.size > 0) {
          selectedId = null;
          selectedIds.clear();
          updateSelBar();
          drawAll();
        }
        return;
      }
      const mod = e.ctrlKey || e.metaKey;
      if (mod && e.key.toLowerCase() === 's') { e.preventDefault(); saveState(); return; }
      if (mod && e.key.toLowerCase() === 'z') { e.preventDefault(); doUndo(); return; }
      if (mod && e.key.toLowerCase() === 'o') { e.preventDefault(); openProjectFolder(); return; }
      const tag = (e.target && e.target.tagName ? e.target.tagName : '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
      if (e.code === 'Space' || e.key === ' ') {
        e.preventDefault();
        e.stopPropagation();
        if (document.activeElement && document.activeElement.tagName === 'BUTTON') {
          document.activeElement.blur();
        }
        isPlaying ? stopPlay() : startPlay();
        return;
      }
      if (mod && e.key.toLowerCase() === 'c') { e.preventDefault(); copySelected(); return; }
      if (mod && e.key.toLowerCase() === 'v') { e.preventDefault(); pasteAtPlayhead(); return; }
      if (e.key === 'Tab') { e.preventDefault(); jumpLead(e.shiftKey ? -1 : 1); }
      else if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); deleteSelected(); }
    }, true);

    window.addEventListener('resize', resizeCanvases);

    (async () => {
      const resp = await fetch('/api/data');
      data = await resp.json();
      audioOffsetSec = Number(data.audioOffsetSec || 0);
      document.getElementById('audioOffIn').value = audioOffsetSec;
      document.getElementById('bpmIn').value = Number(data.bpm || 124).toFixed(2);
      nextNewId = Math.max(10000, ...(data.notes || []).map(n => n.id || 0)) + 1;
      if (data.audio && data.audio.mix) {
        player.src = '/audio/mix';
        loadPeaks('mix');
      }
      resizeCanvases();
      hscroll.scrollLeft = data.empty ? 0 : Math.max(0, 46 * BEAT_W); // Jump to M12-M13!
      curBeat = data.empty ? 0 : 48;
      drawAll();
      if (data.empty) {
        projectModal.style.display = 'flex';
        pmRefresh();
      }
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
    import mido
    from muscriptor_to_musicxml import compute_symbolic_chords, read_track_notes_beats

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


def _wire_companion_audio(init_data: dict, base_dir: Path) -> None:
    """Attach sibling source.wav / demucs stems if present in base_dir."""
    source_wav = base_dir / "source.wav"
    if not source_wav.exists():
        return

    def _rel(p: Path) -> str:
        try:
            return str(p.resolve().relative_to(ROOT_DIR.resolve()))
        except ValueError:
            return str(p.resolve())

    voc = base_dir / "demucs" / "htdemucs_ft" / "source" / "vocals.wav"
    inst = base_dir / "demucs" / "htdemucs_ft" / "source" / "no_vocals.wav"
    init_data["audio"] = {
        "mix": _rel(source_wav),
        "vocals": _rel(voc if voc.exists() else source_wav),
        "accompaniment": _rel(inst if inst.exists() else source_wav),
    }


def _load_musicxml_root(xml_path: Path) -> ET.Element:
    """Load MusicXML root element from `.musicxml`, `.xml`, or compressed `.mxl`."""
    if xml_path.suffix.lower() == ".mxl":
        with zipfile.ZipFile(xml_path, "r") as zf:
            target_name: str | None = None
            if "META-INF/container.xml" in zf.namelist():
                container = ET.fromstring(zf.read("META-INF/container.xml"))
                rf = container.find(".//{*}rootfile")
                if rf is None:
                    rf = container.find(".//rootfile")
                if rf is not None and rf.get("full-path"):
                    target_name = rf.get("full-path")
            if not target_name or target_name not in zf.namelist():
                cands = [
                    n for n in zf.namelist()
                    if not n.startswith("META-INF/") and n.lower().endswith((".musicxml", ".xml"))
                ]
                if not cands:
                    raise ValueError(f"MXL archive contains no MusicXML score: {xml_path}")
                target_name = cands[0]
            return ET.fromstring(zf.read(target_name))
    return ET.parse(xml_path).getroot()


_STEP_TO_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_KIND_TO_SUFFIX = {
    "major": "",
    "minor": "m",
    "dominant": "7",
    "major-seventh": "maj7",
    "minor-seventh": "m7",
    "diminished": "dim",
    "augmented": "aug",
    "suspended-fourth": "sus4",
    "suspended-second": "sus2",
}


def build_state_from_musicxml(xml_path: Path) -> dict:
    """Parse a `.musicxml` / `.xml` / `.mxl` file into a Piano Roll state dict."""
    root = _load_musicxml_root(xml_path)

    title = (
        (root.findtext("./work/work-title") or "").strip()
        or (root.findtext("./movement-title") or "").strip()
        or xml_path.stem
    )

    bpm = 120.0
    for snd in root.findall(".//sound"):
        t = snd.get("tempo")
        if t:
            try:
                bpm = float(t)
                break
            except ValueError:
                pass
    else:
        pm = root.findtext(".//metronome/per-minute")
        if pm:
            try:
                bpm = float(pm)
            except ValueError:
                pass

    key_fifths = 0
    kf_text = root.findtext(".//attributes/key/fifths")
    if kf_text is not None:
        try:
            key_fifths = int(kf_text)
        except ValueError:
            pass

    part_names: dict[str, str] = {}
    for sp in root.findall("./part-list/score-part"):
        pid = sp.get("id") or ""
        pname = (sp.findtext("part-name") or "").strip().lower()
        if pid:
            part_names[pid] = pname

    all_notes: list[dict] = []
    chords_raw: list[dict] = []
    total_beats = 0.0
    nid = 1

    parts = root.findall("./part")
    for p_idx, part in enumerate(parts):
        pid = part.get("id") or ""
        pname = part_names.get(pid, "")
        if p_idx == 0:
            layer = "voice"
        elif "bass" in pname:
            layer = "bass"
        elif "guitar" in pname:
            layer = "guitar"
        else:
            layer = "other"

        divisions = 1
        beats_per_bar = 4.0
        meas_start_beat = 0.0
        active_ties: dict[tuple[str, int], dict] = {}

        for meas in part.findall("measure"):
            attrs = meas.find("attributes")
            if attrs is not None:
                div_el = attrs.find("divisions")
                if div_el is not None and div_el.text:
                    divisions = max(1, int(float(div_el.text)))
                time_el = attrs.find("time")
                if time_el is not None:
                    b_txt = time_el.findtext("beats")
                    bt_txt = time_el.findtext("beat-type")
                    if b_txt and bt_txt:
                        try:
                            beats_per_bar = float(b_txt) * (4.0 / float(bt_txt))
                        except ValueError:
                            pass

            cur_beat = 0.0
            max_cur_beat = 0.0
            for el in meas:
                if el.tag == "backup":
                    cur_beat = max(0.0, cur_beat - float(el.findtext("duration") or "0") / divisions)
                    continue
                if el.tag == "forward":
                    cur_beat += float(el.findtext("duration") or "0") / divisions
                    max_cur_beat = max(max_cur_beat, cur_beat)
                    continue
                if el.tag == "harmony" and p_idx == 0:
                    rstep = (el.findtext("root/root-step") or "").strip().upper()
                    if rstep in _STEP_TO_PC:
                        ralter = int(round(float(el.findtext("root/root-alter") or "0")))
                        rpc = (_STEP_TO_PC[rstep] + ralter) % 12
                        kind = (el.findtext("kind") or "major").strip().lower()
                        off = float(el.findtext("offset") or "0") / divisions
                        qual = "minor" if "minor" in kind else ("major" if kind == "major" else kind)
                        suffix = _KIND_TO_SUFFIX.get(kind, "m" if "minor" in kind else "")
                        chords_raw.append({
                            "startBeat": round(meas_start_beat + cur_beat + off, 3),
                            "rootPc": rpc,
                            "quality": qual,
                            "label": PC_NAMES[rpc] + suffix,
                        })
                    continue
                if el.tag != "note":
                    continue

                dur = float(el.findtext("duration") or "0") / divisions
                is_chord = el.find("chord") is not None
                voice_id = (el.findtext("voice") or "1").strip()
                ties = {t.get("type") for t in el.findall("tie")}
                pel = el.find("pitch")

                if pel is not None and dur > 0:
                    step = (pel.findtext("step") or "C").strip().upper()
                    alter = int(round(float(pel.findtext("alter") or "0")))
                    octave = int(pel.findtext("octave") or "4")
                    midi = (octave + 1) * 12 + _STEP_TO_PC.get(step, 0) + alter
                    st = meas_start_beat + cur_beat
                    en = st + dur
                    lyric = (el.findtext("lyric/text") or "").strip()

                    tie_key = (voice_id, midi)
                    if "stop" in ties and tie_key in active_ties:
                        prev = active_ties[tie_key]
                        prev["endBeat"] = round(max(prev["endBeat"], en), 3)
                        if lyric and not prev["lyric"]:
                            prev["lyric"] = lyric
                        if "start" not in ties:
                            del active_ties[tie_key]
                    else:
                        item = {
                            "id": nid,
                            "layer": layer,
                            "midi": midi,
                            "startBeat": round(st, 3),
                            "endBeat": round(en, 3),
                            "isLead": (p_idx == 0 and not is_chord),
                            "lyric": lyric,
                        }
                        all_notes.append(item)
                        nid += 1
                        if "start" in ties:
                            active_ties[tie_key] = item

                if not is_chord:
                    cur_beat += dur
                    max_cur_beat = max(max_cur_beat, cur_beat)

            meas_len = max_cur_beat if max_cur_beat > 0 else beats_per_bar
            meas_start_beat += meas_len
            total_beats = max(total_beats, meas_start_beat)

    all_notes.sort(key=lambda x: (x["startBeat"], -x["midi"]))
    for i, item in enumerate(all_notes, start=1):
        item["id"] = i

    chords_raw.sort(key=lambda c: c["startBeat"])
    chords_out: list[dict] = []
    for idx, ch in enumerate(chords_raw):
        end_b = chords_raw[idx + 1]["startBeat"] if idx + 1 < len(chords_raw) else max(total_beats, ch["startBeat"] + 2.0)
        chords_out.append({
            "startBeat": ch["startBeat"],
            "endBeat": round(max(ch["startBeat"] + 0.25, end_b), 3),
            "rootPc": ch["rootPc"],
            "quality": ch["quality"],
            "label": ch["label"],
        })

    state = {
        "title": title,
        "bpm": round(bpm, 2),
        "keyFifths": key_fifths,
        "totalBeats": round(max(total_beats, 4.0), 2),
        "audio": {},
        "chords": chords_out,
        "notes": all_notes,
    }
    _wire_companion_audio(state, xml_path.parent)
    return state


def prepare_state_for_input(
    input_path: Path,
    state_path: Path | None = None,
    output_path: Path | None = None,
    *,
    key_fifths: int = -1,
    rebuild: bool = False,
) -> tuple[Path, Path]:
    """Resolve/build Piano Roll state JSON and MusicXML output path for a given input file."""
    inp = input_path.resolve()
    suf = inp.suffix.lower()
    if suf == ".json":
        st = state_path.resolve() if state_path else inp
        if output_path:
            ox = output_path.resolve()
        elif inp.name.endswith("-pianoroll.json"):
            ox = inp.with_name(inp.name.replace("-pianoroll.json", "-FINAL.musicxml"))
        else:
            ox = inp.with_suffix(".musicxml")
        return st, ox

    if suf in {".musicxml", ".xml", ".mxl"}:
        st = state_path.resolve() if state_path else inp.with_name(f"{inp.stem}-pianoroll.json")
        ox = output_path.resolve() if output_path else (inp if suf in {".musicxml", ".xml"} else inp.with_suffix(".musicxml"))
        if rebuild or not st.exists() or inp.stat().st_mtime > st.stat().st_mtime:
            data = build_state_from_musicxml(inp)
            st.parent.mkdir(parents=True, exist_ok=True)
            st.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return st, ox

    if suf in {".mid", ".midi"}:
        st = state_path.resolve() if state_path else inp.with_name(f"{inp.stem}-pianoroll.json")
        ox = output_path.resolve() if output_path else inp.with_name(f"{inp.stem}-pianoroll.musicxml")
        if rebuild or not st.exists() or inp.stat().st_mtime > st.stat().st_mtime:
            data = build_initial_state(inp, None, key_fifths=key_fifths)
            _wire_companion_audio(data, inp.parent)
            st.parent.mkdir(parents=True, exist_ok=True)
            st.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return st, ox

    raise ValueError(f"不支援的檔案格式：{inp.suffix}（支援 .musicxml / .mxl / .xml / .mid / .midi / .json）")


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


def _find_companion_bars_json(state_path: Path) -> Path | None:
    """Locate `*-bars.json` sitting alongside the song's `*-pianoroll.json`."""
    stem = state_path.name
    if stem.endswith("-pianoroll.json"):
        cand = state_path.with_name(stem.replace("-pianoroll.json", "-bars.json"))
        if cand.exists():
            return cand
    matches = sorted(state_path.parent.glob("*-bars.json"))
    return matches[0] if matches else None


def refine_pianoroll_state(
    data: dict,
    *,
    bars_json: Path | None = None,
    state_path: Path | None = None,
    target_layer: str | None = None,
    min_dur: float = 0.08,
    fold_octaves: bool = True,
    viterbi: bool = True,
    repeat_consensus: bool = True,
) -> tuple[dict, dict]:
    """Run automated ghost cleanup, octave folding, Viterbi smoothing, and repeat voting on Piano Roll state.

    Modifies only the chosen lead vocal layer (default: `game` if present, else `isLead`/`voice`),
    preserving all accompaniment reference layers untouched.
    """
    notes_all = [dict(n) for n in data.get("notes", [])]
    if not notes_all:
        return data, {"layer": "none", "before": 0, "after": 0, "removed": 0, "pitchChanged": 0, "repeatVotesChanged": 0}

    # Choose target lead layer automatically (prefer MuScriptor voice/lead over GAME)
    if target_layer:
        layer = target_layer
    elif any(n.get("layer") == "voice" and n.get("isLead") for n in notes_all):
        layer = "lead"
    elif any(n.get("layer") == "voice" for n in notes_all):
        layer = "voice"
    elif any(n.get("isLead") for n in notes_all):
        layer = "lead"
    else:
        layer = "game"

    def _is_target(n: dict) -> bool:
        if layer == "lead":
            return bool(n.get("isLead"))
        return n.get("layer") == layer

    target_raw = [n for n in notes_all if _is_target(n)]
    other_notes = [n for n in notes_all if not _is_target(n)]
    if not target_raw:
        return data, {"layer": layer, "before": 0, "after": 0, "removed": 0, "pitchChanged": 0, "repeatVotesChanged": 0}

    bpm = float(data.get("bpm") or 120.0)
    spb = 60.0 / max(1.0, bpm)
    key_fifths = int(data.get("keyFifths", 0))
    key_mode = str(data.get("keyMode") or "major")

    chords: list[ChordEvent] = []
    for c in data.get("chords") or []:
        try:
            chords.append(
                ChordEvent(
                    start=float(c["startBeat"]) * spb,
                    end=float(c["endBeat"]) * spb,
                    root_pc=int(c["rootPc"]),
                    quality=str(c.get("quality") or "major"),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue

    target_raw.sort(key=lambda x: (float(x["startBeat"]), -int(x["midi"])))
    note_events = [
        NoteEvent(
            start=float(n["startBeat"]) * spb,
            end=max(float(n["startBeat"]) * spb + 0.01, float(n["endBeat"]) * spb),
            midi=int(n["midi"]),
            lyric=(n.get("lyric") or "") or None,
        )
        for n in target_raw
    ]
    before_cnt = len(note_events)
    cleaned_events = clean_melody_notes(
        note_events,
        key_fifths=key_fifths,
        key_mode=key_mode,
        chords=chords or None,
        min_dur=min_dur,
        fold_octaves=fold_octaves,
        viterbi=viterbi,
    )
    vocal_range = list(compute_vocal_range(cleaned_events, margin=4))

    # Count pitch changes on matched timestamps
    pitch_changed = 0
    ev_i = 0
    for orig in note_events:
        while ev_i < len(cleaned_events) and cleaned_events[ev_i].end < orig.start - 0.04:
            ev_i += 1
        if ev_i < len(cleaned_events) and abs(cleaned_events[ev_i].start - orig.start) <= 0.08:
            if cleaned_events[ev_i].midi != orig.midi:
                pitch_changed += 1

    # Convert back to Piano Roll note dicts with fresh IDs after existing max ID
    next_id = max((int(n.get("id") or 0) for n in notes_all), default=0) + 1
    out_layer_name = "game" if layer == "game" else (target_raw[0].get("layer") or "voice")
    refined_dicts: list[dict] = []
    for ev in cleaned_events:
        refined_dicts.append({
            "id": next_id,
            "layer": out_layer_name,
            "midi": int(ev.midi),
            "startBeat": round(ev.start / spb, 3),
            "endBeat": round(max(ev.start / spb + 0.125, ev.end / spb), 3),
            "isLead": True,
            "lyric": ev.lyric or "",
        })
        next_id += 1

    # Optional cross-repeat majority voting using companion *-bars.json
    rep_changed = 0
    if repeat_consensus and bars_json is not None and bars_json.exists():
        bdata = json.loads(bars_json.read_text(encoding="utf-8"))
        rep_map: dict[int, int] = {}
        for sec in bdata.get("sections") or []:
            rep = sec.get("repeatOf")
            if not rep:
                continue
            s0, s1 = int(sec["startBar"]), int(sec["endBar"])
            src0 = int(rep["srcStartBar"])
            for bn in range(s0, s1 + 1):
                rep_map[bn] = src0 + (bn - s0)
        if rep_map:
            by_bar: dict[int, list[dict]] = {}
            for nd in refined_dicts:
                bn = int(float(nd["startBeat"]) // 4.0) + 1
                by_bar.setdefault(bn, []).append({
                    "midi": int(nd["midi"]),
                    "beat": float(nd["startBeat"]) - (bn - 1) * 4.0,
                    "ref": nd,
                })
            voted, rep_changed = apply_repeat_consensus(by_bar, rep_map)
            for bn, items in voted.items():
                for orig_it, new_it in zip(by_bar.get(bn, []), items):
                    orig_it["ref"]["midi"] = int(new_it["midi"])

    merged = other_notes + refined_dicts
    merged.sort(key=lambda x: (float(x["startBeat"]), -int(x["midi"])))
    new_data = dict(data)
    new_data["notes"] = merged

    # Auto-align MuScriptor MIDI layers & chords directly to source.wav onset envelope (no GAME needed)
    mix_rel = (new_data.get("audio") or {}).get("mix") or ""
    mix_wav = resolve_audio_path(mix_rel, ROOT_DIR, state_path) if mix_rel else None
    midi_shift = 0.0
    if mix_wav is not None and mix_wav.exists() and new_data["notes"]:
        midi_shift = estimate_audio_beat_shift(mix_wav, new_data["notes"], bpm)
        if abs(midi_shift) >= 1e-6:
            apply_backing_beat_shift(new_data, midi_shift)

    # Auto-fill empty chord bars (carry-forward / backfill) so MuseScore never gets blank measures
    total_b = max(
        float(new_data.get("totalBeats") or 64.0),
        max((float(n["endBeat"]) for n in new_data["notes"]), default=64.0),
    )
    filled_chords, chords_filled = fill_empty_chords(new_data.get("chords") or [], total_b)
    if chords_filled > 0:
        new_data["chords"] = filled_chords

    stats = {
        "layer": layer,
        "before": before_cnt,
        "after": len(refined_dicts),
        "removed": max(0, before_cnt - len(refined_dicts)),
        "pitchChanged": pitch_changed,
        "repeatVotesChanged": rep_changed,
        "midiShiftBeats": midi_shift,
        "chordsFilled": chords_filled,
        "vocalRange": vocal_range,
    }
    return new_data, stats


def make_handler(state_path: Path | None, out_xml: Path | None):
    from listening.jobs import JobRunner, list_songs, step_status

    peaks_cache: dict[str, dict] = {}
    state_box: dict[str, Path | None] = {"state_path": state_path, "out_xml": out_xml}
    job_runner = JobRunner(ROOT_DIR)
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
            if parsed.path == "/api/project/lyrics":
                sp = state_box["state_path"]
                lp = sp.parent / "lyrics.md" if sp is not None else None
                self._json(200, {"text": lp.read_text(encoding="utf-8") if (lp and lp.exists()) else ""})
                return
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
            if parsed.path == "/api/projects":
                songs_dir = get_songs_dir(ROOT_DIR)
                qs = urllib.parse.parse_qs(parsed.query)
                sp = state_box["state_path"]
                cur_slug = (qs.get("slug") or [""])[0] or (
                    sp.parent.name if (sp is not None and sp.parent.parent == songs_dir) else ""
                )
                gpu_pct = None
                vals = []
                for p in sorted(Path("/sys/class/drm").glob("card*/device/gpu_busy_percent")):
                    try:
                        vals.append(int(p.read_text().strip()))
                    except Exception:
                        pass
                if vals:
                    gpu_pct = max(vals)
                ml_ready = (get_venv_dir(ROOT_DIR) / "bin" / "muscriptor").exists()
                self._json(200, {
                    "songs": list_songs(songs_dir),
                    "currentSlug": cur_slug,
                    "steps": step_status(songs_dir, cur_slug) if cur_slug else {},
                    "gpuPct": gpu_pct,
                    "mlReady": ml_ready,
                    "job": job_runner.snapshot(),
                })
                return
            if parsed.path == "/api/data":
                sp = state_box["state_path"]
                if sp is None or not sp.exists():
                    self._json(200, {
                        "bpm": 120.0,
                        "keyFifths": 0,
                        "audioOffsetSec": 0.0,
                        "totalBeats": 32.0,
                        "audio": {},
                        "chords": [],
                        "notes": [],
                        "empty": True,
                    })
                    return
                self._json(200, json.loads(sp.read_text(encoding="utf-8")))
                return
            if parsed.path.startswith("/api/peaks/"):
                sp = state_box["state_path"]
                if sp is None or not sp.exists():
                    self.send_error(404)
                    return
                track = parsed.path.split("/", 3)[3]
                if track not in peaks_cache:
                    data = json.loads(sp.read_text(encoding="utf-8"))
                    rel = (data.get("audio") or {}).get(track)
                    if not rel:
                        self.send_error(404)
                        return
                    wav_path = resolve_audio_path(rel, ROOT_DIR, sp)
                    if not wav_path.exists():
                        self.send_error(404)
                        return
                    peaks_cache[track] = _compute_wav_peaks(wav_path)
                self._json(200, peaks_cache[track])
                return
            if parsed.path.startswith("/audio/"):
                sp = state_box["state_path"]
                if sp is None or not sp.exists():
                    self.send_error(404)
                    return
                track = parsed.path.split("/", 2)[2]
                data = json.loads(sp.read_text(encoding="utf-8"))
                rel = (data.get("audio") or {}).get(track)
                if not rel:
                    self.send_error(404)
                    return
                self._serve_wav(resolve_audio_path(rel, ROOT_DIR, sp))
                return
            self.send_error(404)

        def do_POST(self):
            if self.path == "/api/copy-clipboard":
                length = int(self.headers.get("Content-Length") or "0")
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}") if length > 0 else {}
                text = str(body.get("text") or "")
                cmd = None
                if shutil.which("wl-copy"):
                    cmd = ["wl-copy"]
                elif shutil.which("xclip"):
                    cmd = ["xclip", "-selection", "clipboard"]
                elif shutil.which("xsel"):
                    cmd = ["xsel", "--clipboard", "--input"]
                if not cmd:
                    self._json(501, {"ok": False, "error": "找不到 wl-copy / xclip / xsel"})
                    return
                try:
                    subprocess.run(
                        cmd,
                        input=text.encode("utf-8"),
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=True,
                        timeout=5,
                    )
                    self._json(200, {"ok": True})
                except Exception as exc:
                    self._json(500, {"ok": False, "error": str(exc)})
                return
            if self.path == "/api/project/trim":
                length = int(self.headers.get("Content-Length") or "0")
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}") if length > 0 else {}
                slug = str(body.get("slug") or "").strip()
                start = str(body.get("start") or "").strip()
                end = str(body.get("end") or "").strip()
                restore = bool(body.get("restore"))
                if not slug:
                    self._json(400, {"error": "請先選擇或匯入一首歌"})
                    return
                if not restore and not start and not end:
                    self._json(400, {"error": "請輸入起點或終點"})
                    return
                songs_dir = get_songs_dir(ROOT_DIR).resolve()
                target = (songs_dir / slug).resolve()
                try:
                    target.relative_to(songs_dir)
                except ValueError:
                    self._json(400, {"error": "無效的專案名稱"})
                    return
                venv_py = get_venv_dir(ROOT_DIR) / "bin" / "python"
                py_exe = str(venv_py) if venv_py.exists() else sys.executable
                cmd = [py_exe, str(ROOT_DIR / "tools" / "pipeline.py"), slug, "--step", "trim"]
                if restore:
                    cmd.append("--restore")
                else:
                    if start:
                        cmd.extend(["--start", start])
                    if end:
                        cmd.extend(["--end", end])
                run_cwd = get_data_dir(ROOT_DIR) if str(ROOT_DIR).startswith("/nix/store/") else ROOT_DIR
                run_cwd.mkdir(parents=True, exist_ok=True)
                proc = subprocess.run(cmd, cwd=str(run_cwd), capture_output=True, text=True, errors="replace")
                if proc.returncode != 0:
                    err = (proc.stderr or proc.stdout or "裁剪失敗").strip().splitlines()[-1]
                    self._json(400, {"error": err})
                    return
                peaks_cache.clear()
                self._json(200, {"ok": True, "slug": slug})
                return
            if self.path == "/api/project/open-folder":
                length = int(self.headers.get("Content-Length") or "0")
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}") if length > 0 else {}
                songs_dir = get_songs_dir(ROOT_DIR).resolve()
                slug = str(body.get("slug") or "").strip()
                if slug:
                    target = (songs_dir / slug).resolve()
                    try:
                        target.relative_to(songs_dir)
                    except ValueError:
                        self._json(400, {"error": "無效的專案路徑"})
                        return
                    if not target.exists():
                        target = songs_dir
                else:
                    sp = state_box["state_path"]
                    target = sp.parent.resolve() if sp is not None else songs_dir
                    if not target.exists():
                        target = songs_dir
                ok, opener, folder_or_err = open_folder_in_file_manager(target)
                if not ok:
                    self._json(400, {"error": folder_or_err})
                    return
                self._json(200, {"ok": True, "opener": opener, "folder": folder_or_err})
                return
            if self.path == "/api/project/lyrics":
                sp = state_box["state_path"]
                if sp is None:
                    self._json(400, {"error": "請先建立或開啟專案"})
                    return
                length = int(self.headers.get("Content-Length") or "0")
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                lp = sp.parent / "lyrics.md"
                lp.parent.mkdir(parents=True, exist_ok=True)
                lp.write_text(str(body.get("text") or ""), encoding="utf-8")
                self._json(200, {"ok": True})
                return
            if self.path == "/api/project/import-midi":
                import base64
                length = int(self.headers.get("Content-Length") or "0")
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                slug = str(body.get("slug") or "").strip()
                b64 = str(body.get("dataBase64") or "")
                if not slug or not b64:
                    self._json(400, {"error": "缺少專案名稱或 MIDI 檔案內容"})
                    return
                try:
                    songs_dir = get_songs_dir(ROOT_DIR).resolve()
                    base = (songs_dir / slug).resolve()
                    base.relative_to(songs_dir)
                    base.mkdir(parents=True, exist_ok=True)
                    mid_path = base / "muscriptor.mid"
                    mid_path.write_bytes(base64.b64decode(b64))
                    venv_py = get_venv_dir(ROOT_DIR) / "bin" / "python"
                    py_exe = str(venv_py) if venv_py.exists() else sys.executable
                    pipe = [py_exe, str(ROOT_DIR / "tools" / "pipeline.py"), slug]
                    subprocess.run([*pipe, "--step", "analyze"], check=False, cwd=str(ROOT_DIR))
                    subprocess.run([*pipe, "--step", "game", "--no-gui"], check=False, cwd=str(ROOT_DIR))
                    roll_p = base / f"{slug}-pianoroll.json"
                    if roll_p.exists():
                        state_box["state_path"] = roll_p
                        state_box["out_xml"] = base / f"{slug}-FINAL.musicxml"
                        peaks_cache.clear()
                    self._json(200, {"ok": True, "slug": slug})
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            if self.path == "/api/project/cancel":
                self._json(200, {"ok": job_runner.cancel()})
                return
            if self.path == "/api/project/run":
                length = int(self.headers.get("Content-Length") or "0")
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                slug = str(body.get("slug") or "").strip()
                step = str(body.get("step") or "").strip()
                if step == "setup_ml":
                    setup_sh = ROOT_DIR / "scripts" / "setup-ml.sh"
                    if not setup_sh.exists():
                        self._json(404, {"error": f"找不到安裝腳本：{setup_sh}"})
                        return
                    if (ROOT_DIR / "flake.nix").exists() and shutil.which("nix"):
                        cmd = ["nix", "develop", flake_ref(ROOT_DIR), "--no-write-lock-file", "-c", "bash", str(setup_sh)]
                    else:
                        cmd = ["bash", str(setup_sh)]
                    ok, msg = job_runner.start_background("安裝本機 ML 環境", cmd)
                    self._json(200 if ok else 409, {"ok": ok, "error": None if ok else msg})
                    return
                if not slug:
                    self._json(400, {"error": "Missing slug"})
                    return
                songs_dir = get_songs_dir(ROOT_DIR)
                tools_dir = ROOT_DIR / "tools"
                venv_py = get_venv_dir(ROOT_DIR) / "bin" / "python"
                py_exe = str(venv_py) if venv_py.exists() else sys.executable
                base = songs_dir / slug
                pipe = [py_exe, str(tools_dir / "pipeline.py"), slug]
                if step == "switch":
                    roll_p = base / f"{slug}-pianoroll.json"
                    if not roll_p.exists():
                        if (base / "muscriptor.mid").exists():
                            subprocess.run([*pipe, "--step", "game", "--no-gui"], check=False, cwd=str(ROOT_DIR))
                        elif (base / "source.wav").exists():
                            subprocess.run([*pipe, "--step", "fast"], check=False, cwd=str(ROOT_DIR))
                    if not roll_p.exists():
                        self._json(400, {"error": f"找不到 {slug} 的音訊或骨架，請先匯入音訊。"})
                        return
                    state_box["state_path"] = roll_p
                    state_box["out_xml"] = base / f"{slug}-FINAL.musicxml"
                    peaks_cache.clear()
                    self._json(200, {"ok": True, "slug": slug})
                    return
                if step == "fetch":
                    base.mkdir(parents=True, exist_ok=True)
                    cmd = [*pipe, "--step", "fetch"]
                    if body.get("url"):
                        cmd.extend(["--url", str(body["url"])])
                    elif body.get("audio"):
                        cmd.extend(["--audio", str(body["audio"])])
                    ok, msg = job_runner.start_background(f"匯入音訊：{slug}", cmd)
                    self._json(200 if ok else 409, {"ok": ok, "error": None if ok else msg})
                    return
                if step == "auto_all":
                    # One-click optimum pipeline: MuScriptor on full mix -> Analyze -> Demucs -> voice-only on vocals.wav
                    ok, msg = job_runner.start_background(
                        f"一鍵推薦流程：{slug}",
                        [*pipe, "--step", "auto", "--with-separate", "--with-voice"],
                    )
                    self._json(200 if ok else 409, {"ok": ok, "error": None if ok else msg})
                    return
                if step == "auto_ai":
                    ok, msg = job_runner.start_background(f"MuScriptor + 分析：{slug}", [*pipe, "--step", "auto"])
                    self._json(200 if ok else 409, {"ok": ok, "error": None if ok else msg})
                    return
                if step == "fast":
                    ok, msg = job_runner.start_background(f"快速網格：{slug}", [*pipe, "--step", "fast"])
                    self._json(200 if ok else 409, {"ok": ok, "error": None if ok else msg})
                    return
                if step == "separate":
                    ok, msg = job_runner.start_background(f"分離人聲：{slug}", [*pipe, "--step", "separate"])
                    self._json(200 if ok else 409, {"ok": ok, "error": None if ok else msg})
                    return
                if step == "restore_voice":
                    roll_p = base / f"{slug}-pianoroll.json"
                    candidates = [
                        base / f"{slug}-pianoroll.json.voice.bak",
                        base / f"{slug}-pianoroll.json.pre-vocals.bak",
                        base / f"{slug}-pianoroll.json.bak",
                    ]
                    bak = next((c for c in candidates if c.exists()), None)
                    if bak is None:
                        self._json(404, {"error": f"找不到 {slug} 的人聲備份檔（.voice.bak / .pre-vocals.bak）"})
                        return
                    roll_p.write_bytes(bak.read_bytes())
                    self._json(200, {"ok": True, "restoredFrom": bak.name})
                    return
                if step == "voice":
                    ok, msg = job_runner.start_background(
                        f"人聲強化 (MuScriptor voice)：{slug}",
                        [*pipe, "--step", "voice"],
                    )
                    self._json(200 if ok else 409, {"ok": ok, "error": None if ok else msg})
                    return
                self._json(400, {"error": f"Unknown step: {step}"})
                return
            if self.path == "/api/save":
                sp = state_box["state_path"]
                if sp is None:
                    self._json(400, {"error": "請先建立或開啟專案"})
                    return
                length = int(self.headers.get("Content-Length") or "0")
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                if sp.exists():
                    sp.with_suffix(".json.bak").write_bytes(sp.read_bytes())
                sp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                self._json(200, {"ok": True})
                return
            if self.path == "/api/open-musescore":
                mscore = shutil.which("mscore") or shutil.which("musescore")
                if not mscore:
                    self._json(400, {"error": "找不到 mscore / musescore"})
                    return
                ox = state_box["out_xml"]
                if ox is None or not ox.exists():
                    self._json(400, {"error": "請先執行一次匯出。"})
                    return
                subprocess.Popen([mscore, str(ox)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._json(200, {"ok": True})
                return
            if self.path == "/api/auto-refine":
                length = int(self.headers.get("Content-Length") or "0")
                payload = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
                try:
                    sp = state_box["state_path"]
                    cur_state = payload.get("state")
                    if not isinstance(cur_state, dict):
                        if sp is None or not sp.exists():
                            self._json(400, {"error": "請先建立或開啟專案"})
                            return
                        cur_state = json.loads(sp.read_text(encoding="utf-8"))
                    bars_json = _find_companion_bars_json(sp) if sp is not None else None
                    refined, stats = refine_pianoroll_state(
                        cur_state,
                        bars_json=bars_json,
                        state_path=sp,
                        target_layer=payload.get("layer"),
                        min_dur=float(payload.get("minDur", 0.08)),
                        fold_octaves=bool(payload.get("foldOctaves", True)),
                        viterbi=bool(payload.get("viterbi", True)),
                        repeat_consensus=bool(payload.get("repeatConsensus", True)),
                    )
                    self._json(200, {"ok": True, "notes": refined["notes"], **stats})
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            if self.path == "/api/export":
                length = int(self.headers.get("Content-Length") or "0")
                cfg = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
                try:
                    sys.path.insert(0, str(ROOT_DIR / "tools"))
                    from finalize_score import restore_punctuation_on_notes, write_polyphonic_musicxml
                    sp = state_box["state_path"]
                    ox = state_box["out_xml"]
                    if sp is None or ox is None or not sp.exists():
                        self._json(400, {"error": "請先建立或開啟專案"})
                        return
                    data = json.loads(sp.read_text(encoding="utf-8"))
                    bpm = float(data.get("bpm") or 124.0)
                    key_fifths = int(cfg.get("keyFifths", data.get("keyFifths", -1)))
                    transpose = int(cfg.get("transpose", 0))
                    title = str(cfg.get("title") or data.get("title") or ox.stem)
                    raw_notes = [dict(n) for n in data.get("notes", []) if n.get("isLead") or (n.get("lyric") or "").strip()]
                    raw_notes.sort(key=lambda x: (float(x["startBeat"]), -int(x["midi"])))
                    if transpose != 0:
                        for n in raw_notes:
                            n["midi"] = max(24, min(108, int(n["midi"]) + transpose))
                    chords = [dict(c) for c in data.get("chords", [])]
                    if transpose != 0:
                        for c in chords:
                            c["rootPc"] = (int(c["rootPc"]) + transpose) % 12
                    total_b_est = max(
                        float(data.get("totalBeats") or 64.0),
                        max((float(n["endBeat"]) for n in raw_notes), default=64.0),
                    )
                    chords, _filled_chords = fill_empty_chords(chords, total_b_est)
                    if cfg.get("restorePunct", True):
                        lyr_cand = sp.parent / "lyrics.md"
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
                        out_xml=ox, title=title, bpm=bpm, key_fifths=key_fifths,
                        notes=raw_notes, chords=chords, kept_song_bars=kept_bars,
                        section_labels={}, repeat_start=rep_s, ending1_range=e1, ending2_start=e2, divisions=4,
                    )
                    pdf_name = ""
                    mscore = shutil.which("mscore") or shutil.which("musescore")
                    if mscore:
                        pdf_p = ox.with_suffix(".pdf")
                        subprocess.run([mscore, "-o", str(pdf_p), str(ox)], check=True)
                        pdf_name = pdf_p.name
                    self._json(200, {
                        "ok": True,
                        "xmlName": ox.name,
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
    parser.add_argument("input", nargs="?", type=Path, help="Optional .musicxml / .mxl / .mid / .json file to open directly")
    parser.add_argument("--midi", type=Path, default=None)
    parser.add_argument("--lyrics", type=Path, default=None)
    parser.add_argument("--state", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--key-fifths", type=int, default=-1)
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    if args.input is not None:
        args.state, args.output = prepare_state_for_input(
            args.input,
            args.state,
            args.output,
            key_fifths=args.key_fifths,
            rebuild=args.rebuild,
        )
    else:
        state_p = args.state.resolve() if args.state else None
        out_xml = args.output.resolve() if args.output else None
        if args.midi is not None:
            data_dir = get_data_dir(ROOT_DIR)
            state_p = state_p or (data_dir / "output" / f"{args.midi.stem}-pianoroll.json")
            out_xml = out_xml or state_p.with_name(state_p.name.replace("-pianoroll.json", "-FINAL.musicxml"))
            if args.rebuild or not state_p.exists():
                state_p.parent.mkdir(parents=True, exist_ok=True)
                init_data = build_initial_state(args.midi, args.lyrics, key_fifths=args.key_fifths)
                state_p.write_text(json.dumps(init_data, ensure_ascii=False, indent=2), encoding="utf-8")
        elif state_p is None or not state_p.exists():
            songs_dir = get_songs_dir(ROOT_DIR)
            cands = (
                sorted(songs_dir.glob("*/*-pianoroll.json"), key=lambda p: p.stat().st_mtime, reverse=True)
                if songs_dir.exists()
                else []
            )
            if cands:
                state_p = cands[0].resolve()
                out_xml = out_xml or state_p.with_name(state_p.name.replace("-pianoroll.json", "-FINAL.musicxml"))
            else:
                state_p, out_xml = None, None
        elif out_xml is None:
            out_xml = state_p.with_name(state_p.name.replace("-pianoroll.json", "-FINAL.musicxml"))
        args.state, args.output = state_p, out_xml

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
