#!/usr/bin/env python3
"""
Simplified 4-Stage Listening Studio Dashboard (`http://127.0.0.1:8760/`):
  Stage 1: Import Audio / YouTube URL (+ optional lyrics.md paste box)
  Stage 2: Choose Skeleton Mode
             - Mode A: Full AI Skeleton (MuScriptor on untouched source.wav)
             - Mode B: Lightweight Fast Grid (librosa BPM/key/chords in seconds)
             (+ optional standalone vocal separation for clearer waveform/monitoring)
  Stage 3: Edit Lyrics (Bar Sheet) & All-in-One Piano Roll (edit + integrated Export PDF/MusicXML)
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from listening.paths import get_songs_dir, get_venv_dir, open_folder_in_file_manager

SONGS_DIR = get_songs_dir(ROOT_DIR)
TOOLS_DIR = ROOT_DIR / "tools"
VENV_PY = get_venv_dir(ROOT_DIR) / "bin" / "python"
PYTHON = str(VENV_PY) if VENV_PY.exists() else sys.executable

HTML_PAGE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <link rel="icon" href="/favicon.svg" type="image/svg+xml" />
  <title>Listening 轉譜工作台</title>
  <style>
    :root {
      --bg: #0f1219;
      --card: #171b26;
      --card-2: #1f2535;
      --border: rgba(255,255,255,0.11);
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
      font-family: "Noto Sans", "Noto Sans CJK TC", "Noto Sans TC", "Noto Color Emoji", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      padding: 20px 16px 40px;
    }
    .wrap { max-width: 860px; margin: 0 auto; }
    .brand { display: flex; align-items: center; gap: 12px; margin-bottom: 14px; }
    .brand img { width: 42px; height: 42px; border-radius: 10px; }
    h1 { margin: 0; font-size: 1.38rem; }
    .sub { color: var(--muted); font-size: 0.84rem; margin-top: 2px; }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 15px 18px;
      margin-bottom: 12px;
    }
    .row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
    .grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 10px; }
    button, input, select, textarea {
      background: var(--card-2);
      border: 1px solid var(--border);
      color: var(--text);
      border-radius: 8px;
      padding: 7px 10px;
      font-size: 0.9rem;
      font-family: inherit;
    }
    textarea { width: 100%; min-height: 92px; resize: vertical; line-height: 1.45; }
    button {
      background: var(--card-2);
      border: 1px solid var(--border);
      color: var(--text);
      border-radius: 9px;
      padding: 8px 14px;
      font-size: 0.86rem;
      font-weight: 700;
      cursor: pointer;
    }
    button:hover { border-color: var(--accent); }
    button:disabled { opacity: 0.45; cursor: not-allowed; }
    button.primary { background: var(--accent); border-color: var(--accent); color: #071222; }
    button.go { background: var(--green); border-color: var(--green); color: #041d15; }
    .mode-card {
      background: #131824;
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 12px 14px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      gap: 10px;
    }
    .mode-card.done { border-color: rgba(52,211,153,0.45); }
    .stage-title { font-size: 0.96rem; font-weight: 800; color: #bfdbfe; margin-bottom: 10px; display: flex; align-items: center; justify-content: space-between; }
    .badge { font-size: 0.74rem; padding: 2px 9px; border-radius: 999px; background: rgba(255,255,255,0.08); color: var(--muted); }
    .badge.ok { background: rgba(52,211,153,0.2); color: var(--green); }
    .badge.run { background: rgba(251,191,36,0.2); color: #fde68a; }
    .badge.err { background: rgba(248,113,113,0.2); color: #fecaca; }
    #logBox {
      background: #0a0d14;
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 10px 12px;
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 0.78rem;
      line-height: 1.45;
      color: #cbd5e1;
      height: 160px;
      overflow-y: auto;
      white-space: pre-wrap;
    }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="brand">
      <img src="/favicon.svg" alt="Listening" />
      <div>
        <h1>Listening 轉譜工作台</h1>
        <div class="sub">匯入音訊 → 二選一建立骨架 → All-in-One Piano Roll（編曲、填詞、改和弦、直接匯出 PDF）</div>
      </div>
    </div>

    <div class="card">
      <div class="row" style="justify-content:space-between;">
        <div class="row">
          <label style="font-size:0.84rem;color:var(--muted);">目前歌曲</label>
          <select id="songSel" style="min-width:190px;"></select>
          <button id="refreshBtn">↻ 重新整理</button>
          <button id="openFolderBtn" title="使用檔案總管 (luciole) 開啟專案資料夾 (Ctrl+O)">📂 開啟資料夾</button>
        </div>
        <div class="row">
          <input id="newSlugIn" placeholder="新歌代號 (例: my-song)" style="width:175px;" />
          <button class="primary" id="newSongBtn">+ 新增歌曲</button>
        </div>
      </div>
    </div>

    <div id="jobProgWrap" class="card" style="display:none;">
      <div style="display:flex;justify-content:space-between;align-items:center;font-size:0.82rem;color:#fde68a;margin-bottom:6px;gap:8px;">
        <span id="jobProgText">處理中...</span>
        <div style="display:flex;align-items:center;gap:8px;">
          <span id="jobProgPct"></span>
          <button id="cancelJobBtn" style="padding:2px 9px;font-size:0.76rem;border-color:rgba(248,113,113,0.55);color:#fecaca;">✕ 取消</button>
        </div>
      </div>
      <div style="height:8px;border-radius:999px;background:rgba(255,255,255,0.08);overflow:hidden;">
        <div id="jobProgBar" style="height:100%;width:20%;background:linear-gradient(90deg,#60a5fa,#34d399);border-radius:999px;transition:width 0.35s ease;"></div>
      </div>
    </div>

    <!-- Stage 1 -->
    <div class="card">
      <div class="stage-title">
        <span>1. 匯入音訊與歌詞原稿</span>
        <span class="badge" id="bFetch">未完成</span>
      </div>
      <div class="row">
        <input id="urlIn" placeholder="貼上 YouTube 連結或本地音檔路徑 (.mp3 / .wav / .mp4)" style="flex:1;min-width:260px;" />
        <button class="go" id="fetchBtn">匯入音訊</button>
      </div>
      <details style="margin-top:10px;">
        <summary style="cursor:pointer;font-size:0.82rem;color:var(--muted);">歌詞原稿（lyrics.md — 匯出 PDF 時自動補回標點符號）</summary>
        <div style="margin-top:8px;">
          <textarea id="lyricsIn" placeholder="貼上完整歌詞（含逗號、句號、驚嘆號）..."></textarea>
          <div style="margin-top:6px;display:flex;justify-content:flex-end;">
            <button id="saveLyricsBtn">💾 儲存歌詞原稿</button>
          </div>
        </div>
      </details>
    </div>

    <!-- Stage 2 -->
    <div class="card">
      <div class="stage-title">
        <span>2. 建立歌曲骨架（二選一）</span>
        <span class="badge" id="bSkel">未建立</span>
      </div>
      <div class="grid2">
        <div class="mode-card" id="cardMusc">
          <div>
            <strong style="color:#a5f3fc;">模式 A：完整 AI 骨架（MuScriptor）</strong>
            <div style="font-size:0.78rem;color:var(--muted);margin-top:4px;">直接吃原曲抓齊節拍、調性、和弦、樂隊軌、人聲軌與段落重複表（適合 GPU 電腦，約 3 分鐘）。</div>
          </div>
          <button class="primary" id="muscBtn">執行 MuScriptor 並分析</button>
        </div>
        <div class="mode-card" id="cardFast">
          <div>
            <strong style="color:#fde68a;">模式 B：輕量快速網格（CPU / GPU）</strong>
            <div style="font-size:0.78rem;color:var(--muted);margin-top:4px;">幾秒內抓出 BPM／拍線／調性／基礎和弦，產生空白 Piano Roll 讓你自己畫音符與填詞（各台電腦皆順暢）。</div>
          </div>
          <button id="fastBtn">建立快速空白網格</button>
        </div>
      </div>
      <div class="row" style="margin-top:10px;justify-content:space-between;font-size:0.8rem;color:var(--muted);">
        <span>選用：分離純人聲軌（讓歌詞對齊與波形顯示更清晰，不影響骨架準度）</span>
        <button id="sepBtn" style="padding:5px 11px;font-size:0.8rem;">分離人聲 / 伴奏</button>
      </div>
      <div class="row" style="margin-top:10px;padding-top:10px;border-top:1px solid var(--border);font-size:0.8rem;color:var(--muted);">
        <span>弱 GPU 備案：</span>
        <button id="openMuscWebBtn" title="在瀏覽器開啟 muscriptor.kyutai.org，將 source.wav 拖上去轉檔">🌐 開啟 MuScriptor 網頁</button>
        <button id="importMidBtn" title="匯入從網頁版下載的 .mid（自動存為 muscriptor.mid 並分析對齊）">📥 匯入 .mid</button>
        <input id="importMidIn" type="file" accept=".mid,.midi" style="display:none;" />
      </div>
    </div>

    <!-- Stage 3 -->
    <div class="card">
      <div class="stage-title">
        <span>3. 自動校正、編修與匯出（All-in-One Piano Roll）</span>
        <span class="badge" id="jobPill">待命中</span>
      </div>
      <div class="row">
        <button id="openBarsBtn">開啟歌詞對齊（可選）</button>
        <button class="go" id="openRollBtn" style="flex:1;">🎹 開啟 All-in-One Piano Roll（✨ 自動校正＋編修＋匯出 PDF）</button>
      </div>
      <div style="font-size:0.76rem;color:var(--muted);margin-top:8px;">新建骨架進入 Piano Roll 時會自動套用「鬼音過濾／八度修正／Viterbi 平滑／重複段投票」；你也可隨時在 Piano Roll 右上角點「✨ 自動校正」（支援 Ctrl+Z 復原）或「🎼 匯出 PDF」。</div>
    </div>

    <div class="card">
      <div style="font-size:0.86rem;font-weight:700;margin-bottom:8px;">執行紀錄（Live Log）</div>
      <div id="logBox">尚未執行任何步驟。</div>
    </div>
  </div>

  <script>
    let currentSlug = '';
    let pollTimer = null;

    function slugify(s) {
      return (s || '').trim().toLowerCase().replace(/[^a-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '');
    }

    async function fetchStatus(slug = currentSlug) {
      const q = slug ? `?slug=${encodeURIComponent(slug)}` : '';
      const resp = await fetch(`/api/status${q}`);
      const data = await resp.json();

      const sel = document.getElementById('songSel');
      sel.innerHTML = '';
      data.songs.forEach(sg => {
        const opt = document.createElement('option');
        opt.value = sg;
        opt.textContent = sg;
        sel.appendChild(opt);
      });
      if (data.slug && data.slug !== currentSlug) {
        currentSlug = data.slug;
        loadLyrics(currentSlug);
      } else if (data.slug) {
        currentSlug = data.slug;
      }
      if (currentSlug) sel.value = currentSlug;

      const st = data.steps || {};
      const bf = document.getElementById('bFetch');
      bf.textContent = st.fetch ? '✓ 已匯入' : '未完成';
      bf.className = `badge ${st.fetch ? 'ok' : ''}`;

      const bs = document.getElementById('bSkel');
      if (st.muscriptor && st.analyze) { bs.textContent = '✓ AI 骨架已完成'; bs.className = 'badge ok'; }
      else if (st.roll) { bs.textContent = '✓ 網格已建立'; bs.className = 'badge ok'; }
      else { bs.textContent = '未建立'; bs.className = 'badge'; }
      document.getElementById('cardMusc').classList.toggle('done', !!(st.muscriptor && st.analyze));
      document.getElementById('cardFast').classList.toggle('done', !!st.roll);
      document.getElementById('sepBtn').textContent = st.separate ? '✓ 已分離人聲（可重跑）' : '分離人聲 / 伴奏';

      const pill = document.getElementById('jobPill');
      const progWrap = document.getElementById('jobProgWrap');
      if (data.job.running) {
        pill.textContent = `執行中：${data.job.label}`;
        pill.className = 'badge run';
        progWrap.style.display = 'block';
        document.getElementById('jobProgText').textContent = data.job.progressText || `正在執行：${data.job.label}`;
        const pct = typeof data.job.progressPct === 'number' ? data.job.progressPct : 30;
        document.getElementById('jobProgPct').textContent = typeof data.job.progressPct === 'number' ? `${pct}%` : '';
        document.getElementById('jobProgBar').style.width = `${Math.max(6, Math.min(100, pct))}%`;
      } else if (data.job.lastError) {
        pill.textContent = `失敗：${data.job.label}`;
        pill.className = 'badge err';
        progWrap.style.display = 'none';
      } else {
        pill.textContent = '待命中';
        pill.className = 'badge';
        progWrap.style.display = 'none';
      }

      const logBox = document.getElementById('logBox');
      if (data.job.log) {
        const atBottom = logBox.scrollTop + logBox.clientHeight >= logBox.scrollHeight - 20;
        logBox.textContent = data.job.log;
        if (atBottom) logBox.scrollTop = logBox.scrollHeight;
      }

      const dis = data.job.running || !currentSlug;
      const noAudio = dis || !st.fetch;
      ['fetchBtn', 'openBarsBtn', 'openRollBtn'].forEach(id => {
        document.getElementById(id).disabled = dis;
      });
      ['muscBtn', 'fastBtn', 'sepBtn'].forEach(id => {
        const btn = document.getElementById(id);
        btn.disabled = noAudio;
        btn.title = (!st.fetch && currentSlug) ? '請先完成第 1 步：匯入音訊' : '';
      });

      if (data.job.running && !pollTimer) pollTimer = setInterval(() => fetchStatus(), 1500);
      else if (!data.job.running && pollTimer) { clearInterval(pollTimer); pollTimer = null; }
    }

    async function loadLyrics(slug) {
      if (!slug) return;
      const resp = await fetch(`/api/lyrics?slug=${encodeURIComponent(slug)}`);
      if (resp.ok) {
        const d = await resp.json();
        document.getElementById('lyricsIn').value = d.text || '';
      }
    }

    async function postRun(payload, autoOpen = '') {
      if (!currentSlug) { alert('請先新增或選擇一首歌'); return; }
      payload.slug = currentSlug;
      const resp = await fetch('/api/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const res = await resp.json();
      if (!resp.ok) { alert(res.error || '無法執行'); return; }
      if (autoOpen && !res.background) setTimeout(() => window.open(autoOpen, '_blank'), 600);
      async function openProjectFolder() {
      const resp = await fetch('/api/open-folder', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ slug: currentSlug }),
      });
      const res = await resp.json();
      if (!resp.ok || !res.ok) alert(res.error || '無法開啟資料夾');
    }
    document.getElementById('openFolderBtn').addEventListener('click', () => openProjectFolder());
    window.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'o') {
        e.preventDefault();
        openProjectFolder();
      }
    }, true);

    fetchStatus();
    }

    document.getElementById('songSel').addEventListener('change', (e) => { currentSlug = e.target.value; loadLyrics(currentSlug); fetchStatus(currentSlug); });
    document.getElementById('refreshBtn').addEventListener('click', () => fetchStatus());
    document.getElementById('newSongBtn').addEventListener('click', async () => {
      const slug = slugify(document.getElementById('newSlugIn').value);
      if (!slug) { alert('請輸入英文／數字／連字號代號，例如 my-song'); return; }
      await fetch('/api/new', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ slug }) });
      document.getElementById('newSlugIn').value = '';
      currentSlug = slug;
      loadLyrics(slug);
      fetchStatus(slug);
    });
    document.getElementById('cancelJobBtn').addEventListener('click', async () => {
      const btn = document.getElementById('cancelJobBtn');
      btn.disabled = true;
      btn.textContent = '取消中...';
      await fetch('/api/cancel', { method: 'POST' });
      btn.disabled = false;
      btn.textContent = '✕ 取消';
      async function openProjectFolder() {
      const resp = await fetch('/api/open-folder', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ slug: currentSlug }),
      });
      const res = await resp.json();
      if (!resp.ok || !res.ok) alert(res.error || '無法開啟資料夾');
    }
    document.getElementById('openFolderBtn').addEventListener('click', () => openProjectFolder());
    window.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'o') {
        e.preventDefault();
        openProjectFolder();
      }
    }, true);

    fetchStatus();
    });
    document.getElementById('fetchBtn').addEventListener('click', async () => {
      const v = (document.getElementById('urlIn').value || '').trim();
      if (!v) { alert('請貼上 YouTube 連結或本地音檔路徑'); return; }
      const defaultName = currentSlug || 'my-song';
      const chosen = window.prompt('請輸入此專案名稱（留空取消）：', defaultName);
      if (chosen === null) return;
      const slug = slugify(chosen);
      if (!slug) { alert('名稱無效，請使用英文、數字或連字號，例如 my-song'); return; }
      await fetch('/api/new', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ slug }) });
      currentSlug = slug;
      const p = { step: 'fetch' };
      if (v.startsWith('http://') || v.startsWith('https://')) p.url = v;
      else p.audio = v;
      postRun(p);
    });
    document.getElementById('saveLyricsBtn').addEventListener('click', async () => {
      if (!currentSlug) return;
      const resp = await fetch('/api/lyrics', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ slug: currentSlug, text: document.getElementById('lyricsIn').value }),
      });
      if (resp.ok) alert('歌詞原稿已儲存（lyrics.md）');
    });
    document.getElementById('muscBtn').addEventListener('click', () => postRun({ step: 'auto_ai' }));
    document.getElementById('fastBtn').addEventListener('click', () => postRun({ step: 'fast' }));
    document.getElementById('sepBtn').addEventListener('click', () => postRun({ step: 'separate' }));
    document.getElementById('openBarsBtn').addEventListener('click', () => postRun({ step: 'bars' }, 'http://127.0.0.1:8765/'));
    document.getElementById('openRollBtn').addEventListener('click', () => postRun({ step: 'roll' }, 'http://127.0.0.1:8767/'));
    document.getElementById('openMuscWebBtn').addEventListener('click', () => {
      window.open('https://muscriptor.kyutai.org', '_blank', 'noopener');
    });
    document.getElementById('importMidBtn').addEventListener('click', () => {
      if (!currentSlug()) { alert('請先選擇或建立歌曲專案'); return; }
      document.getElementById('importMidIn').click();
    });
    document.getElementById('importMidIn').addEventListener('change', async (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      const slug = currentSlug();
      const buf = await file.arrayBuffer();
      const bytes = new Uint8Array(buf);
      let bin = '';
      for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
      const b64 = btoa(bin);
      const resp = await fetch('/api/project/import-midi', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ slug, filename: file.name, dataBase64: b64 }),
      });
      const res = await resp.json();
      e.target.value = '';
      if (resp.ok && res.ok) {
        await fetchStatus();
      } else {
        alert(res.error || '匯入 MIDI 失敗');
      }
    });

    async function openProjectFolder() {
      const resp = await fetch('/api/open-folder', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ slug: currentSlug }),
      });
      const res = await resp.json();
      if (!resp.ok || !res.ok) alert(res.error || '無法開啟資料夾');
    }
    document.getElementById('openFolderBtn').addEventListener('click', () => openProjectFolder());
    window.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'o') {
        e.preventDefault();
        openProjectFolder();
      }
    }, true);

    fetchStatus();
  </script>
</body>
</html>
"""


