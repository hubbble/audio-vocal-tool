#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
音訊處理工具 — 拖放式圖形介面 (GUI)

功能：
  - 把檔案 / 影片直接拖進視窗（或用「加入檔案」按鈕）
  - 操作：影片轉音檔 / 轉檔 / 分割 / 剪輯 / 標準化 / 人聲分離 / 去靜音 / 合併
  - 獨立的進度區：目前檔案進度條 + 整體進度條
  - 可隨時停止處理；介面語言可切換（繁體中文 / English）

執行（用 venv 裡的 python，才有 torch / demucs）：
  .venv312\Scripts\python.exe gui.py

底層是呼叫 audio_tool.py，因此所有功能與 CLI 一致。
"""

import array
import glob
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import audio_tool

# 拖放支援（沒裝也能用按鈕加入檔案）
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    _DND = True
except ImportError:
    _DND = False

HERE = Path(__file__).resolve().parent
AUDIO_TOOL = HERE / "audio_tool.py"
CONFIG_FILE = HERE / "gui_settings.json"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

# ---------------------------------------------------------------- 風格定義
BG      = "#F5F5F7"   # 視窗背景（Apple 淺灰）
CARD    = "#FFFFFF"   # 卡片
BORDER  = "#E5E5EA"   # 卡片邊框
TEXT    = "#1D1D1F"   # 主文字
SUBTEXT = "#86868B"   # 次要文字
ACCENT  = "#0071E3"   # 蘋果藍
ACCENT_HOVER = "#147CE5"
TROUGH  = "#E9E9EB"   # 進度條底色
DANGER  = "#FF3B30"

FONT      = ("Segoe UI", 10)
FONT_SM   = ("Segoe UI", 9)
FONT_BOLD = ("Segoe UI Semibold", 10)
FONT_TITLE = ("Segoe UI Semibold", 16)
FONT_MONO = ("Consolas", 9)

# ---------------------------------------------------------------- 多國語言
LANG_NAMES = {"zh": "繁體中文", "en": "English"}

I18N = {
    "zh": {
        "app_title": "音訊處理工具",
        "input_files": "輸入檔案",
        "drop_hint": "把檔案或資料夾拖進視窗任何地方",
        "no_dnd_hint": "未安裝 tkinterdnd2，請用按鈕加入",
        "add_files": "＋ 加入檔案",
        "add_folder": "＋ 加入資料夾",
        "remove_selected": "移除選取",
        "clear": "清空",
        "n_files": "{} 個檔案",
        "settings": "設定",
        "operation": "操作",
        "device": "裝置",
        "out_format": "輸出格式",
        "bitrate": "位元率",
        "seg_len": "每段長度（分鐘）",
        "norm_std": "標準",
        "st_cut": "剪輯",
        "st_vocals": "人聲分離",
        "st_speakers": "分離說話人",
        "st_trim": "去靜音",
        "st_normalize": "標準化",
        "st_merge": "合併",
        "st_split": "分割",
        "chain_order": "執行順序：{}",
        "chain_none": "請勾選要做的功能，順序會自動排好",
        "msg_no_steps_t": "沒有勾選功能",
        "msg_no_steps": "請至少勾選一項要做的功能。",
        "chain_cutting": "請在剪輯視窗選好片段（第 {}/{} 個檔案），全部選完就會開始處理",
        "chain_cancelled": "已取消，沒有開始處理",
        "thresh": "靜音門檻 dBFS",
        "min_sil": "最短靜音（毫秒）",
        "open_out": "開啟輸出資料夾",
        "start_cut": "開啟剪輯器",
        "skipped": "資料夾裡沒有可處理的音訊 / 影片檔",
        "elapsed": "{}，耗時 {}",
        "msg_bad_trim": "靜音門檻與最短靜音請輸入數字（門檻是負數，例如 -40）。",
        "out_location": "輸出位置",
        "choose": "選擇…",
        "progress_title": "處理進度",
        "not_started": "尚未開始",
        "overall": "整體進度",
        "ready": "就緒",
        "start": "開始處理",
        "stop": "停止",
        "show_log": "顯示詳細日誌 ▾",
        "hide_log": "隱藏詳細日誌 ▴",
        "done_all": "全部完成",
        "done_partial": "完成，但有 {} 項失敗",
        "done_failed": "全部失敗",
        "done_stopped": "已停止",
        "msg_failed_t": "有項目失敗",
        "msg_failed": "成功 {}/{} 項。\n\n失敗的項目：\n{}\n\n原因請看下方的詳細日誌。",
        "msg_quit_t": "仍在處理中",
        "msg_quit": "目前還有工作在執行，要停止並關閉嗎？",
        "status_processing": "處理中…",
        "status_stopping": "正在停止…",
        "status_stopped": "已停止（完成 {}/{} 項）",
        "status_done": "完成：成功 {}/{} 項",
        "cut_one_at_a_time": "剪輯一次一個檔案，已開啟:{}（想剪別的檔請先在清單中點選）",
        "log_start": "\n===== 開始:{}（{} 項）=====\n",
        "log_fail": "[失敗] 回傳碼 {}\n",
        "log_err": "[錯誤] {}\n",
        "msg_no_files_t": "沒有檔案",
        "msg_no_files": "請先加入要處理的檔案。",
        "msg_busy_t": "處理中",
        "msg_busy": "目前已有工作在執行。",
        "msg_no_out_t": "缺少輸出",
        "msg_no_out": "請設定輸出位置。",
        "msg_bad_seg_t": "參數錯誤",
        "msg_bad_seg": "每段長度請輸入數字（分鐘）。",
        "spk_count": "說話人數（0=自動）",
        "msg_no_token_t": "需要 Hugging Face token",
        "msg_no_token": "分離說話人需要免費的 Hugging Face token：\n\n"
                        "1. 到 huggingface.co 註冊帳號\n"
                        "2. 到 pyannote/speaker-diarization-community-1\n"
                        "    模型頁面接受條款\n"
                        "3. 到 Settings → Access Tokens 建立 Read token\n"
                        "4. 把 token 存成本資料夾裡的 .hf_token 檔\n"
                        "    （純文字、一行），再重新執行即可。",
        "dlg_media": "媒體檔",
        "dlg_all": "所有檔案",
        "dlg_pick_files": "選擇音訊 / 影片檔",
        "dlg_pick_folder": "選擇資料夾",
        "dlg_out_mp3": "輸出 MP3",
        "dlg_pick_outdir": "選擇輸出資料夾",
        "op_chain": "自動組合（勾選多項）",
        "op_pipeline": "人聲分離 ＋ 去靜音",
        "op_vocals": "人聲分離",
        "op_speakers": "分離不同說話人",
        "op_trim": "去除靜音",
        "op_cut": "剪輯（移除 / 只保留片段）",
        "op_normalize": "音量標準化",
        "op_convert": "音訊轉檔",
        "op_split": "分割音檔",
        "op_extract": "影片轉音檔",
        "op_merge": "合併成一個 MP3",
        "norm_s14": "-14 LUFS（串流平台）",
        "norm_g16": "-16 LUFS（通用）",
        "norm_b23": "-23 LUFS（廣播）",
        "norm_peak": "峰值 -1 dBFS（快速）",
        "ed_title": "剪輯 — {}",
        "ed_loading": "載入中…",
        "ed_hint": "拖曳選取片段 → 試聽 → 加入清單。滾輪縮放，Shift＋滾輪左右移動；也可直接輸入時間。",
        "ed_zoom_all": "顯示全部",
        "ed_select": "選取",
        "ed_apply": "套用",
        "ed_play": "▶ 試聽選取",
        "ed_stop": "■ 停止",
        "ed_add": "＋ 加入清單",
        "ed_list": "清單裡的片段：",
        "ed_mode_remove": "剪掉",
        "ed_mode_keep": "只保留這些",
        "ed_next": "下一個檔案",
        "ed_start": "確定並開始",
        "ed_del_item": "刪除選取項目",
        "ed_clear": "清空",
        "ed_total": "總長 {}",
        "ed_result": "剪完剩 {}（原長 {}）",
        "ed_export": "輸出剪輯結果",
        "ed_cancel": "取消",
        "ed_wave_loading": "波形載入中…",
        "ed_item": "{}.  {} — {}   （{:.1f} 秒）",
        "ed_load_fail_t": "讀取失敗",
        "ed_load_fail": "無法讀取音檔:\n{}",
        "ed_no_sel_t": "沒有選取",
        "ed_no_sel": "請先在波形上拖曳選取片段。",
        "ed_no_ffplay_t": "無法試聽",
        "ed_no_ffplay": "找不到 ffplay（隨 ffmpeg 安裝）。",
        "ed_bad_time_t": "時間格式錯誤",
        "ed_bad_time": "請用 秒 或 分:秒，例如 90 或 1:30.5",
        "ed_bad_range_t": "範圍錯誤",
        "ed_bad_range": "結束時間必須大於開始時間。",
        "ed_no_seg_t": "沒有片段",
        "ed_no_seg": "請先加入至少一個片段。",
        "ed_empty_t": "沒有東西可輸出",
        "ed_empty": "整個檔案都會被剪掉，請刪掉一些片段或改用「只保留這些」。",
        "ed_export_title": "剪輯",
    },
    "en": {
        "app_title": "Audio Toolbox",
        "input_files": "Input Files",
        "drop_hint": "Drop files or folders anywhere in the window",
        "no_dnd_hint": "tkinterdnd2 not installed — use the buttons",
        "add_files": "＋ Add Files",
        "add_folder": "＋ Add Folder",
        "remove_selected": "Remove Selected",
        "clear": "Clear",
        "n_files": "{} file(s)",
        "settings": "Settings",
        "operation": "Operation",
        "device": "Device",
        "out_format": "Format",
        "bitrate": "Bitrate",
        "seg_len": "Segment length (min)",
        "norm_std": "Standard",
        "st_cut": "Cut",
        "st_vocals": "Vocals",
        "st_speakers": "Speakers",
        "st_trim": "Trim silence",
        "st_normalize": "Normalize",
        "st_merge": "Merge",
        "st_split": "Split",
        "chain_order": "Order: {}",
        "chain_none": "Tick what to do — the order is worked out for you",
        "msg_no_steps_t": "Nothing Ticked",
        "msg_no_steps": "Please tick at least one thing to do.",
        "chain_cutting": "Pick the parts in the editor (file {} of {}); "
                         "processing starts after the last one",
        "chain_cancelled": "Cancelled — nothing was processed",
        "thresh": "Threshold (dBFS)",
        "min_sil": "Min. silence (ms)",
        "open_out": "Open Output Folder",
        "start_cut": "Open Editor",
        "skipped": "No audio / video files in that folder",
        "elapsed": "{} in {}",
        "msg_bad_trim": "Threshold and minimum silence must be numbers "
                        "(threshold is negative, e.g. -40).",
        "out_location": "Output Location",
        "choose": "Browse…",
        "progress_title": "Progress",
        "not_started": "Not started",
        "overall": "Overall",
        "ready": "Ready",
        "start": "Start",
        "stop": "Stop",
        "show_log": "Show log ▾",
        "hide_log": "Hide log ▴",
        "done_all": "All done",
        "done_partial": "Done, but {} failed",
        "done_failed": "All failed",
        "done_stopped": "Stopped",
        "msg_failed_t": "Some Items Failed",
        "msg_failed": "{}/{} succeeded.\n\nFailed:\n{}\n\nSee the log below for the reason.",
        "msg_quit_t": "Still Processing",
        "msg_quit": "A job is still running. Stop it and close?",
        "status_processing": "Processing…",
        "status_stopping": "Stopping…",
        "status_stopped": "Stopped ({}/{} done)",
        "status_done": "Done: {}/{} succeeded",
        "cut_one_at_a_time": "Cut works one file at a time — opened: {} "
                             "(select another file in the list to cut it)",
        "log_start": "\n===== Start: {} ({} task(s)) =====\n",
        "log_fail": "[Failed] exit code {}\n",
        "log_err": "[Error] {}\n",
        "msg_no_files_t": "No Files",
        "msg_no_files": "Please add files to process first.",
        "msg_busy_t": "Busy",
        "msg_busy": "A job is already running.",
        "msg_no_out_t": "No Output",
        "msg_no_out": "Please set the output location.",
        "msg_bad_seg_t": "Invalid Parameter",
        "msg_bad_seg": "Segment length must be a number (minutes).",
        "spk_count": "Speakers (0=auto)",
        "msg_no_token_t": "Hugging Face Token Required",
        "msg_no_token": "Speaker separation needs a free Hugging Face token:\n\n"
                        "1. Sign up at huggingface.co\n"
                        "2. Accept the terms on the model page\n"
                        "    pyannote/speaker-diarization-community-1\n"
                        "3. Create a Read token in Settings → Access Tokens\n"
                        "4. Save it as a .hf_token file (plain text, one line)\n"
                        "    in this folder, then run again.",
        "dlg_media": "Media files",
        "dlg_all": "All files",
        "dlg_pick_files": "Select audio / video files",
        "dlg_pick_folder": "Select folder",
        "dlg_out_mp3": "Output MP3",
        "dlg_pick_outdir": "Select output folder",
        "op_chain": "Auto Combo (tick several)",
        "op_pipeline": "Isolate Vocals + Trim Silence",
        "op_vocals": "Isolate Vocals",
        "op_speakers": "Separate Speakers",
        "op_trim": "Trim Silence",
        "op_cut": "Cut (remove / keep parts)",
        "op_normalize": "Normalize Volume",
        "op_convert": "Convert Format",
        "op_split": "Split Audio",
        "op_extract": "Extract Audio from Video",
        "op_merge": "Merge into one MP3",
        "norm_s14": "-14 LUFS (streaming)",
        "norm_g16": "-16 LUFS (general)",
        "norm_b23": "-23 LUFS (broadcast)",
        "norm_peak": "Peak -1 dBFS (fast)",
        "ed_title": "Cut — {}",
        "ed_loading": "Loading…",
        "ed_hint": "Drag to select → preview → add to list. "
                   "Wheel zooms, Shift+wheel scrolls; or type times directly.",
        "ed_zoom_all": "Show All",
        "ed_select": "Selection",
        "ed_apply": "Apply",
        "ed_play": "▶ Preview",
        "ed_stop": "■ Stop",
        "ed_add": "＋ Add to List",
        "ed_list": "Parts in the list:",
        "ed_mode_remove": "Remove",
        "ed_mode_keep": "Keep only these",
        "ed_next": "Next File",
        "ed_start": "OK & Start",
        "ed_del_item": "Delete Selected",
        "ed_clear": "Clear",
        "ed_total": "Duration {}",
        "ed_result": "Result {} (was {})",
        "ed_export": "Export Result",
        "ed_cancel": "Cancel",
        "ed_wave_loading": "Loading waveform…",
        "ed_item": "{}.  {} — {}   ({:.1f} s)",
        "ed_load_fail_t": "Load Failed",
        "ed_load_fail": "Could not read the audio file:\n{}",
        "ed_no_sel_t": "No Selection",
        "ed_no_sel": "Drag on the waveform to select a part first.",
        "ed_no_ffplay_t": "Cannot Preview",
        "ed_no_ffplay": "ffplay not found (it comes with ffmpeg).",
        "ed_bad_time_t": "Invalid Time",
        "ed_bad_time": "Use seconds or min:sec, e.g. 90 or 1:30.5",
        "ed_bad_range_t": "Invalid Range",
        "ed_bad_range": "End time must be greater than start time.",
        "ed_no_seg_t": "No Parts",
        "ed_no_seg": "Add at least one part first.",
        "ed_empty_t": "Nothing Left",
        "ed_empty": "The whole file would be removed. Delete some parts or "
                    "switch to “Keep only these”.",
        "ed_export_title": "Cut",
    },
}

_lang = "zh"


def set_lang(lang: str) -> None:
    global _lang
    _lang = lang if lang in I18N else "zh"


def T(key: str, *args) -> str:
    s = I18N[_lang].get(key) or I18N["zh"].get(key, key)
    return s.format(*args) if args else s


def load_settings() -> dict:
    try:
        data = json.loads(CONFIG_FILE.read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_settings(data: dict) -> None:
    try:
        CONFIG_FILE.write_text(
            json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    except Exception:
        pass


# 操作定義：代碼順序；輸出成單一檔案的操作；用到 GPU 的操作
OP_ORDER = ["chain", "pipeline", "vocals", "speakers", "trim", "cut", "normalize",
            "convert", "split", "extract", "merge"]
OP_FILE_OUT = {"merge"}
OP_GPU = {"pipeline", "vocals", "speakers"}


# 自動組合的勾選項，畫面上由左到右就是一般的執行順序
CHAIN_UI = ["cut", "vocals", "speakers", "trim", "normalize", "merge", "split"]

# 有「輸出格式」選項的操作（人聲分離由 Demucs 直接寫檔，只有這兩種）
OP_FORMATS = {
    "chain": ["mp3", "wav", "flac", "m4a", "ogg", "opus"],
    "convert": ["mp3", "wav", "flac", "m4a", "ogg", "opus"],
    "extract": ["mp3", "wav", "flac", "m4a", "ogg", "opus"],
    "trim": ["mp3", "wav", "flac", "m4a", "ogg", "opus"],
    "pipeline": ["mp3", "wav", "flac", "m4a", "ogg", "opus"],
    "vocals": ["mp3", "wav"],
}


def has_hf_token() -> bool:
    """檢查是否已設定 Hugging Face token（speakers 功能需要）。"""
    if os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN"):
        return True
    return (HERE / ".hf_token").is_file()

# 標準化預設：代碼 -> 附加的 CLI 參數
NORM_ORDER = ["s14", "g16", "b23", "peak"]
NORM_ARGS = {
    "s14":  ["--mode", "lufs", "--lufs", "-14"],
    "g16":  ["--mode", "lufs", "--lufs", "-16"],
    "b23":  ["--mode", "lufs", "--lufs", "-23"],
    "peak": ["--mode", "peak", "--peak-dbfs", "-1"],
}

BITRATES = ["320k", "256k", "192k", "128k"]
SUPPORTED_OUT_EXTS = (".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus")
# 加入資料夾時只挑這些；直接拖進來或用對話框點選的單一檔案不受限制
MEDIA_EXTS = audio_tool.MEDIA_EXTS

# audio_tool.py 自己回報的進度列，例如 "[progress] 45 segmentation"
_PROGRESS_RE = re.compile(r"^\[progress\]\s+(\d{1,3})(?:\s+(.*))?$")
# tqdm / demucs 進度列，例如 " 95%|████▌   | 1117.35/1175.85 [00:39<00:01, 30.91seconds/s]"
# （模型下載時前面還會帶檔名，所以不限定在行首）
_TQDM_RE = re.compile(r"(\d{1,3})(?:\.\d+)?%\|")


def parse_progress(line: str):
    """
    判斷一行輸出是不是進度列。是的話回傳 (百分比, 狀態列文字)，否則回傳 None。

    子程序的輸出是用文字模式讀的，\r 會被轉成換行，所以進度列和一般訊息
    長得一樣都是「一行」，只能靠內容分辨。
    """
    line = line.strip()
    m = _PROGRESS_RE.match(line)
    if m:
        pct = min(100, int(m.group(1)))
        label = (m.group(2) or "").strip()
        return pct, f"{pct}% · {label}" if label else f"{pct}%"
    m = _TQDM_RE.search(line)
    if m:
        pct = min(100, int(m.group(1)))
        # 去掉方塊圖形，只留 "95% · 1117.4/1175.9 [00:39<00:01]"
        tail = line.rsplit("|", 1)[-1].strip()
        return pct, f"{pct}% · {tail}" if tail else f"{pct}%"
    return None


def unique_path(p: Path, taken=None) -> Path:
    """
    檔名已存在就加 _2、_3…，避免蓋掉之前的結果。

    taken 是同一批工作已經預定的路徑（還沒產生，光看磁碟不會發現撞名），
    選定的路徑會加進去。
    """
    taken = set() if taken is None else taken
    q, i = p, 2
    while q.exists() or str(q).lower() in taken:
        q = p.with_name(f"{p.stem}_{i}{p.suffix}")
        i += 1
    taken.add(str(q).lower())
    return q


def unique_prefix(out: Path, stem: str, tail: str, taken: set) -> str:
    """
    一次產生多個檔案的操作用：找一個不會撞到既有結果的檔名前綴。

    tail 是前綴後面的萬用字元，例如 "_speaker*"。
    """
    name, i = stem, 2
    while name.lower() in taken or any(out.glob(glob.escape(name) + tail)):
        name = f"{stem}_{i}"
        i += 1
    taken.add(name.lower())
    return name


def fmt_time(sec: float, digits: int = 1) -> str:
    """秒數 → '1:23.4' 或 '1:02:03.4'。"""
    # 先四捨五入再拆，否則 59.97 會變成 '0:60.0'
    m, s = divmod(round(max(0.0, sec), digits), 60)
    h, m = divmod(int(m), 60)
    s = f"{s:0{digits + 3}.{digits}f}"
    return f"{h}:{m:02d}:{s}" if h else f"{m}:{s}"


def parse_time(s: str) -> float:
    """'90' / '1:30' / '0:01:30.5' → 秒數；格式錯誤丟 ValueError。"""
    parts = [float(p) for p in s.strip().split(":")]
    if not 1 <= len(parts) <= 3:
        raise ValueError(s)
    sec = 0.0
    for p in parts:
        sec = sec * 60 + p
    return sec


class App:
    def __init__(self, root):
        self.root = root
        self.settings = load_settings()
        self.lang = self.settings.get("lang", "zh")
        if self.lang not in I18N:
            self.lang = "zh"
        set_lang(self.lang)

        root.geometry("760x720")
        root.minsize(680, 620)
        root.configure(bg=BG)

        self.files = []
        self.queue = queue.Queue()
        self.proc = None
        self.running = False
        self.stop_flag = threading.Event()
        self.started_at = 0.0
        self.last_out = None         # 最近一次輸出的資料夾
        self.cut_mode = "remove"     # 剪輯視窗上次用的模式
        self.chain_editor = None     # 自動組合正在等使用者選片段的剪輯視窗

        self._build_style()
        self._build_ui()
        self._restore_options(self.settings)
        self._on_op_change()
        if _DND:
            # 註冊在最外層視窗，拖到任何位置都收得到
            root.drop_target_register(DND_FILES)
            root.dnd_bind("<<Drop>>", self._on_drop)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(100, self._drain_queue)

    # ------------------------------------------------------------- 樣式
    def _build_style(self):
        s = ttk.Style(self.root)
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=TEXT, font=FONT,
                    borderwidth=0, focuscolor=BG)

        s.configure("Card.TFrame", background=CARD)
        s.configure("Bg.TLabel", background=BG, foreground=TEXT)
        s.configure("Title.TLabel", background=BG, foreground=TEXT,
                    font=FONT_TITLE)
        s.configure("Card.TLabel", background=CARD, foreground=TEXT)
        s.configure("CardBold.TLabel", background=CARD, foreground=TEXT,
                    font=FONT_BOLD)
        s.configure("Sub.TLabel", background=CARD, foreground=SUBTEXT,
                    font=FONT_SM)

        # 主要按鈕（蘋果藍）
        s.configure("Accent.TButton", background=ACCENT, foreground="#FFFFFF",
                    font=FONT_BOLD, borderwidth=0, padding=(18, 8))
        s.map("Accent.TButton",
              background=[("disabled", "#B8D4F0"), ("active", ACCENT_HOVER)],
              foreground=[("disabled", "#FFFFFF")])

        # 次要按鈕（白底細框）
        s.configure("Ghost.TButton", background=CARD, foreground=TEXT,
                    borderwidth=1, relief="solid", padding=(12, 5))
        s.map("Ghost.TButton",
              background=[("active", "#F0F0F2"), ("disabled", CARD)],
              foreground=[("disabled", "#C7C7CC")],
              bordercolor=[("!disabled", BORDER), ("disabled", BORDER)])

        # 停止按鈕
        s.configure("Stop.TButton", background=CARD, foreground=DANGER,
                    borderwidth=1, relief="solid", padding=(14, 8),
                    font=FONT_BOLD)
        s.map("Stop.TButton",
              background=[("active", "#FFF0EF"), ("disabled", CARD)],
              foreground=[("disabled", "#C7C7CC")],
              bordercolor=[("!disabled", BORDER), ("disabled", BORDER)])

        # 進度條
        s.configure("Accent.Horizontal.TProgressbar", troughcolor=TROUGH,
                    background=ACCENT, borderwidth=0, thickness=8,
                    bordercolor=TROUGH, lightcolor=ACCENT, darkcolor=ACCENT)

        # 捲軸：clam 預設有立體邊框，壓平成淺灰
        for orient in ("Vertical", "Horizontal"):
            s.configure(f"{orient}.TScrollbar", background="#D1D1D6",
                        troughcolor="#FAFAFC", bordercolor="#FAFAFC",
                        lightcolor="#D1D1D6", darkcolor="#D1D1D6",
                        arrowcolor=SUBTEXT, gripcount=0)
            s.map(f"{orient}.TScrollbar",
                  background=[("disabled", "#FAFAFC"), ("active", "#B8B8BE")],
                  lightcolor=[("disabled", "#FAFAFC")],
                  darkcolor=[("disabled", "#FAFAFC")])

        # 下拉選單 / 輸入框
        s.configure("TCombobox", fieldbackground=CARD, background=CARD,
                    bordercolor=BORDER, arrowcolor=SUBTEXT, padding=4)
        s.map("TCombobox", fieldbackground=[("readonly", CARD)])
        for kind in ("TCheckbutton", "TRadiobutton"):
            s.configure(kind, background=CARD, foreground=TEXT,
                        indicatorbackground=CARD, indicatorforeground="#FFFFFF",
                        upperbordercolor="#C7C7CC", lowerbordercolor="#C7C7CC",
                        indicatormargin=(0, 0, 6, 0))
            s.map(kind, background=[("active", CARD)],
                  indicatorbackground=[("selected", ACCENT)],
                  upperbordercolor=[("selected", ACCENT)],
                  lowerbordercolor=[("selected", ACCENT)])
        # clam 的勾選框勾起來是「✕」，看起來像「不要」，換成自己畫的打勾
        self._check_imgs = [self._check_image(False), self._check_image(True)]
        s.element_create("Tick.indicator", "image", self._check_imgs[0],
                         ("selected", self._check_imgs[1]))
        s.layout("TCheckbutton", [("Checkbutton.padding", {
            "sticky": "nswe", "children": [
                ("Tick.indicator", {"side": "left", "sticky": ""}),
                ("Checkbutton.label", {"side": "left", "sticky": "nswe"})]})])
        s.configure("TEntry", fieldbackground=CARD, bordercolor=BORDER,
                    padding=4)
        s.configure("TSpinbox", fieldbackground=CARD, bordercolor=BORDER,
                    arrowcolor=SUBTEXT, padding=4)

    def _check_image(self, on):
        """畫 22x16 的勾選框（右側 6px 留白），on = 藍底白勾。"""
        img = tk.PhotoImage(master=self.root, width=22, height=16)
        img.put(ACCENT if on else "#C7C7CC", to=(0, 0, 16, 16))
        if on:
            stroke = [(3, 7), (4, 8), (5, 9), (6, 10), (7, 9), (8, 8), (9, 7),
                      (10, 6), (11, 5), (12, 4)]
            for x, y in stroke:
                img.put("#FFFFFF", to=(x, y, x + 1, y + 2))
        else:
            img.put(CARD, to=(1, 1, 15, 15))
        return img

    def _card(self, parent, title=None, subtitle=None):
        """建立一張白色圓角感卡片，回傳內容 frame。"""
        outer = tk.Frame(parent, bg=CARD, highlightbackground=BORDER,
                         highlightthickness=1, bd=0)
        outer.pack(fill="x", padx=16, pady=(0, 10))
        inner = ttk.Frame(outer, style="Card.TFrame")
        inner.pack(fill="both", expand=True, padx=14, pady=10)
        if title:
            head = ttk.Frame(inner, style="Card.TFrame")
            head.pack(fill="x")
            ttk.Label(head, text=title, style="CardBold.TLabel").pack(side="left")
            if subtitle:
                ttk.Label(head, text=subtitle, style="Sub.TLabel").pack(
                    side="left", padx=(8, 0))
        return outer, inner

    # ------------------------------------------------------------- UI
    def _build_ui(self):
        self.root.title(T("app_title"))

        # --- 標題 + 語言切換 ---
        header = ttk.Frame(self.root)
        header.pack(fill="x", padx=16, pady=(14, 10))
        ttk.Label(header, text=T("app_title"), style="Title.TLabel").pack(side="left")
        self.lang_var = tk.StringVar(value=LANG_NAMES[self.lang])
        lang_menu = ttk.Combobox(header, textvariable=self.lang_var,
                                 state="readonly",
                                 values=list(LANG_NAMES.values()), width=10)
        lang_menu.pack(side="right")
        lang_menu.bind("<<ComboboxSelected>>", self._on_lang_change)

        # --- 檔案卡片 ---
        hint = T("drop_hint") if _DND else T("no_dnd_hint")
        outer, files_card = self._card(self.root, T("input_files"), hint)
        outer.pack_configure(fill="both", expand=True)
        files_card.pack_configure(fill="both", expand=True)

        body = ttk.Frame(files_card, style="Card.TFrame")
        body.pack(fill="both", expand=True, pady=(8, 0))

        self.listbox = tk.Listbox(
            body, height=6, selectmode=tk.EXTENDED, activestyle="none",
            bg="#FAFAFC", fg=TEXT, font=FONT, bd=0, highlightthickness=1,
            highlightbackground=BORDER, highlightcolor=ACCENT,
            selectbackground=ACCENT, selectforeground="#FFFFFF")
        self.listbox.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(body, command=self.listbox.yview)
        sb.pack(side="left", fill="y")
        self.listbox.config(yscrollcommand=sb.set)

        self.listbox.bind("<Delete>", lambda e: self._remove_sel())
        self.listbox.bind("<Control-a>", self._select_all)

        btns = ttk.Frame(files_card, style="Card.TFrame")
        btns.pack(fill="x", pady=(8, 0))
        ttk.Button(btns, text=T("add_files"), style="Ghost.TButton",
                   command=self._add_files).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text=T("add_folder"), style="Ghost.TButton",
                   command=self._add_folder).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text=T("remove_selected"), style="Ghost.TButton",
                   command=self._remove_sel).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text=T("clear"), style="Ghost.TButton",
                   command=self._clear).pack(side="left", padx=(0, 6))
        # 調整順序（合併時就是照清單順序接）
        ttk.Button(btns, text="↑", style="Ghost.TButton", width=2,
                   command=lambda: self._move(-1)).pack(side="left", padx=(0, 4))
        ttk.Button(btns, text="↓", style="Ghost.TButton", width=2,
                   command=lambda: self._move(1)).pack(side="left")
        self.count_lbl = ttk.Label(btns, text=T("n_files", 0), style="Sub.TLabel")
        self.count_lbl.pack(side="right")

        # --- 設定卡片 ---
        _, opt_card = self._card(self.root, T("settings"))
        grid = ttk.Frame(opt_card, style="Card.TFrame")
        grid.pack(fill="x", pady=(8, 0))
        # 第一列：操作與共用選項；自動組合再多一列勾選項、一列各步驟的參數。
        # 參數欄位只有一份，依操作放進 row_main 或 row_extra。
        self.row_main = ttk.Frame(grid, style="Card.TFrame")
        self.row_main.pack(fill="x")
        self.row_steps = ttk.Frame(grid, style="Card.TFrame")
        self.row_extra = ttk.Frame(grid, style="Card.TFrame")
        self.order_lbl = ttk.Label(grid, style="Sub.TLabel")
        self.step_vars = {}
        for code in CHAIN_UI:
            var = self.step_vars[code] = tk.BooleanVar(value=False)
            ttk.Checkbutton(self.row_steps, text=T("st_" + code), variable=var,
                            command=self._on_op_change).pack(
                side="left", padx=(0, 16))

        ttk.Label(self.row_main, text=T("operation"), style="Sub.TLabel").grid(
            row=0, column=0, sticky="w")
        op_labels = [T("op_" + c) for c in OP_ORDER]
        self._op_by_label = dict(zip(op_labels, OP_ORDER))
        self.op_var = tk.StringVar(value=T("op_pipeline"))
        op_menu = ttk.Combobox(self.row_main, textvariable=self.op_var, state="readonly",
                               values=op_labels, width=28)
        op_menu.grid(row=1, column=0, sticky="w", padx=(0, 14))
        op_menu.bind("<<ComboboxSelected>>", lambda e: self._on_op_change())

        ttk.Label(self.row_main, text=T("device"), style="Sub.TLabel").grid(
            row=0, column=1, sticky="w")
        self.dev_var = tk.StringVar(value="auto")
        self.dev_menu = ttk.Combobox(self.row_main, textvariable=self.dev_var,
                                     state="readonly",
                                     values=["auto", "cuda", "cpu"], width=7)
        self.dev_menu.grid(row=1, column=1, sticky="w", padx=(0, 14))

        # 轉檔專用參數
        self.fmt_lbl = ttk.Label(grid, text=T("out_format"), style="Sub.TLabel")
        self.fmt_var = tk.StringVar(value="mp3")
        self.fmt_menu = ttk.Combobox(grid, textvariable=self.fmt_var,
                                     state="readonly",
                                     values=OP_FORMATS["convert"], width=7)
        self.br_lbl = ttk.Label(grid, text=T("bitrate"), style="Sub.TLabel")
        self.br_var = tk.StringVar(value="320k")
        self.br_menu = ttk.Combobox(grid, textvariable=self.br_var,
                                    state="readonly", values=BITRATES, width=7)

        # 分割專用參數
        self.seg_lbl = ttk.Label(grid, text=T("seg_len"), style="Sub.TLabel")
        self.seg_var = tk.StringVar(value="5")
        self.seg_spin = ttk.Spinbox(grid, textvariable=self.seg_var,
                                    from_=1, to=999, width=6)

        # 去靜音專用參數
        self.th_lbl = ttk.Label(grid, text=T("thresh"), style="Sub.TLabel")
        self.th_var = tk.StringVar(value="-40")
        self.th_spin = ttk.Spinbox(grid, textvariable=self.th_var,
                                   from_=-80, to=-10, width=6)
        self.ms_lbl = ttk.Label(grid, text=T("min_sil"), style="Sub.TLabel")
        self.ms_var = tk.StringVar(value="500")
        self.ms_spin = ttk.Spinbox(grid, textvariable=self.ms_var,
                                   from_=100, to=10000, increment=100, width=7)

        # 分離說話人專用參數
        self.spk_lbl = ttk.Label(grid, text=T("spk_count"), style="Sub.TLabel")
        self.spk_var = tk.StringVar(value="2")
        self.spk_spin = ttk.Spinbox(grid, textvariable=self.spk_var,
                                    from_=0, to=10, width=6)

        # 標準化專用參數
        norm_labels = [T("norm_" + c) for c in NORM_ORDER]
        self._norm_by_label = dict(zip(norm_labels, NORM_ORDER))
        self.norm_lbl = ttk.Label(grid, text=T("norm_std"), style="Sub.TLabel")
        self.norm_var = tk.StringVar(value=norm_labels[1])
        self.norm_menu = ttk.Combobox(grid, textvariable=self.norm_var,
                                      state="readonly",
                                      values=norm_labels, width=20)

        # 輸出位置
        out_row = ttk.Frame(opt_card, style="Card.TFrame")
        out_row.pack(fill="x", pady=(10, 0))
        ttk.Label(out_row, text=T("out_location"), style="Sub.TLabel").pack(anchor="w")
        out_inner = ttk.Frame(out_row, style="Card.TFrame")
        out_inner.pack(fill="x", pady=(2, 0))
        self.out_var = tk.StringVar(value=str(HERE / "output"))
        ttk.Entry(out_inner, textvariable=self.out_var).pack(
            side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Button(out_inner, text=T("choose"), style="Ghost.TButton",
                   command=self._choose_output).pack(side="left")

        # --- 進度卡片 ---
        _, prog_card = self._card(self.root, T("progress_title"))

        self.file_lbl = ttk.Label(prog_card, text=T("not_started"),
                                  style="Card.TLabel")
        self.file_lbl.pack(anchor="w", pady=(8, 2))

        cur_row = ttk.Frame(prog_card, style="Card.TFrame")
        cur_row.pack(fill="x")
        self.cur_bar = ttk.Progressbar(cur_row, maximum=100,
                                       style="Accent.Horizontal.TProgressbar")
        self.cur_bar.pack(side="left", fill="x", expand=True)
        self.cur_pct_lbl = ttk.Label(cur_row, text="0%", style="Sub.TLabel",
                                     width=5, anchor="e")
        self.cur_pct_lbl.pack(side="left", padx=(8, 0))

        total_head = ttk.Frame(prog_card, style="Card.TFrame")
        total_head.pack(fill="x", pady=(10, 2))
        ttk.Label(total_head, text=T("overall"), style="Sub.TLabel").pack(side="left")
        self.total_lbl = ttk.Label(total_head, text="0 / 0", style="Sub.TLabel")
        self.total_lbl.pack(side="right")
        self.total_bar = ttk.Progressbar(prog_card, maximum=100,
                                         style="Accent.Horizontal.TProgressbar")
        self.total_bar.pack(fill="x")

        self.status = ttk.Label(prog_card, text=T("ready"), style="Sub.TLabel")
        self.status.pack(anchor="w", pady=(8, 0))

        # --- 執行按鈕列 ---
        run_row = ttk.Frame(self.root)
        run_row.pack(fill="x", padx=16, pady=(0, 8))
        self.run_btn = ttk.Button(run_row, text=T("start"),
                                  style="Accent.TButton", command=self._run)
        self.run_btn.pack(side="left")
        self.stop_btn = ttk.Button(run_row, text=T("stop"), style="Stop.TButton",
                                   command=self._stop, state="disabled")
        self.stop_btn.pack(side="left", padx=(8, 0))
        self.log_btn = ttk.Button(run_row, text=T("show_log"),
                                  style="Ghost.TButton", command=self._toggle_log)
        self.log_btn.pack(side="right")
        self.open_btn = ttk.Button(run_row, text=T("open_out"),
                                   style="Ghost.TButton",
                                   command=self._open_output)
        self.open_btn.pack(side="right", padx=(0, 8))

        # --- 日誌（預設收合）---
        self.log_outer = tk.Frame(self.root, bg=CARD,
                                  highlightbackground=BORDER,
                                  highlightthickness=1, bd=0)
        log_inner = ttk.Frame(self.log_outer, style="Card.TFrame")
        log_inner.pack(fill="both", expand=True, padx=10, pady=8)
        self.log = tk.Text(log_inner, height=8, wrap="word", state="disabled",
                           bg="#FAFAFC", fg=SUBTEXT, font=FONT_MONO, bd=0,
                           highlightthickness=0)
        self.log.pack(side="left", fill="both", expand=True)
        lsb = ttk.Scrollbar(log_inner, command=self.log.yview)
        lsb.pack(side="left", fill="y")
        self.log.config(yscrollcommand=lsb.set)
        self.log_visible = False

    # ------------------------------------------------------------- 語言切換
    def _on_lang_change(self, event=None):
        code = {v: k for k, v in LANG_NAMES.items()}.get(self.lang_var.get(), "zh")
        if code == self.lang:
            return
        if self.running:
            # 處理中不重建 UI，避免打斷進度顯示
            self.lang_var.set(LANG_NAMES[self.lang])
            return
        self.lang = code

        # 保留目前狀態後整個重建介面（操作與標準的選項文字會跟著語言變，
        # 所以用代碼保存）
        files = list(self.files)
        options = self._options()
        save_settings(options)
        if self.log_visible:
            self._toggle_log()
        self._stop_previews()
        set_lang(code)
        for w in self.root.winfo_children():
            w.destroy()
        self.files = []
        self._build_ui()
        for f in files:
            self._add_path(f)
        self._restore_options(options)
        self._on_op_change()

    # ------------------------------------------------------------- 設定記憶
    def _simple_vars(self) -> dict:
        """可以原樣存取的選項（操作與標準化標準另外用代碼存）。"""
        return {"out": self.out_var, "device": self.dev_var,
                "format": self.fmt_var, "bitrate": self.br_var,
                "segment": self.seg_var, "speakers": self.spk_var,
                "threshold": self.th_var, "min_silence": self.ms_var}

    def _options(self) -> dict:
        data = {k: v.get() for k, v in self._simple_vars().items()}
        data["lang"] = self.lang
        data["op"] = self._op()
        data["steps"] = self._steps()
        data["norm"] = self._norm_by_label.get(self.norm_var.get(), "g16")
        return data

    def _restore_options(self, data: dict):
        for key, var in self._simple_vars().items():
            if isinstance(data.get(key), str) and data[key]:
                var.set(data[key])
        if data.get("op") in OP_ORDER:
            self.op_var.set(T("op_" + data["op"]))
        if isinstance(data.get("steps"), list):
            for code, var in self.step_vars.items():
                var.set(code in data["steps"])
        if data.get("norm") in NORM_ORDER:
            self.norm_var.set(T("norm_" + data["norm"]))

    def _op(self) -> str:
        """目前選擇的操作代碼。"""
        return self._op_by_label.get(self.op_var.get(), OP_ORDER[0])

    def _toggle_log(self):
        # 視窗跟著長高 / 縮回，不然日誌會被擠出視窗或把檔案清單壓扁
        self.root.update_idletasks()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        extra = self.log_outer.winfo_reqheight() + 12
        resize = self.root.state() == "normal"
        if self.log_visible:
            self.log_outer.pack_forget()
            self.log_btn.config(text=T("show_log"))
            h -= extra
        else:
            self.log_outer.pack(fill="both", padx=16, pady=(0, 12))
            self.log_btn.config(text=T("hide_log"))
            h = min(h + extra, self.root.winfo_screenheight() - 80)
        self.log_visible = not self.log_visible
        self._fit_window()
        if resize:
            self.root.geometry(f"{w}x{max(self.root.minsize()[1], h)}")

    @staticmethod
    def _place(row, pairs, first_col):
        """把 (標籤, 欄位) 依序放進指定的列。"""
        for col, (label, field) in enumerate(pairs, first_col):
            label.grid(in_=row, row=0, column=col, sticky="w", padx=(0, 14))
            field.grid(in_=row, row=1, column=col, sticky="w", padx=(0, 14))

    def _steps(self) -> list:
        """自動組合目前勾選的步驟。"""
        return [c for c in CHAIN_UI if self.step_vars[c].get()]

    def _fit_window(self):
        """選項變多、放不下時把視窗拉高，避免底部的按鈕被擠出畫面。"""
        self.root.update_idletasks()
        need = min(self.root.winfo_reqheight(),
                   self.root.winfo_screenheight() - 80)
        self.root.minsize(680, need)
        w, h = self.root.winfo_width(), self.root.winfo_height()
        # 視窗還沒顯示時寬高是 1，那時由最初的 geometry 決定大小
        if self.root.state() == "normal" and 1 < h < need:
            self.root.geometry(f"{w}x{need}")

    def _on_op_change(self):
        """依操作顯示對應的參數欄位。"""
        op = self._op()
        steps = self._steps()
        uses_gpu = op in OP_GPU or (op == "chain" and OP_GPU & set(steps))
        self.dev_menu.config(state="readonly" if uses_gpu else "disabled")
        self.run_btn.config(text=T("start_cut" if op == "cut" else "start"))

        fmt = (self.fmt_lbl, self.fmt_menu)
        rate = (self.br_lbl, self.br_menu)
        trim = [(self.th_lbl, self.th_spin), (self.ms_lbl, self.ms_spin)]
        seg = (self.seg_lbl, self.seg_spin)
        norm = (self.norm_lbl, self.norm_menu)
        spk = (self.spk_lbl, self.spk_spin)
        fields = {
            "chain": [fmt, rate],
            "convert": [fmt, rate],
            "extract": [fmt, rate],
            "vocals": [fmt],
            "trim": [fmt] + trim,
            "pipeline": [fmt] + trim,
            "split": [seg],
            "normalize": [norm],
            "speakers": [spk],
        }
        for pair in (fmt, rate, *trim, seg, norm, spk):
            for w in pair:
                w.grid_forget()
        self._place(self.row_main, fields.get(op, []), 2)

        for w in (self.row_steps, self.row_extra, self.order_lbl):
            w.pack_forget()
        if op == "chain":
            self.row_steps.pack(fill="x", pady=(10, 0))
            extra = []
            for step, pairs in (("speakers", [spk]), ("trim", trim),
                                ("normalize", [norm]), ("split", [seg])):
                if step in steps:
                    extra += pairs
            if extra:
                self._place(self.row_extra, extra, 0)
                self.row_extra.pack(fill="x", pady=(8, 0))
            names = " → ".join(T("st_" + s)
                               for s in audio_tool.chain_order(steps))
            self.order_lbl.config(text=T("chain_order", names) if names
                                  else T("chain_none"))
            self.order_lbl.pack(anchor="w", pady=(8, 0))
        self._fit_window()

        if op in OP_FORMATS:
            self.fmt_menu.config(values=OP_FORMATS[op])
            if self.fmt_var.get() not in OP_FORMATS[op]:
                self.fmt_var.set("mp3")

    # ------------------------------------------------------------- 檔案操作
    def _on_drop(self, event):
        # tkdnd 用 {} 包住含空白的路徑，splitlist 可正確拆解
        for p in self.root.tk.splitlist(event.data):
            if os.path.isdir(p):
                self._add_dir(p)
            else:
                self._add_path(p)

    def _add_path(self, p):
        p = str(Path(p))
        if os.path.isfile(p) and p not in self.files:
            self.files.append(p)
            self.listbox.insert(tk.END, Path(p).name + "　—　" + p)
            self._update_count()

    def _update_count(self):
        self.count_lbl.config(text=T("n_files", len(self.files)))

    def _add_files(self):
        paths = filedialog.askopenfilenames(
            title=T("dlg_pick_files"),
            filetypes=[(T("dlg_media"),
                        " ".join("*" + e for e in sorted(MEDIA_EXTS))),
                       (T("dlg_all"), "*.*")])
        for p in paths:
            self._add_path(p)

    def _add_folder(self):
        d = filedialog.askdirectory(title=T("dlg_pick_folder"))
        if d:
            self._add_dir(d)

    def _add_dir(self, d):
        """加入資料夾裡（不含子資料夾）的音訊 / 影片檔。"""
        found = [p for p in sorted(Path(d).iterdir())
                 if p.is_file() and p.suffix.lower() in MEDIA_EXTS]
        for p in found:
            self._add_path(p)
        if not found:
            self.status.config(text=T("skipped"))

    def _select_all(self, _event=None):
        self.listbox.selection_set(0, tk.END)
        return "break"

    def _remove_sel(self):
        for i in reversed(self.listbox.curselection()):
            del self.files[i]
            self.listbox.delete(i)
        self._update_count()

    def _clear(self):
        self.files.clear()
        self.listbox.delete(0, tk.END)
        self._update_count()

    def _move(self, delta):
        """把選取的項目整組上移 (-1) 或下移 (+1) 一格。"""
        sel = list(self.listbox.curselection())
        if not sel:
            return
        if (delta < 0 and sel[0] == 0) or \
           (delta > 0 and sel[-1] == len(self.files) - 1):
            return
        # 往下移要從最後一個開始搬，才不會互相踩到
        for i in (sel if delta < 0 else reversed(sel)):
            j = i + delta
            self.files[i], self.files[j] = self.files[j], self.files[i]
            text = self.listbox.get(i)
            self.listbox.delete(i)
            self.listbox.insert(j, text)
        self.listbox.selection_clear(0, tk.END)
        for i in sel:
            self.listbox.selection_set(i + delta)
        self.listbox.see(sel[0] + delta)

    def _choose_output(self):
        if self._op() in OP_FILE_OUT:
            p = filedialog.asksaveasfilename(
                title=T("dlg_out_mp3"), defaultextension=".mp3",
                filetypes=[("MP3", "*.mp3")])
        else:
            p = filedialog.askdirectory(title=T("dlg_pick_outdir"))
        if p:
            self.out_var.set(p)

    # --------------------------------------------------------------- 執行
    def _log(self, msg):
        self.log.config(state="normal")
        self.log.insert(tk.END, msg)
        self.log.see(tk.END)
        self.log.config(state="disabled")

    def _run(self):
        if not self.files:
            messagebox.showwarning(T("msg_no_files_t"), T("msg_no_files"))
            return
        if self.running:
            messagebox.showinfo(T("msg_busy_t"), T("msg_busy"))
            return

        op = self._op()
        out = self.out_var.get().strip()
        if not out:
            messagebox.showwarning(T("msg_no_out_t"), T("msg_no_out"))
            return

        # 分離說話人需要 Hugging Face token，先檢查並給說明
        steps = self._steps() if op == "chain" else []
        if op == "chain" and not steps:
            messagebox.showwarning(T("msg_no_steps_t"), T("msg_no_steps"))
            return
        if self.chain_editor is not None and self.chain_editor.winfo_exists():
            self.chain_editor.lift()        # 還在選片段，先把那個視窗選完
            return
        if "speakers" in (op, *steps) and not has_hf_token():
            messagebox.showwarning(T("msg_no_token_t"), T("msg_no_token"))
            return

        # 輸出位置欄位可能是資料夾，也可能是合併時選的 .mp3 檔名，
        # 依操作換算成真正要用的路徑。
        out_path = Path(out)
        if op in OP_FILE_OUT:
            if out_path.is_dir() or out_path.suffix.lower() != ".mp3":
                # 給的是資料夾：把結果放進去（不是在旁邊生出「資料夾名.mp3」）
                out_path = unique_path(out_path / "merged.mp3")
            out_path.parent.mkdir(parents=True, exist_ok=True)
        elif out_path.suffix.lower() == ".mp3" and not out_path.is_dir():
            # 欄位裡還留著合併用的檔名：其他操作改用它所在的資料夾
            out_path = out_path.parent
        out = str(out_path)

        # 剪輯是互動式操作：開波形編輯視窗，輸出由編輯器觸發
        if op == "cut":
            Path(out).mkdir(parents=True, exist_ok=True)
            sel = self.listbox.curselection()
            idx = sel[0] if sel else 0
            f = self.files[idx]
            if len(self.files) > 1:
                self.status.config(text=T("cut_one_at_a_time", Path(f).name))
            CutEditor(self, f, Path(out))
            return

        # 組命令，每個元素是一條完整命令 (list)
        cmds = []
        base = [sys.executable, str(AUDIO_TOOL)]
        dev = self.dev_var.get()
        fmt = self.fmt_var.get()
        taken = set()       # 這一批已預定的輸出名稱
        trim_args = []
        if op in ("trim", "pipeline") or "trim" in steps:
            try:
                trim_args = [f"--silence-thresh={int(self.th_var.get())}",
                             f"--min-silence-len={int(self.ms_var.get())}"]
                if int(self.th_var.get()) >= 0 or int(self.ms_var.get()) < 10:
                    raise ValueError
            except ValueError:
                messagebox.showwarning(T("msg_bad_seg_t"), T("msg_bad_trim"))
                return

        secs = 300
        if "split" in (op, *steps):
            try:
                secs = max(1, int(float(self.seg_var.get()) * 60))
            except ValueError:
                messagebox.showwarning(T("msg_bad_seg_t"), T("msg_bad_seg"))
                return
        try:
            n_spk = max(0, int(self.spk_var.get()))
        except ValueError:
            n_spk = 2
        norm_args = NORM_ARGS[self._norm_by_label.get(self.norm_var.get(), "g16")]

        if op == "chain":
            save_settings(self._options())
            args = ["--steps", ",".join(steps), "--fmt", fmt,
                    "--bitrate", self.br_var.get(), "-d", dev,
                    "--seconds", str(secs), "--speakers", str(n_spk)]
            args += trim_args + norm_args
            files = list(self.files)

            def start(cuts):
                self._start_chain(files, steps, args, cuts, Path(out))

            if "cut" in steps:
                self._collect_cuts(files, Path(out), [], start)
            else:
                start([])
            return

        def dst(file_name):
            return str(unique_path(Path(out) / file_name, taken))

        if op == "merge":
            cmds.append(base + ["merge"] + self.files + ["-o", out])
        else:
            Path(out).mkdir(parents=True, exist_ok=True)
            for f in self.files:
                stem = Path(f).stem
                if op == "extract":
                    cmds.append(base + ["extract", f, "-o", dst(f"{stem}.{fmt}"),
                                        "--bitrate", self.br_var.get()])
                elif op == "convert":
                    cmds.append(base + ["convert", f, "-o", dst(f"{stem}.{fmt}"),
                                        "--bitrate", self.br_var.get()])
                elif op == "normalize":
                    ext = Path(f).suffix.lower()
                    if ext not in SUPPORTED_OUT_EXTS:
                        ext = ".mp3"
                    cmds.append(base + ["normalize", f, "-o",
                                        dst(f"{stem}_norm{ext}")]
                                + norm_args)
                elif op == "split":
                    name = unique_prefix(Path(out), stem,
                                         "_[0-9][0-9][0-9].*", taken)
                    cmds.append(base + ["split", f, "-o", out, "--name=" + name,
                                        "--seconds", str(secs)])
                elif op == "vocals":
                    # 結果放在 <輸出>/htdemucs/<名稱>/ 底下
                    name = unique_prefix(Path(out) / "htdemucs", stem, "", taken)
                    cmds.append(base + ["vocals", f, "-o", out, "-d", dev,
                                        "--name=" + name]
                                + (["--wav"] if fmt == "wav" else []))
                elif op == "speakers":
                    name = unique_prefix(Path(out), stem, "_speaker*", taken)
                    cmds.append(base + ["speakers", f, "-o", out,
                                        "--name=" + name,
                                        "--speakers", str(n_spk), "-d", dev])
                elif op == "trim":
                    cmds.append(base + ["trim", f, "-o",
                                        dst(f"{stem}_clean.{fmt}")] + trim_args)
                elif op == "pipeline":
                    cmds.append(base + ["pipeline", f, "-o",
                                        dst(f"{stem}_vocal_clean.{fmt}"),
                                        "-d", dev] + trim_args)

        save_settings(self._options())
        self._start_cmds(cmds, self.op_var.get(),
                         out_path.parent if op in OP_FILE_OUT else out_path)

    def _collect_cuts(self, files, out_dir, cuts, then):
        """
        自動組合含剪輯時：逐一開剪輯視窗讓使用者選片段，全部選完才開始。

        cuts 依檔案順序累積 (模式, 片段字串)，沒有要剪的檔案是 None。
        """
        i = len(cuts)
        if i == len(files):
            self.chain_editor = None
            then(cuts)
            return
        self.status.config(text=T("chain_cutting", i + 1, len(files)))

        def done(cut):
            self._collect_cuts(files, out_dir, cuts + [cut], then)

        def cancel():
            self.chain_editor = None
            self.status.config(text=T("chain_cancelled"))

        self.chain_editor = CutEditor(
            self, files[i], out_dir, on_done=done, on_cancel=cancel,
            done_text=T("ed_start" if i == len(files) - 1 else "ed_next"))

    def _start_chain(self, files, steps, args, cuts, out):
        """把自動組合的設定換成命令：要合併就一條命令，否則一個檔案一條。"""
        base = [sys.executable, str(AUDIO_TOOL), "chain"]
        cuts = cuts or [None] * len(files)
        merge = "merge" in steps and len(files) > 1
        groups = ([list(zip(files, cuts))] if merge
                  else [[pair] for pair in zip(files, cuts)])
        cmds, taken = [], set()
        for group in groups:
            stem = "merged" if merge else Path(group[0][0]).stem + "_processed"
            name = unique_prefix(out, stem, "*", taken)
            cmd = base + [f for f, _ in group] + ["-o", str(out),
                                                  "--name=" + name] + args
            for i, (_, cut) in enumerate(group, 1):
                if cut:
                    cmd += ["--cut", f"{i}:{cut[0]}:{cut[1]}"]
            cmds.append(cmd)
        self._start_cmds(cmds, T("op_chain"), out)

    def _open_output(self):
        """開啟最近一次輸出的資料夾；還沒跑過就開目前設定的位置。"""
        target = self.last_out
        if target is None:
            target = Path(self.out_var.get().strip() or ".")
            if target.suffix.lower() == ".mp3" and not target.is_dir():
                target = target.parent
        target = Path(target)
        target.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(target)
        else:
            subprocess.Popen(["xdg-open", str(target)])

    def _notify_done(self):
        """視窗不在前景時，閃爍工作列圖示提醒。"""
        self.root.bell()
        if os.name != "nt":
            return
        try:
            # 下拉選單展開時 focus_displayof 會丟 KeyError，一併放在 try 裡
            if self.root.focus_displayof() is not None:
                return
            import ctypes
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            ctypes.windll.user32.FlashWindow(hwnd, True)
        except Exception:
            pass

    def _start_cmds(self, cmds, title, out_dir=None):
        """啟動一批命令並更新進度 UI（也供剪輯編輯器使用）。"""
        if self.running:
            messagebox.showinfo(T("msg_busy_t"), T("msg_busy"))
            return
        self.running = True
        self.started_at = time.monotonic()
        if out_dir is not None:
            self.last_out = Path(out_dir)
        self.stop_flag.clear()
        self.run_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.total_bar.config(value=0)
        self.cur_bar.config(value=0)
        self.cur_pct_lbl.config(text="0%")
        self.total_lbl.config(text=f"0 / {len(cmds)}")
        self.status.config(text=T("status_processing"))
        self._log(T("log_start", title, len(cmds)))
        threading.Thread(target=self._worker, args=(cmds,), daemon=True).start()

    def _stop(self):
        if not self.running:
            return
        self.stop_flag.set()
        self.status.config(text=T("status_stopping"))
        self._kill_proc()

    def _kill_proc(self):
        """結束目前的子程序，連同它底下的 demucs / ffmpeg。"""
        proc = self.proc
        if proc is None:
            return
        if os.name == "nt":
            # taskkill /T 會把整棵程序樹一起結束
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True, creationflags=_NO_WINDOW)
        else:
            proc.terminate()

    def _stop_previews(self):
        """停掉所有剪輯視窗的試聽（ffplay）。"""
        for w in self.root.winfo_children():
            if isinstance(w, CutEditor):
                w._stop_preview()

    def _on_close(self):
        """關閉視窗：處理中先確認，並把子程序一起結束，不留在背景繼續跑。"""
        if self.running:
            if not messagebox.askyesno(T("msg_quit_t"), T("msg_quit")):
                return
            self.stop_flag.set()     # 先設旗標，worker 才不會接著開下一個檔
            self._kill_proc()
        self._stop_previews()
        save_settings(self._options())
        self.root.destroy()

    def _emit_progress(self, line, i, n):
        """進度列 → 進度條更新；回傳是否已處理（不進日誌）。"""
        prog = parse_progress(line)
        if prog is None:
            return False
        pct, text = prog
        # 中途最多顯示 99%，真正的 100% 由 worker 在子程序成功結束時送出。
        self.queue.put(("pct", i, n, min(99, pct)))
        self.queue.put(("sub", text))
        return True

    def _worker(self, cmds):
        # PYTHONUNBUFFERED=1：強制子程序即時輸出，否則 Demucs 進度條會卡在
        # 緩衝區裡，畫面看起來像當機。
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        n = len(cmds)
        ok = 0
        failed = []
        for i, cmd in enumerate(cmds, 1):
            if self.stop_flag.is_set():
                break
            # cmd = [python, audio_tool.py, <op>, <input...>, ...]
            name = next((Path(c).name for c in cmd[3:] if os.path.sep in c),
                        cmd[2])
            self.queue.put(("file", i, n, name))
            self.queue.put(("log", f"\n--- [{i}/{n}] {name} ---\n"))
            try:
                self.proc = subprocess.Popen(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
                    errors="replace", bufsize=1, env=env,
                    creationflags=_NO_WINDOW)
                # 剛好在啟動的瞬間按了停止 / 關視窗：別讓這個程序漏網
                if self.stop_flag.is_set():
                    self._kill_proc()
                # 文字模式下 \r 與 \n 都算換行，所以 tqdm 用 \r 更新的進度
                # 也是一行一行進來；進度列轉給進度條，其餘寫進日誌。
                for raw in self.proc.stdout:
                    line = raw.strip()
                    if line and not self._emit_progress(line, i, n):
                        self.queue.put(("log", raw.rstrip("\n") + "\n"))
                self.proc.wait()
                if self.proc.returncode == 0:
                    ok += 1
                    self.queue.put(("pct", i, n, 100))
                elif not self.stop_flag.is_set():
                    failed.append(name)
                    self.queue.put(("log", T("log_fail", self.proc.returncode)))
            except Exception as e:
                failed.append(name)
                self.queue.put(("log", T("log_err", e)))
            finally:
                self.proc = None
        stopped = self.stop_flag.is_set()
        if stopped:
            msg = T("status_stopped", ok, n)
        else:
            msg = T("status_done", ok, n)
        self.queue.put(("done", ok, n, msg, failed, stopped))

    def _drain_queue(self):
        try:
            while True:
                item = self.queue.get_nowait()
                kind = item[0]
                if kind == "log":
                    self._log(item[1])
                elif kind == "file":
                    _, i, n, name = item
                    self.file_lbl.config(text=name)
                    self.total_lbl.config(text=f"{i - 1} / {n}")
                    self.cur_bar.config(value=0)
                    self.cur_pct_lbl.config(text="0%")
                    self.total_bar.config(value=(i - 1) / n * 100)
                elif kind == "pct":
                    _, i, n, pct = item
                    self.cur_bar.config(value=pct)
                    self.cur_pct_lbl.config(text=f"{pct}%")
                    self.total_bar.config(value=((i - 1) + pct / 100) / n * 100)
                    if pct >= 100:
                        self.total_lbl.config(text=f"{i} / {n}")
                elif kind == "sub":
                    self.status.config(text=item[1][:90])
                elif kind == "done":
                    _, ok, n, msg, failed, stopped = item
                    took = int(time.monotonic() - self.started_at)
                    msg = T("elapsed", msg, f"{took // 60}:{took % 60:02d}")
                    self._log(f"\n===== {msg} =====\n")
                    self.status.config(text=msg)
                    if stopped:
                        label = T("done_stopped")
                    elif not failed:
                        label = T("done_all")
                    elif ok == 0:
                        label = T("done_failed")
                    else:
                        label = T("done_partial", len(failed))
                    self.file_lbl.config(text=label)
                    self.running = False
                    self.run_btn.config(state="normal")
                    self.stop_btn.config(state="disabled")
                    if failed and not stopped:
                        # 失敗原因在日誌裡，直接攤開給使用者看
                        if not self.log_visible:
                            self._toggle_log()
                        names = "\n".join(failed[:10])
                        if len(failed) > 10:
                            names += "\n…"
                        messagebox.showwarning(
                            T("msg_failed_t"), T("msg_failed", ok, n, names))
                    elif not stopped:
                        self._notify_done()
        except queue.Empty:
            pass
        self.root.after(100, self._drain_queue)


class CutEditor(tk.Toplevel):
    """
    剪輯視窗：在波形上拖曳選取片段 → 試聽 → 加入清單 → 輸出。

    清單裡的片段可以是「剪掉」或「只保留這些」。
    給了 on_done 時不自己輸出，而是把結果交給它（自動組合用）：
    on_done((模式, "開始-結束,…")) 或 on_done(None)＝這個檔案不剪。
    """

    WAVE_COLOR   = "#9CC3EE"   # 波形
    SEL_FILL     = "#D9EAFB"   # 目前選取
    REM_FILL     = "#FDE3E1"   # 已排定移除
    REM_EDGE     = "#FF3B30"
    KEEP_FILL    = "#DDF3E1"   # 已排定保留
    KEEP_EDGE    = "#34C759"
    PEAKS_PER_SEC = 100
    MIN_VIEW      = 2.0         # 最多放大到畫面寬 = 2 秒

    def __init__(self, app, file_path, out_dir, on_done=None, on_cancel=None,
                 done_text=None):
        super().__init__(app.root)
        self.app = app
        self.path = Path(file_path)
        self.out_dir = Path(out_dir)
        self.on_done = on_done
        self.on_cancel = on_cancel
        self.done_text = done_text or T("ed_export")
        self.title(T("ed_title", self.path.name))
        self.geometry("800x560")
        self.minsize(680, 500)
        self.configure(bg=BG)
        self.transient(app.root)

        self.duration = 0.0
        self.peaks = None            # 每 1/PEAKS_PER_SEC 秒一個峰值，0~1
        self.view = (0.0, 0.0)       # 目前顯示的時間範圍（秒）
        self.load_error = None
        self.sel = None              # 目前選取 (start_s, end_s)
        self.segs = []               # 清單裡的片段 [(start_s, end_s)]
        self.play_proc = None
        self._anchor = None

        self._build()
        self.protocol("WM_DELETE_WINDOW", self._close)
        threading.Thread(target=self._load_waveform, daemon=True).start()
        self.after(100, self._poll_loaded)

    # ------------------------------------------------------------- UI
    def _build(self):
        head = ttk.Frame(self)
        head.pack(fill="x", padx=16, pady=(12, 6))
        ttk.Label(head, text=self.path.name, style="Title.TLabel").pack(side="left")
        self.dur_lbl = ttk.Label(head, text=T("ed_loading"), style="Bg.TLabel",
                                 foreground=SUBTEXT)
        self.dur_lbl.pack(side="right")

        # 波形卡片
        wave_outer = tk.Frame(self, bg=CARD, highlightbackground=BORDER,
                              highlightthickness=1, bd=0)
        wave_outer.pack(fill="x", padx=16, pady=(0, 8))
        self.canvas = tk.Canvas(wave_outer, height=150, bg=CARD, bd=0,
                                highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="x", padx=8, pady=(8, 2))
        self.hbar = ttk.Scrollbar(wave_outer, orient="horizontal",
                                  command=self._on_scrollbar)
        self.hbar.pack(fill="x", padx=8, pady=(0, 8))
        self.hbar.set(0, 1)
        self.canvas.bind("<Button-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Shift-MouseWheel>", self._on_shift_wheel)
        self.canvas.bind("<Configure>", lambda e: self._render())

        hint_row = ttk.Frame(self)
        hint_row.pack(fill="x", padx=16, pady=(0, 6))
        ttk.Label(hint_row, text=T("ed_hint"), style="Bg.TLabel",
                  foreground=SUBTEXT, font=FONT_SM).pack(side="left")
        ttk.Button(hint_row, text=T("ed_zoom_all"), style="Ghost.TButton",
                   command=lambda: self._set_view(0, self.duration)).pack(
            side="right")

        # 選取控制列
        selrow_outer = tk.Frame(self, bg=CARD, highlightbackground=BORDER,
                                highlightthickness=1, bd=0)
        selrow_outer.pack(fill="x", padx=16, pady=(0, 8))
        selrow = ttk.Frame(selrow_outer, style="Card.TFrame")
        selrow.pack(fill="x", padx=12, pady=10)

        ttk.Label(selrow, text=T("ed_select"), style="Sub.TLabel").pack(side="left")
        self.start_var = tk.StringVar()
        self.end_var = tk.StringVar()
        ttk.Entry(selrow, textvariable=self.start_var, width=10).pack(
            side="left", padx=(8, 2))
        ttk.Label(selrow, text="—", style="Card.TLabel").pack(side="left")
        ttk.Entry(selrow, textvariable=self.end_var, width=10).pack(
            side="left", padx=(2, 8))
        ttk.Button(selrow, text=T("ed_apply"), style="Ghost.TButton",
                   command=self._apply_entries).pack(side="left", padx=(0, 12))

        self.play_btn = ttk.Button(selrow, text=T("ed_play"), style="Ghost.TButton",
                                   command=self._preview)
        self.play_btn.pack(side="left", padx=(0, 6))
        ttk.Button(selrow, text=T("ed_stop"), style="Ghost.TButton",
                   command=self._stop_preview).pack(side="left", padx=(0, 12))

        ttk.Button(selrow, text=T("ed_add"), style="Accent.TButton",
                   command=self._add_seg).pack(side="right")

        # 移除清單卡片
        list_outer = tk.Frame(self, bg=CARD, highlightbackground=BORDER,
                              highlightthickness=1, bd=0)
        list_outer.pack(fill="both", expand=True, padx=16, pady=(0, 8))
        list_inner = ttk.Frame(list_outer, style="Card.TFrame")
        list_inner.pack(fill="both", expand=True, padx=12, pady=10)

        mode_row = ttk.Frame(list_inner, style="Card.TFrame")
        mode_row.pack(fill="x")
        ttk.Label(mode_row, text=T("ed_list"),
                  style="CardBold.TLabel").pack(side="left", padx=(0, 10))
        self.mode_var = tk.StringVar(value=self.app.cut_mode)
        for mode in ("remove", "keep"):
            ttk.Radiobutton(mode_row, text=T("ed_mode_" + mode), value=mode,
                            variable=self.mode_var,
                            command=self._refresh_segs).pack(
                side="left", padx=(0, 14))
        body = ttk.Frame(list_inner, style="Card.TFrame")
        body.pack(fill="both", expand=True, pady=(6, 0))
        self.rem_list = tk.Listbox(
            body, height=4, activestyle="none", bg="#FAFAFC", fg=TEXT,
            font=FONT, bd=0, highlightthickness=1,
            highlightbackground=BORDER, selectbackground=ACCENT,
            selectforeground="#FFFFFF")
        self.rem_list.pack(side="left", fill="both", expand=True)
        rsb = ttk.Scrollbar(body, command=self.rem_list.yview)
        rsb.pack(side="left", fill="y")
        self.rem_list.config(yscrollcommand=rsb.set)

        lb = ttk.Frame(list_inner, style="Card.TFrame")
        lb.pack(fill="x", pady=(6, 0))
        ttk.Button(lb, text=T("ed_del_item"), style="Ghost.TButton",
                   command=self._del_seg).pack(side="left", padx=(0, 6))
        ttk.Button(lb, text=T("ed_clear"), style="Ghost.TButton",
                   command=self._clear_segs).pack(side="left")
        self.result_lbl = ttk.Label(lb, text="", style="Sub.TLabel")
        self.result_lbl.pack(side="right")

        # 底部：輸出
        bottom = ttk.Frame(self)
        bottom.pack(fill="x", padx=16, pady=(0, 14))
        ttk.Button(bottom, text=self.done_text, style="Accent.TButton",
                   command=self._export).pack(side="right")
        ttk.Button(bottom, text=T("ed_cancel"), style="Ghost.TButton",
                   command=self._close).pack(side="right", padx=(0, 8))

    # ------------------------------------------------------- 波形載入
    def _load_waveform(self):
        """用 ffmpeg 解成 8kHz 單聲道（畫波形夠用），再算每 10ms 的峰值。"""
        try:
            rate = 8000
            r = subprocess.run(
                ["ffmpeg", "-v", "error", "-i", str(self.path), "-vn",
                 "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"],
                stdin=subprocess.DEVNULL, capture_output=True,
                creationflags=_NO_WINDOW)
            samples = array.array("h")
            samples.frombytes(r.stdout[:len(r.stdout) // 2 * 2])
            if not samples:
                raise RuntimeError(
                    r.stderr.decode("utf-8", "replace").strip()[-500:]
                    or "no audio")
            step = rate // self.PEAKS_PER_SEC
            peaks = []
            for i in range(0, len(samples), step):
                chunk = samples[i:i + step]
                peaks.append(max(max(chunk), -min(chunk)) / 32768)
            self.duration = len(samples) / rate
            self.view = (0.0, self.duration)
            self.peaks = peaks
        except Exception as e:
            self.load_error = str(e)

    def _poll_loaded(self):
        if self.load_error is not None:
            messagebox.showerror(T("ed_load_fail_t"),
                                 T("ed_load_fail", self.load_error), parent=self)
            self._close()
            return
        if self.peaks is None:
            self.after(100, self._poll_loaded)
            return
        self.dur_lbl.config(text=T("ed_total", fmt_time(self.duration)))
        self._render()

    # ------------------------------------------------------- 繪圖
    def _x2t(self, x):
        w = max(1, self.canvas.winfo_width())
        a, b = self.view
        return min(max(0.0, a + x / w * (b - a)), self.duration)

    def _t2x(self, t):
        w = max(1, self.canvas.winfo_width())
        a, b = self.view
        return (t - a) / max(0.001, b - a) * w

    def _set_view(self, a, b):
        """設定顯示範圍，超出頭尾時整段平移回來。"""
        if self.peaks is None:
            return
        span = min(max(b - a, self.MIN_VIEW), self.duration)
        a = min(max(0.0, a), self.duration - span)
        self.view = (a, a + span)
        self._render()

    def _on_wheel(self, event):
        # 以游標所在的時間點為中心縮放
        if self.peaks is None:
            return
        a, b = self.view
        span = (b - a) * (0.8 if event.delta > 0 else 1.25)
        span = min(max(span, self.MIN_VIEW), self.duration)
        frac = event.x / max(1, self.canvas.winfo_width())
        start = a + (b - a) * frac - span * frac
        self._set_view(start, start + span)

    def _on_shift_wheel(self, event):
        a, b = self.view
        d = (b - a) * (-0.15 if event.delta > 0 else 0.15)
        self._set_view(a + d, b + d)

    def _on_scrollbar(self, action, value, unit=None):
        a, b = self.view
        span = b - a
        if action == "moveto":
            a = float(value) * self.duration
        else:
            a += int(value) * span * (0.9 if unit == "pages" else 0.1)
        self._set_view(a, a + span)

    def _render(self):
        c = self.canvas
        c.delete("all")
        w = c.winfo_width()
        h = c.winfo_height()
        if self.peaks is None or w < 10:
            c.create_text(w // 2, h // 2, text=T("ed_wave_loading"),
                          fill=SUBTEXT, font=FONT)
            return

        a, b = self.view
        total = max(0.001, self.duration)
        self.hbar.set(a / total, b / total)

        # 清單裡的片段：剪掉＝淡紅，保留＝淡綠
        keep = self.mode_var.get() == "keep"
        fill, edge = ((self.KEEP_FILL, self.KEEP_EDGE) if keep
                      else (self.REM_FILL, self.REM_EDGE))
        for s, e in self.segs:
            if e > a and s < b:
                c.create_rectangle(self._t2x(s), 0, self._t2x(e), h,
                                   fill=fill, outline=edge,
                                   dash=(2, 2))

        # 波形：整條畫成一個多邊形，比每個像素一條線快很多
        mid = h / 2
        n = len(self.peaks)
        first = a * self.PEAKS_PER_SEC
        per_px = (b - a) * self.PEAKS_PER_SEC / w
        top, bottom = [], []
        for x in range(w):
            i = min(n - 1, int(first + x * per_px))
            j = max(i + 1, int(first + (x + 1) * per_px))
            y = max(1.0, max(self.peaks[i:j]) * (h / 2 - 6))
            top += (x, mid - y)
            bottom += (mid + y, x)      # 反轉後變成由右到左的 (x, y)
        c.create_polygon(top + bottom[::-1], fill=self.WAVE_COLOR, outline="",
                         tags="wave")
        c.create_line(0, mid, w, mid, fill=BORDER)

        # 時間標記
        c.create_text(4, h - 8, text=fmt_time(a), anchor="w",
                      fill=SUBTEXT, font=FONT_SM)
        c.create_text(w - 4, h - 8, text=fmt_time(b), anchor="e",
                      fill=SUBTEXT, font=FONT_SM)
        self._draw_selection()

    def _draw_selection(self):
        """只重畫目前選取（淡藍）；拖曳時不必整張波形重來。"""
        c = self.canvas
        c.delete("sel")
        if self.sel and self.peaks is not None:
            s, e = self.sel
            c.create_rectangle(self._t2x(s), 0, self._t2x(e),
                               c.winfo_height(), fill=self.SEL_FILL,
                               outline=ACCENT, tags="sel")
            c.tag_lower("sel", "wave")

    # ------------------------------------------------------- 滑鼠選取
    def _on_press(self, event):
        if self.peaks is None:
            return
        self._anchor = self._x2t(event.x)
        self.sel = None
        self._draw_selection()

    def _on_drag(self, event):
        if self.peaks is None or self._anchor is None:
            return
        t = self._x2t(event.x)
        a, b = sorted((self._anchor, t))
        if b - a >= 0.05:
            self.sel = (a, b)
            self.start_var.set(fmt_time(a, 2))
            self.end_var.set(fmt_time(b, 2))
            self._draw_selection()

    def _apply_entries(self):
        try:
            a = parse_time(self.start_var.get())
            b = parse_time(self.end_var.get())
        except ValueError:
            messagebox.showwarning(T("ed_bad_time_t"), T("ed_bad_time"),
                                   parent=self)
            return
        a = min(max(0.0, a), self.duration)
        b = min(max(0.0, b), self.duration)
        if b <= a:
            messagebox.showwarning(T("ed_bad_range_t"), T("ed_bad_range"),
                                   parent=self)
            return
        self.sel = (a, b)
        va, vb = self.view
        if b < va or a > vb:        # 選取不在畫面內：把它移到中間
            half = (vb - va) / 2
            self._set_view((a + b) / 2 - half, (a + b) / 2 + half)
        else:
            self._draw_selection()

    # ------------------------------------------------------- 試聽
    def _preview(self):
        if not self.sel:
            messagebox.showinfo(T("ed_no_sel_t"), T("ed_no_sel"), parent=self)
            return
        if shutil.which("ffplay") is None:
            messagebox.showinfo(T("ed_no_ffplay_t"), T("ed_no_ffplay"),
                                parent=self)
            return
        self._stop_preview()
        a, b = self.sel
        self.play_proc = subprocess.Popen(
            ["ffplay", "-hide_banner", "-loglevel", "error", "-nodisp",
             "-autoexit", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}",
             str(self.path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW)

    def _stop_preview(self):
        if self.play_proc is not None and self.play_proc.poll() is None:
            self.play_proc.terminate()
        self.play_proc = None

    # ------------------------------------------------------- 片段清單
    def _add_seg(self):
        if not self.sel:
            messagebox.showinfo(T("ed_no_sel_t"), T("ed_no_sel"), parent=self)
            return
        self.segs.append(self.sel)
        self.segs.sort()
        self.sel = None
        self._refresh_segs()

    def _del_seg(self):
        for i in reversed(self.rem_list.curselection()):
            del self.segs[i]
        self._refresh_segs()

    def _clear_segs(self):
        self.segs.clear()
        self._refresh_segs()

    def _result_len(self) -> float:
        """照目前清單剪完會剩幾秒（重疊的片段只算一次）。"""
        total = sum(e - s for s, e in audio_tool._merge_intervals(self.segs))
        return total if self.mode_var.get() == "keep" else self.duration - total

    def _refresh_segs(self):
        self.rem_list.delete(0, tk.END)
        for i, (a, b) in enumerate(self.segs, 1):
            self.rem_list.insert(
                tk.END, T("ed_item", i, fmt_time(a), fmt_time(b), b - a))
        self.result_lbl.config(
            text=T("ed_result", fmt_time(self._result_len()),
                   fmt_time(self.duration)) if self.segs else "")
        self._render()

    # ------------------------------------------------------- 輸出
    def _export(self):
        # 自動組合時可以不選片段，代表這個檔案不剪
        if not self.segs and self.on_done is None:
            messagebox.showinfo(T("ed_no_seg_t"), T("ed_no_seg"), parent=self)
            return
        if self.segs and self._result_len() < 0.01:
            messagebox.showwarning(T("ed_empty_t"), T("ed_empty"), parent=self)
            return
        if self.app.running:
            # 先擋下來再關視窗，否則排好的清單會跟著視窗一起不見
            messagebox.showinfo(T("msg_busy_t"), T("msg_busy"), parent=self)
            return
        mode = self.app.cut_mode = self.mode_var.get()
        ranges = ",".join(f"{a:.3f}-{b:.3f}" for a, b in self.segs)

        if self.on_done is not None:
            self.on_cancel = None
            self._close()
            self.on_done((mode, ranges) if ranges else None)
            return

        ext = self.path.suffix.lower()
        if ext not in SUPPORTED_OUT_EXTS:
            ext = ".mp3"
        out = unique_path(self.out_dir / f"{self.path.stem}_cut{ext}")
        cmd = [sys.executable, str(AUDIO_TOOL), "cut", str(self.path),
               "-o", str(out), f"--{mode}", ranges]
        self._close()
        self.app._start_cmds([cmd], T("ed_export_title"), self.out_dir)

    def _close(self):
        self._stop_preview()
        self.destroy()
        if self.on_cancel is not None:
            self.on_cancel()


def main():
    if not AUDIO_TOOL.is_file():
        print(f"找不到 {AUDIO_TOOL}")
        sys.exit(1)
    # 高 DPI 螢幕下讓文字清晰
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = TkinterDnD.Tk() if _DND else tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
