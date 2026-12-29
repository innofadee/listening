#!/usr/bin/env python3
"""
Localhost GUI wrapper for `tools/finalize_score.py`:
- Edit score title, final key signature (with optional semitone transpose)
- Choose included bar range (start/end) and Volta repeat / 1st & 2nd ending bars
- One-click export to MusicXML 4.0 + MuseScore PDF, and Open in MuseScore
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from tools.finalize_score import restore_punctuation_on_notes, write_polyphonic_musicxml  # noqa: E402

HTML_PAGE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Listening Finalize 匯出設定工具</title>
  <style>
    :root {
      --bg: #0f1219;
      --card: #171b26;
      --card-2: #1f2535;
      --border: rgba(255,255,255,0.12);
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
      padding: 24px 16px 48px;
    }
    .wrap { max-width: 780px; margin: 0 auto; }
    h1 { margin: 0 0 6px; font-size: 1.35rem; }
    .sub { color: var(--muted); font-size: 0.86rem; margin-bottom: 18px; }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 16px 18px;
      margin-bottom: 14px;
    }
    .card h2 {
      margin: 0 0 12px;
      font-size: 0.98rem;
      color: #bfdbfe;
    }
    .grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
      gap: 12px;
    }
    label {
      display: flex;
      flex-direction: column;
      gap: 5px;
      font-size: 0.82rem;
      color: var(--muted);
    }
    label.inline {
      flex-direction: row;
      align-items: center;
      gap: 8px;
      color: var(--text);
      font-size: 0.9rem;
      margin-bottom: 10px;
    }
    input, select {
      background: var(--card-2);
      border: 1px solid var(--border);
      color: var(--text);
      border-radius: 8px;
      padding: 7px 10px;
      font-size: 0.92rem;
      font-family: inherit;
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      margin-top: 8px;
    }
    button {
      border: 1px solid var(--border);
      background: var(--card-2);
      color: var(--text);
      border-radius: 10px;
      padding: 9px 16px;
      font-size: 0.92rem;
      font-weight: 700;
      cursor: pointer;
    }
    button:hover { border-color: var(--accent); }
    button.primary { background: var(--green); border-color: var(--green); color: #052016; }
    button.accent { background: var(--accent); border-color: var(--accent); color: #081221; }
    #status {
      margin-top: 14px;
      padding: 10px 14px;
      border-radius: 10px;
      background: #131a27;
      border: 1px solid var(--border);
      font-size: 0.86rem;
      white-space: pre-wrap;
      min-height: 44px;
    }
    #status.ok { border-color: rgba(52,211,153,0.45); color: #bbf7d0; }
    #status.err { border-color: rgba(248,113,113,0.5); color: #fecaca; }
    .meta {
      font-size: 0.78rem;
      color: var(--muted);
      margin-top: 6px;
    }
  </style>
</head>
<body>
  <div class="wrap">
    <h1>🎼 Finalize 匯出設定工具</h1>
    <div class="sub">確認最終調號、要匯出的小節範圍與反覆記號（Volta 1／2 房），一鍵匯出 MusicXML + MuseScore PDF。</div>

    <div class="card">
      <h2>1. 基本資訊與最終調號</h2>
      <div class="grid">
        <label style="grid-column: span 2;">樂譜標題
          <input id="titleIn" type="text" value="On The Frontline" />
        </label>
        <label>最終調號（Key Signature）
          <select id="keyFifthsIn">
            <option value="-5">Db 大調 (-5)</option>
            <option value="-4">Ab 大調 (-4)</option>
            <option value="-3">Eb 大調 (-3)</option>
            <option value="-2">Bb 大調 (-2)</option>
            <option value="-1" selected>F 大調 (-1)</option>
            <option value="0">C 大調 (0)</option>
            <option value="1">G 大調 (+1)</option>
            <option value="2">D 大調 (+2)</option>
            <option value="3">A 大調 (+3)</option>
            <option value="4">E 大調 (+4)</option>
            <option value="5">B 大調 (+5)</option>
          </select>
        </label>
        <label>整體移調（半音，0＝不移）
          <input id="transposeIn" type="number" step="1" min="-12" max="12" value="0" />
        </label>
      </div>
      <div class="meta" id="sourceMeta">讀取中...</div>
    </div>

    <div class="card">
      <h2>2. 匯出小節範圍</h2>
      <div class="grid">
        <label>起始小節（Start Bar）
          <input id="startBarIn" type="number" min="1" value="1" />
        </label>
        <label>結束小節（End Bar）
          <input id="endBarIn" type="number" min="1" value="109" />
        </label>
      </div>
    </div>

    <div class="card">
      <h2>3. 反覆記號（Volta 1／2 房）</h2>
      <label class="inline">
        <input id="useVoltaIn" type="checkbox" checked />
        套用反覆記號並略過中間重複段落
      </label>
      <div class="grid" id="voltaGrid">
        <label>前反覆起點（||:）
          <input id="repStartIn" type="number" min="1" value="22" />
        </label>
        <label>1 房起（1.）
          <input id="end1StartIn" type="number" min="1" value="52" />
        </label>
        <label>1 房止（:||）
          <input id="end1EndIn" type="number" min="1" value="56" />
        </label>
        <label>略過重複段起
          <input id="skipStartIn" type="number" min="1" value="57" />
        </label>
        <label>略過重複段止
          <input id="skipEndIn" type="number" min="1" value="86" />
        </label>
        <label>2 房起（2.）
          <input id="end2StartIn" type="number" min="1" value="87" />
        </label>
      </div>
    </div>

    <div class="actions">
      <button class="primary" id="exportBtn">🎼 匯出 MusicXML + PDF</button>
      <button class="accent" id="openBtn">📂 用 MuseScore 開啟</button>
    </div>

    <div id="status">準備就緒。</div>
  </div>

  <script>
    const statusEl = document.getElementById('status');
    const useVoltaIn = document.getElementById('useVoltaIn');
    const voltaGrid = document.getElementById('voltaGrid');

    function setStatus(msg, cls = '') {
      statusEl.textContent = msg;
      statusEl.className = cls;
    }

    function toggleVoltaUI() {
      voltaGrid.style.opacity = useVoltaIn.checked ? '1' : '0.45';
      voltaGrid.querySelectorAll('input').forEach(el => { el.disabled = !useVoltaIn.checked; });
    }
    useVoltaIn.addEventListener('change', toggleVoltaUI);

    function collectPayload() {
      return {
        title: document.getElementById('titleIn').value.trim() || 'Untitled',
        keyFifths: parseInt(document.getElementById('keyFifthsIn').value, 10) || 0,
        transpose: parseInt(document.getElementById('transposeIn').value, 10) || 0,
        startBar: parseInt(document.getElementById('startBarIn').value, 10) || 1,
        endBar: parseInt(document.getElementById('endBarIn').value, 10) || 109,
        useVolta: useVoltaIn.checked,
        repeatStart: parseInt(document.getElementById('repStartIn').value, 10) || 22,
        end1Start: parseInt(document.getElementById('end1StartIn').value, 10) || 52,
        end1End: parseInt(document.getElementById('end1EndIn').value, 10) || 56,
        skipStart: parseInt(document.getElementById('skipStartIn').value, 10) || 57,
        skipEnd: parseInt(document.getElementById('skipEndIn').value, 10) || 86,
        end2Start: parseInt(document.getElementById('end2StartIn').value, 10) || 87,
      };
    }

    document.getElementById('exportBtn').addEventListener('click', async () => {
      setStatus('正在匯出 MusicXML + PDF...');
      try {
        const resp = await fetch('/api/export', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(collectPayload()),
        });
        const res = await resp.json();
        if (resp.ok) {
          setStatus(
            `✓ 匯出成功！\\n小節：${res.bars}｜音符：${res.notes}｜歌詞：${res.lyrics}｜標點：${res.punctRestored}｜段落標記：${res.sectionMarks}｜反覆記號：${res.repeatMarkers}\\nMusicXML：${res.xmlPath}\\nPDF：${res.pdfPath || '（未找到 MuseScore）'}`,
            'ok'
          );
        } else {
          setStatus(res.error || '匯出失敗', 'err');
        }
      } catch (err) {
        setStatus(String(err), 'err');
      }
    });

    document.getElementById('openBtn').addEventListener('click', async () => {
      const resp = await fetch('/api/open-musescore', { method: 'POST' });
      const res = await resp.json();
      if (resp.ok) setStatus('已交給 MuseScore 開啟：' + res.xmlPath, 'ok');
      else setStatus(res.error || '無法開啟 MuseScore', 'err');
    });

    (async () => {
      const resp = await fetch('/api/info');
      const info = await resp.json();
      document.getElementById('titleIn').value = info.title || 'On The Frontline';
      document.getElementById('keyFifthsIn').value = String(info.keyFifths ?? -1);
      document.getElementById('endBarIn').value = String(info.totalBars || 109);
      document.getElementById('sourceMeta').textContent =
        `來源：${info.stateName} · 歌詞標點：${info.lyricsName} · BPM ${info.bpm} · 共 ${info.totalBars} 小節`;
      toggleVoltaUI();
    })();
  </script>
</body>
</html>
"""


