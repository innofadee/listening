# Listening

將本機音檔或 YouTube MV（特別適合**粵語／混合流行曲**）轉成可編輯的 **MusicXML (`.musicxml`)** 與 **PDF** 樂譜。

## 目前推薦流程（以原生桌面 Piano Roll 為核心）

1. **啟動原生桌面視窗（`pywebview` / WebKitGTK，Catppuccin Mocha 配色）**
   ```fish
   listening
   # 或手動啟動：
   nix develop path:. -c .venv/bin/python tools/desktop.py
   ```

2. **在 Piano Roll 右上角點「📁 專案」**
   - 貼上 YouTube 連結或本地音檔路徑 → 彈窗命名並匯入 `source.wav`
   - 點 **「⚡ 一鍵補齊」** 自動執行：
     - **`MuScriptor (large / bfloat16)`**：直接吃完整原曲 `source.wav`，抓齊節拍、調性、和弦、多軌樂器與主唱 `voice`
     - **分析（`analyze_skeleton.py`）**：建立結構段落與重複段映射
     - **（選用）`htdemucs_ft` 分離人聲／伴奏**：讓波形與試聽更清晰
     - **純音訊起音自動對齊（`estimate_audio_beat_shift`）**：自動把 `muscriptor.mid` 與和弦對齊 `source.wav` 時間軸
   - 內建進度條、即時 **AMD GPU 使用率** 與 **「✕ 取消執行」** 按鈕

3. **在 Piano Roll 編修與自動校正**
   - **`✨ 自動校正`**：一鍵執行鬼音過濾、顫音碎片吸收、P18–P82 音域八度修正、調性／和弦 Viterbi 平滑、重複段多數決投票與音訊起音自動對齊（支援 `Ctrl+Z` 復原）
   - **`Space`**：播放／暫停；**`M◀−¼ / M+¼▶`**：`±0.25` 拍微調所有 MuScriptor 軌道與和弦
   - 初始原曲音訊音量預設 **`12%`**，可在「🎛 混音」調整
   - **「🎼 匯出 PDF」**：一鍵輸出 MusicXML 4.0 與 PDF（透過 MuseScore）

## 常用 CLI 工具

```fish
# 對既有草稿免人工清洗與重複段投票
python3 tools/fuse_scores.py songs/eternity/muscriptor.musicxml --bars-json songs/eternity/eternity-bars.json -o /tmp/fused.musicxml

# 量化評估準確率（與人工定稿比較）
python3 tools/eval_score.py output/On-The-Frontline-FINAL.musicxml /tmp/fused.musicxml --ref-start-bar 13 --pred-start-bar 13

# 單元測試（純 Python 標準庫）
python3 -m unittest discover -s tests -v
```
