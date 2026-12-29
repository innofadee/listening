# Listening

將本機音檔或 YouTube MV（特別適合**粵語／混合流行曲**）轉成可編輯的 **MusicXML (`.musicxml`)** 與 **PDF** 樂譜，並專為「音訊 → 樂譜」的大幅編修流程設計。

## 實測最佳流程

1. **下載與分離音軌（AMD ROCm GPU）**
   ```fish
   cd /home/fung/projects/innofadee/listening
   nix develop path:.
   # 用 yt-dlp + ffmpeg 下載，再跑 htdemucs_ft（4 模型高精度分離）
   .venv/bin/python -m demucs --two-stems=vocals -n htdemucs_ft -d cuda -o _work/demucs _work/source.wav
   ```

2. **輕量人工定錨小節、和弦與歌詞（`tools/bar_sheet.py`）**
   ```fish
   python3 tools/bar_sheet.py lyrics/OnTheFrontline-bars.json
   ```
   - 視覺化波形＋小節線、`🔔 拍子機`、`◀ −1拍 / +1拍 ▶`、`4/4 ↔ 2/4` 切換、連鎖上下移（`Alt+↑/↓`）
   - 儲存同時產出 `*-bars.json`（含時間碼）與 `*-bars.md`（可讀表格）

3. **用 `GAME v1.0.3 (yue)` 產生高品質 MusicXML（`tools/game_bars.py`）**
   ```fish
   nix develop path:. --command .venv/bin/python tools/game_bars.py lyrics/OnTheFrontline-bars.json --start-bar 13 --end-bar 51 --lang yue -o output/On-The-Frontline-M13-M51-GAME.musicxml --pdf
   ```
   - `--pdf` 會直接呼叫 MuseScore（`mscore`）轉出 PDF

4. **用專用音訊轉譜編輯器編修與匯出（`tools/score_editor.py`）**
   ```fish
   python3 tools/score_editor.py output/On-The-Frontline-M13-M51-GAME.musicxml --bars-json lyrics/OnTheFrontline-bars.json --start-bar 13
   ```
   - 可**同步播原曲／人聲／伴奏＋合成譜面**（`▶ 音訊` / `♪ 譜面` / `▶+♪ 同播`）
   - 完整音符編修：`▲/▼` 升降半音、`−時/+時`、`切`（對半切開）、`併`（合併）、`+音 / 刪`、`⇤/⇥` 推拉歌詞
   - 一鍵：**儲存 `.musicxml`** · **匯出 `.pdf`** · **在 MuseScore 開啟**（供協作排版）

## 環境與測試

```fish
# 單元測試（純 Python 標準庫）
python3 -m unittest discover -s tests -v
```