class JobRunner:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.running = False
        self.label = ""
        self.log = ""
        self.last_error = False
        self.current_proc: subprocess.Popen | None = None
        self.cancelled = False
        self.gui_procs: dict[str, subprocess.Popen] = {}

    def start_background(self, label: str, cmd: list[str]) -> tuple[bool, str]:
        with self.lock:
            if self.running:
                return False, f"目前正在執行：{self.label}"
            self.running = True
            self.cancelled = False
            self.label = label
            self.last_error = False
            self.log = f"$ {' '.join(cmd)}\n"

        def _worker():
            import os
            import signal
            try:
                proc = subprocess.Popen(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, errors="replace", cwd=str(ROOT_DIR),
                    start_new_session=True,
                )
                with self.lock:
                    self.current_proc = proc
                assert proc.stdout is not None
                for line in proc.stdout:
                    with self.lock:
                        self.log = (self.log + line)[-16000:]
                rc = proc.wait()
                with self.lock:
                    if self.cancelled:
                        self.log += "\n--- 已取消 ---\n"
                        self.last_error = False
                    else:
                        self.log += f"\n--- 結束 (exit code {rc}) ---\n"
                        self.last_error = rc != 0
            except Exception as exc:
                with self.lock:
                    self.log += f"\n錯誤：{exc}\n"
                    self.last_error = True
            finally:
                with self.lock:
                    self.current_proc = None
                    self.running = False

        threading.Thread(target=_worker, daemon=True).start()
        return True, "started"

    def cancel(self) -> bool:
        import os
        import signal
        with self.lock:
            proc = self.current_proc
            if not self.running or proc is None:
                return False
            self.cancelled = True
            self.log += "\n正在取消工作...\n"
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass
        return True

    def launch_gui(self, key: str, cmd: list[str]) -> None:
        prev = self.gui_procs.get(key)
        if prev is not None and prev.poll() is None:
            prev.terminate()
        self.gui_procs[key] = subprocess.Popen(cmd, cwd=str(ROOT_DIR))
        with self.lock:
            self.log = f"已啟動 ({key})：\n$ {' '.join(cmd)}\n"
            self.last_error = False

    def _parse_progress(self, log: str, label: str) -> tuple[int | None, str]:
        pct: int | None = None
        text = f"正在執行：{label}"
        m_stage = re.findall(r"===\s*\[(\d+)/(\d+)\]\s*([^=]+)===", log)
        if m_stage:
            cur, tot, msg = int(m_stage[-1][0]), int(m_stage[-1][1]), m_stage[-1][2].strip()
            pct = int(round(((cur - 0.5) / max(1, tot)) * 100))
            text = f"階段 {cur}/{tot}：{msg}"
        m_pct = re.findall(r"(\d{1,3}(?:\.\d+)?)%", log[-800:])
        if m_pct and not m_stage:
            pct = max(0, min(100, int(float(m_pct[-1]))))
        return pct, text

    def snapshot(self) -> dict:
        with self.lock:
            pct, ptxt = self._parse_progress(self.log, self.label) if self.running else (None, "")
            return {
                "running": self.running,
                "label": self.label,
                "log": self.log,
                "lastError": self.last_error,
                "progressPct": pct,
                "progressText": ptxt,
            }


