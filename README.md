# 音訊處理工具 audio_tool

> 人聲分離・背景音樂/雜音去除・去靜音・音檔合併・影片轉音檔，支援 **AMD GPU (ROCm) 加速**，附**拖放式 GUI**。

<p align="center">
  <img src="docs/screenshot.png" alt="音訊處理工具 GUI 畫面" width="640">
</p>

## 功能

- 🎤 **人聲分離** — 把人聲乾淨地抽出來，去除背景雜音與音樂（用 [Demucs](https://github.com/facebookresearch/demucs)）
- 🗣️ **分離不同說話人** — 兩人以上對話自動切成各自的音檔（用 [pyannote](https://github.com/pyannote/pyannote-audio) 語者分離）
- 🔇 **去除靜音** — 移除音檔中無聲 / 空白的片段
- 🔗 **合併輸出** — 把多個音檔合併成一個，輸出成 MP3
- 🧩 **自動組合** — 勾選多個功能，自動排好順序一次做完
- ✂️ **自選剪輯** — 在波形上拖曳選取片段，剪掉它們或只保留它們，可試聽後再輸出
- 📊 **音量標準化** — EBU R128 響度標準化（-14/-16/-23 LUFS）或峰值標準化
- 🔄 **音訊轉檔** — mp3 / wav / flac / m4a / ogg / opus 互轉
- ➗ **分割音檔** — 依每段長度或等分切成多段（同格式時無損秒切）
- 🎬 **影片轉音檔** — 從 mp4/mkv/mov… 抽出聲音
- 📁 **批次處理** — 一次處理整個資料夾
- 🖱️ **拖放 GUI** — 蘋果簡約風介面、獨立雙進度條、可中途停止；可打包成單一 exe
- 🌐 **雙語介面** — 繁體中文 / English，右上角即可切換
- ⚡ **GPU 加速** — 支援 AMD 顯卡 (ROCm 版 PyTorch)，CPU 也能跑

---

## 安裝

需要 **ffmpeg**（你電腦已有 ffmpeg 8.1.1）。依需求二選一：

### A. 一般版（CPU，最簡單）

Python 3.9+ 即可：

```powershell
py -m pip install -r requirements.txt
```

> 只想用「去靜音」和「合併」功能的話，只要裝 pydub：
> `py -m pip install pydub`

### B. AMD GPU 加速版（推薦給 RX 9070 XT）⚡

你的 **AMD Radeon RX 9070 XT (gfx1201/RDNA4)** 在 2026 年已被 AMD 官方支援，
可用 ROCm 版 PyTorch 走 GPU，人聲分離快非常多。

直接跑自動化安裝腳本（會裝 Python 3.12 + ROCm PyTorch + Demucs）：

```powershell
powershell -ExecutionPolicy Bypass -File .\setup_amd_gpu.ps1
```

**前置需求**：
- AMD「PyTorch on Windows」對應驅動（ROCm 7.2.1 需 Adrenalin **26.2.2** 以上）。
  到 <https://www.amd.com/en/support> 更新驅動。
- 安裝會用到 **Python 3.12**（ROCm 官方輪檔限定 cp312）；腳本會自動裝。

裝完用虛擬環境裡的 python 執行，並確認 GPU：

```powershell
.\.venv312\Scripts\python.exe audio_tool.py gpu
# GPU 可用 : True
#   [0] AMD Radeon RX 9070 XT
```

> 備援方案：若 ROCm 路線不順，可改用 DirectML（`pip install torch-directml`），
> 任何 DX12 顯卡都能跑，但較慢且已進入維護模式。

---

## 使用方式

### 1. 人聲分離（去背景雜音與音樂）

```powershell
py audio_tool.py vocals input.mp3 -o separated/
```

- 輸出 `separated/htdemucs/input/vocals.mp3`（乾淨人聲）
  與 `no_vocals.mp3`（伴奏 / 背景）。
- 第一次執行會自動下載模型。
- `--name` 可指定結果子資料夾的名稱（預設為輸入檔名）。
- 加 `--wav` 輸出 24-bit 無損 wav（由 Demucs 直接寫出，不經過 MP3）；`-m mdx_extra` 可換模型。
- **GPU**：預設 `-d auto` 會自動偵測；裝好 ROCm 版後可明確指定 `-d cuda` 用 AMD GPU，
  或 `-d cpu` 強制用 CPU。先用 `audio_tool.py gpu` 確認 GPU 有被抓到。

### 2. 去除無聲 / 空白片段

```powershell
py audio_tool.py trim input.wav -o clean.mp3
```

可調參數：
- `--silence-thresh -40`　靜音門檻 dBFS（越小越嚴格，雜訊多時可設 -50）
- `--min-silence-len 500`　連續靜音超過幾毫秒才移除
- `--keep-padding 100`　每段前後保留毫秒數，避免切太死

### 3. 合併多個音檔 → MP3

```powershell
py audio_tool.py merge a.mp3 b.mp3 c.wav -o final.mp3
```

- 依參數順序串接。
- `-o` 給的是資料夾時，會輸出成該資料夾裡的 `merged.mp3`。
- `--crossfade 1000` 可讓相鄰段落交叉淡入淡出 1 秒。
- `--bitrate 320k` 設定音質。

### 4. 一鍵整合（分離人聲 → 去靜音）

```powershell
py audio_tool.py pipeline input.mp3 -o vocals_clean.mp3
```

中間的人聲檔用無損 WAV 傳遞，整個流程只在最後輸出時編碼一次。

### 5. 影片轉音檔

```powershell
py audio_tool.py extract movie.mp4 -o audio.mp3
```

支援 mp4 / mkv / mov / avi / webm…，輸出 `.mp3` 或 `.wav`。

### 6. 音訊轉檔

```powershell
py audio_tool.py convert input.wav -o output.mp3
py audio_tool.py convert song.flac -o song.m4a --bitrate 256k
```

- 輸出格式由副檔名決定：mp3 / wav / flac / m4a / aac / ogg / opus。
- 輸入放影片檔也可以（等同 extract）。
- 24-bit 以上的無損來源輸出 `.wav` 時維持 24-bit。
- `.ogg` 用 VBR 編碼，`--bitrate` 會換算成相近的品質等級。

### 7. 自選剪輯（剪掉或只保留指定片段）

```powershell
# 剪掉 0:30~1:00 和 2:10~2:45.5 兩段，其餘接起來
py audio_tool.py cut input.mp3 -o cut.mp3 --remove 0:30-1:00 --remove 2:10-2:45.5

# 只保留這兩段，其餘剪掉
py audio_tool.py cut input.mp3 -o cut.mp3 --keep 0:30-1:00 --keep 2:10-2:45.5
```

- 時間可用 `秒`、`分:秒`、`時:分:秒`，重疊的片段會自動合併。
- **GUI 有波形編輯器**：選「剪輯（移除 / 只保留片段）」按「開啟剪輯器」——
  - **框選**：在波形上拖曳，上方有時間刻度，滑鼠旁會顯示所在的秒數（精確到 0.01 秒）。
  - **調整**：拖框選或清單片段的左右邊界微調，拖框選中間整段移動；也可以直接輸入時間，
    或按欄位旁的上下箭頭每次微調 0.1 秒。
  - **縮放**：滾輪以游標為中心縮放（最細到整個畫面 1 秒），Shift＋滾輪左右移動，
    「放大選取」直接放大到目前的片段。拖到波形外面時畫面會自動捲動。
  - **試聽**：從播放位置播放、只播選取，或播「剪完結果」聽接點順不順，橘線是播放位置。
    試聽和實際剪輯用同一份解碼結果，影片檔也不會有誤差。
  - **剪掉 / 只保留**：清單上方切換；保留的片段依時間順序接起來。
  - **快速鍵**：空白鍵 播放/停止、←→ 移動 1 秒、I / O 設為起點 / 終點、Enter 加入清單、
    Delete 刪除片段、Esc 取消選取、Ctrl+Z 復原。

### 8. 分割音檔

```powershell
# 每 5 分鐘切一段
py audio_tool.py split input.mp3 -o parts/ --seconds 300

# 等分成 4 段
py audio_tool.py split input.mp3 -o parts/ --parts 4

# 分割同時轉檔
py audio_tool.py split input.wav -o parts/ --seconds 60 --fmt mp3
```

- 輸出 `parts/input_000.mp3`、`input_001.mp3`…
- 輸出格式與原檔相同時走**無損串流複製**，不重新編碼、幾乎瞬間完成。

### 9. 音量標準化

```powershell
# 響度標準化到 -16 LUFS（預設；兩段式 EBU R128，精準）
py audio_tool.py normalize input.mp3 -o norm.mp3

# 上傳串流平台用 -14，廣播用 -23
py audio_tool.py normalize input.mp3 -o norm.mp3 --lufs -14

# 峰值標準化：把最大音量拉到 -1 dBFS（快速、不改變動態）
py audio_tool.py normalize input.mp3 -o norm.mp3 --mode peak
```

- LUFS 模式會先量測一次再套用（兩段式 loudnorm），輸出響度非常精準。
- 多個檔案一起標準化後音量聽感會一致，適合合併前先處理。

### 10. 分離不同說話人（語者分離）

把一段兩人（或多人）對話，切成每個說話人各自的音檔：

```powershell
py audio_tool.py speakers 訪談.mp3 -o out/
# 輸出 out/訪談_speaker1.mp3、out/訪談_speaker2.mp3
```

- `--speakers 2` 指定人數（預設 2，`0` = 自動偵測）。
- **兩人同時說話的重疊片段預設直接捨棄**（各自的輸出都乾淨）；想保留就加 `--keep-overlap`。
- 底層用 pyannote 語者分離模型，支援 GPU 加速（`-d cuda`）。

**首次使用需要免費的 Hugging Face token**：

1. 到 <https://huggingface.co> 註冊帳號
2. 到 [pyannote/speaker-diarization-community-1](https://huggingface.co/pyannote/speaker-diarization-community-1)
   模型頁面按「Agree and access repository」
3. 到 [Settings → Access Tokens](https://huggingface.co/settings/tokens) 建立 **Read** token
4. 把 token 存成專案資料夾裡的 `.hf_token` 檔（純文字一行；已被 gitignore，不會外洩）

> 適用於輪流說話的對話（訪談、podcast）。若有背景音樂，建議先跑「人聲分離」再跑這個。

### 11. 批次處理整個資料夾

```powershell
# 把資料夾內所有影片轉成 mp3
py audio_tool.py batch 影片夾 -o 輸出夾 --op extract

# 把資料夾內所有歌曲做「分離人聲+去靜音」（GPU）
py audio_tool.py batch 歌曲夾 -o 輸出夾 --op pipeline -d cuda

# 加 -r 連子資料夾一起處理
```

`--op` 可選 `extract / vocals / trim / pipeline`。單一檔失敗會跳過、不中斷整批。

### 12. 自動組合（多個功能一次做完）

```powershell
# 剪輯 + 人聲分離 + 去靜音 + 標準化；--steps 的順序不拘，會自動排好
py audio_tool.py chain input.mp3 -o out/ --steps trim,vocals,normalize,cut --cut 1:keep:0:30-5:00

# 多個檔案各自去靜音、標準化後合併，再每 10 分鐘切一段
py audio_tool.py chain a.mp3 b.mp3 -o out/ --steps merge,split,trim,normalize --seconds 600
```

- 可選步驟：`cut` `vocals` `speakers` `trim` `normalize` `merge` `split`。
- 執行順序：剪輯 → 人聲分離 → 去靜音 → 標準化 → 合併 → 分割。
  有「分離說話人」時改成 剪輯 → 人聲分離 → 合併 → 分離說話人 → 去靜音 → 標準化 → 分割
  （先合併，同一個人在各檔案裡的編號才會一致）。
- 中間檔都是無損 WAV，只在最後編碼一次。人聲分離只留人聲，不輸出伴奏。
- `--cut 第幾個檔:remove或keep:片段` 指定剪輯內容，沒指定的檔案不剪。
- **GUI**：操作選「自動組合（勾選多項）」再勾選功能，畫面會顯示實際的執行順序。
  有勾剪輯時，按開始後會逐一開啟每個檔案的剪輯視窗，全部選好才開始處理；
  某個檔案不想剪就不選片段直接按下一步。

---

## 圖形介面（拖放）🖱️

不想打指令的話，直接開 GUI：

- **雙擊** `啟動GUI.bat`，或
- 執行 `.\.venv312\Scripts\python.exe gui.py`

用法：把檔案、影片或整個資料夾**拖進視窗任何地方**（或按「加入檔案 / 加入資料夾」）→ 選操作與裝置 →
設定輸出位置 → 按「開始處理」。

- **雙進度條**：上方是目前檔案的即時進度（每種操作都有百分比），
  下方是整體進度（第幾個 / 共幾個）。
- **停止按鈕**：可隨時中斷，會連同 Demucs / ffmpeg 子程序一起結束。處理中直接關視窗也會先詢問，
  確認後一併結束，不會留在背景繼續跑。
- **失敗提示**：有檔案失敗時會跳警告、列出失敗的檔名，並自動展開詳細日誌。
- **調整順序**：清單下方的 ↑ / ↓ 可移動選取的檔案（合併時就是照清單順序接）。
- **合併**：輸出位置是資料夾時，結果存成該資料夾裡的 `merged.mp3`（已存在就改用 `merged_2.mp3`…）。
- **不覆蓋舊檔**：輸出檔名已存在、或同一批有同名檔案時，自動加 `_2`、`_3`…
- 選了操作之後會出現對應的選項：輸出格式、位元率、靜音門檻、最短靜音、每段長度、標準、說話人數。
- **記住設定**：上次用的操作、選項與輸出位置會保留到下次開啟。
- 完成後按「開啟輸出資料夾」直接看結果；視窗不在前景時工作列圖示會閃爍提醒。
- 詳細日誌預設收合，需要時按「顯示詳細日誌」展開。
- **介面語言**：右上角下拉選單可切換 繁體中文 / English，選擇會記住（存在 `gui_settings.json`）。

> GUI 拖放需要 `tkinterdnd2`（已隨 setup 裝好）；即使沒有，也能用按鈕加入檔案。

### 打包好的 exe（最方便）

直接**雙擊 `音訊處理工具.exe`** 即可開啟 GUI，不必碰命令列。

- 這是輕量啟動器（約 7MB），會自動叫用 `.venv312` 環境，**GPU 加速正常**。
- ⚠ exe 必須留在專案資料夾裡（要和 `.venv312`、`gui.py` 同一層），不能單獨搬到別台電腦。
- 可對著它「建立捷徑」放到桌面 / 釘到工作列。
- 想重新打包：`.venv312\Scripts\python.exe -m PyInstaller --onefile --windowed --name 音訊處理工具 launcher.py`

---

## 常見組合範例

把一首歌抽出乾淨人聲、去掉空白，再和另一段旁白合併：

```powershell
py audio_tool.py vocals song.mp3 -o out/
py audio_tool.py trim out/htdemucs/song/vocals.mp3 -o vocal_clean.mp3
py audio_tool.py merge intro.mp3 vocal_clean.mp3 -o final.mp3
```

## 已驗證
- `trim` 與 `merge` 已用實際音檔測試通過。
- `vocals` 使用 Demucs 官方標準呼叫方式（需先安裝 torch）。
- 自動測試（不需 GPU、不開視窗）：`.venv312\Scripts\python.exe -m unittest discover tests`