def _transpose_pc(pc: int, semitones: int) -> int:
    return (pc + semitones) % 12


def run_export(
    state_json: Path,
    lyrics_md: Path,
    out_xml: Path,
    cfg: dict,
) -> dict:
    data = json.loads(state_json.read_text(encoding="utf-8"))
    bpm = float(data.get("bpm") or 124.0)
    key_fifths = int(cfg.get("keyFifths", data.get("keyFifths", -1)))
    transpose = int(cfg.get("transpose", 0))
    title = str(cfg.get("title") or out_xml.stem)

    raw_notes = [
        dict(n)
        for n in data.get("notes", [])
        if n.get("isLead") or (n.get("lyric") or "").strip()
    ]
    raw_notes.sort(key=lambda x: (float(x["startBeat"]), -int(x["midi"])))
    if transpose != 0:
        for n in raw_notes:
            n["midi"] = max(24, min(108, int(n["midi"]) + transpose))

    chords = [dict(c) for c in data.get("chords", [])]
    if transpose != 0:
        for c in chords:
            c["rootPc"] = _transpose_pc(int(c["rootPc"]), transpose)

    punct_added = restore_punctuation_on_notes(raw_notes, lyrics_md)
    detected_total = max(
        int(math.ceil(max((float(n["endBeat"]) for n in raw_notes), default=4.0) / 4.0)),
        109,
    )
    s_bar = max(1, int(cfg.get("startBar", 1)))
    e_bar = max(s_bar, min(detected_total, int(cfg.get("endBar", detected_total))))

    use_volta = bool(cfg.get("useVolta", True))
    if use_volta:
        skip_s = int(cfg.get("skipStart", 57))
        skip_e = int(cfg.get("skipEnd", 86))
        kept_bars = [b for b in range(s_bar, e_bar + 1) if not (skip_s <= b <= skip_e)]
        repeat_start = int(cfg.get("repeatStart", 22))
        ending1_range = (int(cfg.get("end1Start", 52)), int(cfg.get("end1End", 56)))
        ending2_start = int(cfg.get("end2Start", 87))
        section_labels = {
            6: "前奏",
            14: "正歌 1",
            repeat_start: "正歌 2",
            37: "副歌 1",
            53: "間奏",
            ending2_start + 1: "副歌 2",
        }
    else:
        kept_bars = list(range(s_bar, e_bar + 1))
        repeat_start = None
        ending1_range = None
        ending2_start = None
        section_labels = {
            6: "前奏",
            14: "正歌 1",
            22: "正歌 2",
            37: "副歌 1",
            53: "間奏",
            57: "正歌 3",
            72: "副歌 2",
        }

    lbl_cnt, rep_cnt = write_polyphonic_musicxml(
        out_xml=out_xml,
        title=title,
        bpm=bpm,
        key_fifths=key_fifths,
        notes=raw_notes,
        chords=chords,
        kept_song_bars=kept_bars,
        section_labels=section_labels,
        repeat_start=repeat_start,
        ending1_range=ending1_range,
        ending2_start=ending2_start,
        divisions=4,
    )

    pdf_path = ""
    mscore = shutil.which("mscore") or shutil.which("musescore")
    if mscore:
        pdf_cand = out_xml.with_suffix(".pdf")
        subprocess.run([mscore, "-o", str(pdf_cand), str(out_xml)], check=True)
        pdf_path = str(pdf_cand)

    kept_set = set(kept_bars)
    exported_notes = [n for n in raw_notes if (int(round(float(n["startBeat"]) * 4)) // 16 + 1) in kept_set]
    return {
        "ok": True,
        "bars": len(kept_bars),
        "notes": len(exported_notes),
        "lyrics": sum(1 for n in exported_notes if (n.get("lyric") or "").strip()),
        "punctRestored": punct_added,
        "sectionMarks": lbl_cnt,
        "repeatMarkers": rep_cnt,
        "xmlPath": str(out_xml),
        "pdfPath": pdf_path,
    }


def make_handler(state_json: Path, lyrics_md: Path, out_xml: Path):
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
            if parsed.path == "/api/info":
                d = json.loads(state_json.read_text(encoding="utf-8"))
                notes = [n for n in d.get("notes", []) if n.get("isLead") or (n.get("lyric") or "").strip()]
                total_bars = max(
                    int(math.ceil(max((float(n["endBeat"]) for n in notes), default=4.0) / 4.0)),
                    109,
                )
                self._json(200, {
                    "title": "On The Frontline",
                    "keyFifths": int(d.get("keyFifths", -1)),
                    "bpm": float(d.get("bpm", 124.0)),
                    "totalBars": total_bars,
                    "stateName": state_json.name,
                    "lyricsName": lyrics_md.name,
                })
                return
            self.send_error(404)

        def do_POST(self):
            if self.path == "/api/export":
                length = int(self.headers.get("Content-Length") or "0")
                cfg = json.loads(self.rfile.read(length).decode("utf-8"))
                try:
                    res = run_export(state_json, lyrics_md, out_xml, cfg)
                    self._json(200, res)
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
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
                self._json(200, {"ok": True, "xmlPath": str(out_xml)})
                return
            self.send_error(404)

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="GUI wrapper for finalize_score.py")
    parser.add_argument("--state", type=Path, default=ROOT_DIR / "output" / "On-The-Frontline-M13-M108-pianoroll.json")
    parser.add_argument("--lyrics-md", type=Path, default=ROOT_DIR / "lyrics" / "OnTheFrontline.md")
    parser.add_argument("--output", type=Path, default=ROOT_DIR / "output" / "On-The-Frontline-FINAL.musicxml")
    parser.add_argument("--port", type=int, default=8768)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    url = f"http://127.0.0.1:{args.port}/"
    try:
        server = ThreadingHTTPServer(
            ("127.0.0.1", args.port),
            make_handler(args.state.resolve(), args.lyrics_md.resolve(), args.output.resolve()),
        )
    except OSError as exc:
        if exc.errno == 98:
            print(f"🎼 Finalize 匯出工具已在執行中：{url}")
            if not args.no_browser:
                webbrowser.open(url)
            return 0
        raise
    print(f"🎼 Finalize 匯出工具已啟動：{url}")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已關閉。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