def list_songs() -> list[str]:
    SONGS_DIR.mkdir(parents=True, exist_ok=True)
    return sorted(p.name for p in SONGS_DIR.iterdir() if p.is_dir())


def step_status(slug: str) -> dict[str, bool]:
    if not slug:
        return {}
    base = SONGS_DIR / slug
    return {
        "fetch": (base / "source.wav").exists(),
        "muscriptor": (base / "muscriptor.mid").exists(),
        "analyze": (base / f"{slug}.analysis.json").exists(),
        "separate": (base / "demucs" / "htdemucs_ft" / "source" / "vocals.wav").exists(),
        "bars": (base / f"{slug}-bars.json").exists(),
        "roll": (base / f"{slug}-pianoroll.json").exists(),
    }


def make_handler(runner: JobRunner):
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
            if parsed.path == "/api/lyrics":
                qs = urllib.parse.parse_qs(parsed.query)
                slug = (qs.get("slug") or [""])[0]
                lp = SONGS_DIR / slug / "lyrics.md"
                self._json(200, {"text": lp.read_text(encoding="utf-8") if lp.exists() else ""})
                return
            if parsed.path == "/api/status":
                qs = urllib.parse.parse_qs(parsed.query)
                songs = list_songs()
                slug = (qs.get("slug") or [""])[0]
                if not slug and songs:
                    slug = songs[0]
                self._json(200, {
                    "songs": songs,
                    "slug": slug,
                    "steps": step_status(slug),
                    "job": runner.snapshot(),
                })
                return
            self.send_error(404)

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            if self.path == "/api/new":
                slug = re.sub(r"[^a-z0-9_-]+", "-", str(body.get("slug") or "").strip().lower()).strip("-")
                if not slug:
                    self._json(400, {"error": "Invalid slug"})
                    return
                (SONGS_DIR / slug).mkdir(parents=True, exist_ok=True)
                self._json(200, {"ok": True, "slug": slug})
                return
            if self.path == "/api/lyrics":
                slug = str(body.get("slug") or "").strip()
                if not slug:
                    self._json(400, {"error": "Missing slug"})
                    return
                lp = SONGS_DIR / slug / "lyrics.md"
                lp.parent.mkdir(parents=True, exist_ok=True)
                lp.write_text(str(body.get("text") or ""), encoding="utf-8")
                self._json(200, {"ok": True})
                return
            if self.path == "/api/open-folder":
                songs_dir = SONGS_DIR.resolve()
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
                    target = songs_dir
                ok, opener, folder_or_err = open_folder_in_file_manager(target)
                if not ok:
                    self._json(400, {"error": folder_or_err})
                    return
                self._json(200, {"ok": True, "opener": opener, "folder": folder_or_err})
                return
            if self.path == "/api/cancel":
                ok = runner.cancel()
                self._json(200, {"ok": ok})
                return
            if self.path == "/api/project/import-midi":
                import base64
                slug = str(body.get("slug") or "").strip()
                b64 = str(body.get("dataBase64") or "")
                if not slug or not b64:
                    self._json(400, {"error": "缺少專案名稱或 MIDI 檔案內容"})
                    return
                try:
                    songs_dir = SONGS_DIR.resolve()
                    base = (songs_dir / slug).resolve()
                    base.relative_to(songs_dir)
                    base.mkdir(parents=True, exist_ok=True)
                    (base / "muscriptor.mid").write_bytes(base64.b64decode(b64))
                    pipe = [PYTHON, str(TOOLS_DIR / "pipeline.py"), slug]
                    subprocess.run([*pipe, "--step", "analyze"], check=False, cwd=str(ROOT_DIR))
                    subprocess.run([*pipe, "--step", "game", "--no-gui"], check=False, cwd=str(ROOT_DIR))
                    self._json(200, {"ok": True, "slug": slug})
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            if self.path == "/api/run":
                slug = str(body.get("slug") or "").strip()
                step = str(body.get("step") or "").strip()
                base = SONGS_DIR / slug
                pipe = [PYTHON, str(TOOLS_DIR / "pipeline.py"), slug]
                if step == "fetch":
                    cmd = [*pipe, "--step", "fetch"]
                    if body.get("url"):
                        cmd.extend(["--url", str(body["url"])])
                    elif body.get("audio"):
                        cmd.extend(["--audio", str(body["audio"])])
                    ok, msg = runner.start_background("匯入音訊", cmd)
                    self._json(200 if ok else 409, {"ok": ok, "error": None if ok else msg})
                    return
                if step == "auto_ai":
                    ok, msg = runner.start_background("完整 AI 骨架（MuScriptor + 分析）", [*pipe, "--step", "auto"])
                    self._json(200 if ok else 409, {"ok": ok, "error": None if ok else msg})
                    return
                if step == "fast":
                    ok, msg = runner.start_background("輕量快速網格", [*pipe, "--step", "fast"])
                    self._json(200 if ok else 409, {"ok": ok, "error": None if ok else msg})
                    return
                if step == "separate":
                    ok, msg = runner.start_background("分離人聲 / 伴奏", [*pipe, "--step", "separate"])
                    self._json(200 if ok else 409, {"ok": ok, "error": None if ok else msg})
                    return
                if step == "bars":
                    if not (base / f"{slug}-bars.json").exists() and (base / f"{slug}.analysis.json").exists():
                        subprocess.run([*pipe, "--step", "bars", "--no-gui"], check=False, cwd=str(ROOT_DIR))
                    runner.launch_gui("bars", [PYTHON, str(TOOLS_DIR / "bar_sheet.py"), str(base / f"{slug}-bars.json"), "--port", "8765", "--no-browser"])
                    self._json(200, {"ok": True})
                    return
                if step == "roll":
                    # Auto-build (or refresh) pure MuScriptor Piano Roll state when MIDI is newer or roll is empty
                    roll_p = base / f"{slug}-pianoroll.json"
                    mid_p = base / "muscriptor.mid"
                    needs_build = False
                    if mid_p.exists():
                        if not roll_p.exists():
                            needs_build = True
                        elif mid_p.stat().st_mtime > roll_p.stat().st_mtime:
                            needs_build = True
                        else:
                            try:
                                if not json.loads(roll_p.read_text(encoding="utf-8")).get("notes"):
                                    needs_build = True
                            except Exception:
                                needs_build = True
                    if needs_build:
                        subprocess.run([*pipe, "--step", "game", "--no-gui"], check=False, cwd=str(ROOT_DIR))
                        if roll_p.exists():
                            # Apply automated cleanup/octave/Viterbi/repeat voting on freshly built rolls only
                            try:
                                sys.path.insert(0, str(TOOLS_DIR))
                                from piano_roll import _find_companion_bars_json, refine_pianoroll_state
                                raw_state = json.loads(roll_p.read_text(encoding="utf-8"))
                                refined, _stats = refine_pianoroll_state(
                                    raw_state,
                                    bars_json=_find_companion_bars_json(roll_p),
                                )
                                roll_p.with_suffix(".json.bak").write_bytes(roll_p.read_bytes())
                                roll_p.write_text(json.dumps(refined, ensure_ascii=False, indent=2), encoding="utf-8")
                            except Exception:
                                pass
                    # Prefer native pywebview window when running inside desktop mode
                    desktop_py = TOOLS_DIR / "desktop.py"
                    has_webview = False
                    try:
                        import webview as _wv  # noqa: F401
                        has_webview = True
                    except ImportError:
                        pass
                    if has_webview and desktop_py.exists():
                        subprocess.Popen(
                            [
                                sys.executable, str(desktop_py),
                                "--mode", "roll",
                                "--state", str(roll_p),
                                "--output", str(base / f"{slug}-FINAL.musicxml"),
                                "--port", "8767",
                            ],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
                    else:
                        runner.launch_gui("roll", [
                            PYTHON, str(TOOLS_DIR / "piano_roll.py"),
                            "--state", str(roll_p),
                            "--output", str(base / f"{slug}-FINAL.musicxml"),
                            "--port", "8767",
                            "--no-browser",
                        ])
                    self._json(200, {"ok": True})
                    return
                self._json(400, {"error": f"Unknown step: {step}"})
                return
            self.send_error(404)

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="Listening 4-Stage Studio Dashboard")
    parser.add_argument("--port", type=int, default=8760)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    runner = JobRunner()
    url = f"http://127.0.0.1:{args.port}/"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(runner))
    except OSError as exc:
        if exc.errno == 98:
            print(f"🎹 Listening 轉譜工作台已在執行中：{url}")
            if not args.no_browser:
                webbrowser.open(url)
            return 0
        raise
    print(f"🎹 Listening 轉譜工作台已啟動：{url}")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已關閉。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
