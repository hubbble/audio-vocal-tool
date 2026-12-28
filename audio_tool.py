#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
音訊處理工具 (audio_tool)

功能：
  1. vocals  : 把人聲乾淨地分離出來，去除背景雜音與音樂 (使用 Demucs)
  2. trim    : 去除音檔中無聲 / 空白的片段
  3. merge   : 把多個音檔合併成一個，輸出成 MP3
  4. extract : 從影片抽出聲音
  5. convert : 音訊轉檔 (mp3/wav/flac/m4a/ogg/opus)
  6. cut     : 剪輯，把自選的時間片段剪掉，或只保留自選的片段
  7. split   : 把音檔分割成多段（依秒數或等分）
  8. normalize : 音量標準化（LUFS 響度 或 峰值）
  9. speakers  : 分離不同說話人（pyannote 語者分離，需 Hugging Face token）
 10. chain     : 勾選多個功能，自動排好順序一次做完

也提供 pipeline，一次跑完「分離人聲 → 去靜音」整套流程。

用法範例：
  py audio_tool.py vocals  input.mp3 -o out/
  py audio_tool.py trim    input.wav -o clean.mp3
  py audio_tool.py merge   a.mp3 b.mp3 c.wav -o final.mp3
  py audio_tool.py convert input.wav -o output.mp3
  py audio_tool.py split   input.mp3 -o parts/ --seconds 300
  py audio_tool.py pipeline input.mp3 -o vocals_clean.mp3

需求：
  - Python 3.9+
  - 系統需安裝 ffmpeg 並可在 PATH 中執行
  - py -m pip install -r requirements.txt
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path


# 支援的副檔名
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv",
              ".m4v", ".wmv", ".ts", ".mpg", ".mpeg", ".3gp",
              ".mts", ".m2ts", ".vob"}
AUDIO_EXTS = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg",
              ".wma", ".opus", ".aiff", ".alac", ".m4b", ".mka",
              ".amr", ".ac3", ".caf"}
MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS


# --------------------------------------------------------------------------- #
# 共用工具
# --------------------------------------------------------------------------- #
def _check_ffmpeg() -> None:
    """確認系統有 ffmpeg，否則 pydub 無法處理 mp3。"""
    if shutil.which("ffmpeg") is None:
        sys.exit(
            "錯誤：找不到 ffmpeg。\n"
            "請先安裝 ffmpeg 並加入系統 PATH。\n"
            "Windows 可用：winget install Gyan.FFmpeg"
        )


def _import_pydub():
    try:
        from pydub import AudioSegment  # noqa
        from pydub.silence import detect_nonsilent  # noqa
        return AudioSegment, detect_nonsilent
    except ImportError:
        sys.exit("錯誤：缺少 pydub。請執行：py -m pip install pydub")


def _load_audio(path):
    """用 pydub 解碼；讀不了的檔案只回報原因，不要噴出整串 traceback。"""
    AudioSegment, _ = _import_pydub()
    try:
        return AudioSegment.from_file(path)
    except Exception as e:
        lines = [ln for ln in str(e).splitlines() if ln.strip()]
        sys.exit(f"錯誤：無法讀取 {Path(path).name}，檔案可能損毀或不含聲音。"
                 f"（{lines[-1].strip() if lines else type(e).__name__}）")


def _info(msg: str) -> None:
    print(f"[audio_tool] {msg}", flush=True)


# 從 GUI 用 pythonw.exe 啟動時，sys.executable 會是 pythonw.exe，
# 而「pythonw -m demucs」會卡死（無 console / stdin handle 無效）。
# 因此啟動子程序一律改用 console 版 python.exe。
def _python_exe() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        cand = exe.with_name("python.exe")
        if cand.exists():
            return str(cand)
    return sys.executable


# Windows 下避免每個子程序彈出黑窗
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _vorbis_quality(bitrate: str) -> str:
    """
    位元率 → libvorbis 的 VBR 品質值（數字是立體聲 44.1kHz 的約略對應）。

    不用 -b:a：單聲道或低取樣率配 320k 會超出 Vorbis 的範圍，直接編碼失敗。
    """
    m = re.match(r"\d+", bitrate)
    kbps = int(m.group()) if m else 320
    for limit, q in ((320, 9), (256, 8), (224, 7), (192, 6), (160, 5), (128, 4)):
        if kbps >= limit:
            return str(q)
    return "3"


def _is_hires(path) -> bool:
    """來源是否為超過 16-bit 的無損音訊（輸出 WAV 時才值得保留 24-bit）。"""
    if shutil.which("ffprobe") is None:
        return False
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0",
         "-show_entries", "stream=codec_name,sample_fmt",
         "-of", "default=nw=1", str(path)],
        capture_output=True, text=True, creationflags=_NO_WINDOW)
    info = dict(ln.split("=", 1) for ln in r.stdout.splitlines() if "=" in ln)
    codec = info.get("codec_name", "")
    if not (codec.startswith("pcm_") or codec in ("flac", "alac")):
        return False
    return info.get("sample_fmt", "") not in ("u8", "u8p", "s16", "s16p", "")


# 各輸出格式對應的 ffmpeg 編碼參數（bitrate 只對有損格式有意義）
def _codec_args(ext: str, bitrate: str = "320k", src=None) -> list[str] | None:
    """src 給來源檔時，24-bit 以上的無損來源輸出 WAV 會維持 24-bit。"""
    table = {
        ".mp3":  ["-c:a", "libmp3lame", "-b:a", bitrate],
        ".wav":  ["-c:a", "pcm_s16le"],
        ".flac": ["-c:a", "flac"],
        ".m4a":  ["-c:a", "aac", "-b:a", bitrate],
        ".aac":  ["-c:a", "aac", "-b:a", bitrate],
        ".ogg":  ["-c:a", "libvorbis", "-q:a", _vorbis_quality(bitrate)],
        ".opus": ["-c:a", "libopus", "-b:a", "128k"],
        ".aiff": ["-c:a", "pcm_s16be"],
    }
    if ext == ".wav" and src is not None and _is_hires(src):
        return ["-c:a", "pcm_s24le"]
    return table.get(ext)


SUPPORTED_OUT_EXTS = (".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus")


def _reject_same_file(in_path: Path, out_path: Path) -> None:
    """ffmpeg 不能邊讀邊寫同一個檔案，先擋下來並講清楚原因。"""
    if out_path.exists() and os.path.samefile(in_path, out_path):
        sys.exit(f"錯誤：輸出檔和輸入檔是同一個檔案（{in_path.name}），"
                 "請換輸出資料夾或檔名。")


def _media_duration(path) -> float:
    """用 ffprobe 取得媒體長度（秒），失敗回傳 0。"""
    if shutil.which("ffprobe") is None:
        return 0.0
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, creationflags=_NO_WINDOW)
    try:
        return float(r.stdout.strip())
    except (ValueError, AttributeError):
        return 0.0


def _parse_time(s: str) -> float:
    """把 '90'、'1:30'、'0:01:30.5' 這類時間字串轉成秒數。"""
    s = s.strip()
    try:
        parts = [float(p) for p in s.split(":")]
    except ValueError:
        sys.exit(f"錯誤：看不懂的時間格式 {s!r}（可用 90、1:30、0:01:30.5）")
    if not 1 <= len(parts) <= 3:
        sys.exit(f"錯誤：看不懂的時間格式 {s!r}")
    sec = 0.0
    for p in parts:
        sec = sec * 60 + p
    return sec


def _parse_ranges(specs: list[str], total_ms: int) -> list[list[int]]:
    """把 '1:00-2:30' 之類的片段字串解析成毫秒區間，排序並合併重疊。"""
    ranges = []
    for spec in specs:
        for part in spec.split(","):
            part = part.strip()
            if not part:
                continue
            if "-" not in part:
                sys.exit(f"錯誤：片段格式應為 開始-結束（例如 1:00-2:30），"
                         f"收到 {part!r}")
            a, b = part.split("-", 1)
            s = int(_parse_time(a) * 1000)
            e = int(_parse_time(b) * 1000)
            if e <= s:
                sys.exit(f"錯誤：{part} 的結束時間必須大於開始時間。")
            s, e = max(0, s), min(e, total_ms)
            if e > s:
                ranges.append([s, e])
    ranges.sort()
    merged = []
    for s, e in ranges:
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return merged


# --------------------------------------------------------------------------- #
# 進度回報
# --------------------------------------------------------------------------- #
# 終端機：用 \r 原地更新一行。
# 被 GUI 以管線讀取：輸出「[progress] 45 標籤」整行，GUI 依內容辨識後更新進度條
# （管線是文字模式，\r 會被轉成換行，所以不能靠 \r 區分進度與一般訊息）。
PROGRESS_TAG = "[progress]"
_progress_last = None
_progress_span = (0.0, 100.0)      # 目前這個步驟對應到整體進度的哪一段


@contextmanager
def _stage(lo: float, hi: float):
    """區塊內回報的 0~100 進度，換算成外層進度的 lo~hi（可以巢狀）。"""
    global _progress_span
    old = _progress_span
    a, b = old
    _progress_span = (a + (b - a) * lo / 100, a + (b - a) * hi / 100)
    try:
        yield
    finally:
        _progress_span = old


def _is_tty() -> bool:
    try:
        return sys.stdout is not None and sys.stdout.isatty()
    except Exception:
        return False


def _progress(pct: float, label: str = "") -> None:
    """回報 0~100 的進度；數值沒變就不重複輸出。"""
    global _progress_last
    a, b = _progress_span
    pct = int(a + (b - a) * max(0.0, min(100.0, pct)) / 100 + 1e-6)
    if (pct, label) == _progress_last:
        return
    _progress_last = (pct, label)
    if _is_tty():
        print(f"\r{label + ' ' if label else ''}{pct:3d}%", end="", flush=True)
    else:
        print(f"{PROGRESS_TAG} {pct} {label}".rstrip(), flush=True)


def _progress_end() -> None:
    """一段進度結束：終端機補換行，並重設去重狀態。"""
    global _progress_last
    if _progress_last is not None and _is_tty():
        print(flush=True)
    _progress_last = None


def _run_ffmpeg(args: list[str], duration: float = 0.0, label: str = "",
                lo: float = 0.0, hi: float = 100.0,
                capture_stderr: bool = False) -> tuple[int, str]:
    """
    執行 ffmpeg 並回報進度。

    args     : 接在 ffmpeg 後面的參數
    duration : 輸入長度（秒），用來把 ffmpeg 回報的時間換算成百分比；0 = 不顯示
    lo / hi  : 這次執行對應到整體進度的哪一段（兩段式處理用）
    回傳 (returncode, stderr 文字)；沒有 capture_stderr 時 stderr 直接顯示。
    """
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-progress", "pipe:1"] + args
    proc = subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE if capture_stderr else None,
        text=True, encoding="utf-8", errors="replace",
        creationflags=_NO_WINDOW)

    # stderr 要同時讀走，否則內容一多（長篇 metadata）會塞滿管線、兩邊互等
    err_parts: list[str] = []
    reader = None
    if capture_stderr:
        reader = threading.Thread(
            target=lambda: err_parts.append(proc.stderr.read()), daemon=True)
        reader.start()

    for line in proc.stdout:
        key, _, val = line.strip().partition("=")
        # out_time_us / out_time_ms 兩個都是微秒（ffmpeg 的歷史包袱）
        if duration > 0 and key in ("out_time_us", "out_time_ms"):
            try:
                sec = int(val) / 1_000_000
            except ValueError:      # 剛開始會是 N/A
                continue
            frac = min(1.0, max(0.0, sec / duration))
            _progress(lo + (hi - lo) * frac, label)
    proc.wait()
    if reader is not None:
        reader.join()
    return proc.returncode, "".join(err_parts)


def _concat_slices(audio, ranges):
    """
    把 audio 的多個 [start_ms, end_ms) 片段依序接起來。

    一次 join 完成；用 `result += audio[s:e]` 逐段累加的話，每次都會把
    已累積的資料整份複製一遍，片段一多就變得非常慢。
    """
    return audio._spawn(b"".join(audio[s:e].raw_data for s, e in ranges))


def _export_audio(seg, out_path: Path, bitrate: str = "320k",
                  lo: float = 0.0, hi: float = 100.0) -> None:
    """
    把 pydub 音訊輸出成檔案，格式由副檔名決定。

    編碼通常是最花時間的一步，所以不用 seg.export()（沒有進度），改成自己
    寫暫存 WAV 再交給 ffmpeg；lo / hi 是這一步在整體進度中的區段。
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ext = out_path.suffix.lower()
    if ext == ".wav":
        seg.export(out_path, format="wav").close()
        _progress(hi, "輸出")
        _progress_end()
        return
    codec = _codec_args(ext or ".mp3", bitrate)
    if codec is None:
        sys.exit(f"錯誤：不支援的輸出格式 {ext}，"
                 f"支援：{' '.join(SUPPORTED_OUT_EXTS)}")
    muxer = [] if ext else ["-f", "mp3"]
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "audio.wav"
        seg.export(wav, format="wav").close()
        rc, _ = _run_ffmpeg(
            ["-y", "-loglevel", "error", "-i", str(wav)] + codec + muxer
            + [str(out_path)],
            duration=len(seg) / 1000.0, label="輸出", lo=lo, hi=hi)
    _progress_end()
    if rc != 0:
        sys.exit("錯誤：ffmpeg 輸出失敗。")


def detect_device(prefer: str = "auto") -> str:
    """
    決定 Demucs 要用的運算裝置。

    prefer = "auto" : 有可用 GPU 就用 GPU，否則 CPU
    prefer = "cuda" : 強制 GPU（AMD ROCm on Windows 也是透過 torch.cuda 介面）
    prefer = "cpu"  : 強制 CPU

    回傳給 Demucs -d 用的字串："cuda" 或 "cpu"。
    """
    if prefer == "cpu":
        return "cpu"

    try:
        import torch
    except ImportError:
        if prefer == "cuda":
            sys.exit("錯誤：指定了 --device cuda 但找不到 torch，請先安裝 PyTorch。")
        return "cpu"

    # ROCm 版 PyTorch（AMD GPU on Windows）同樣用 torch.cuda 介面回報可用性
    if torch.cuda.is_available():
        try:
            name = torch.cuda.get_device_name(0)
        except Exception:
            name = "GPU"
        _info(f"使用 GPU 加速：{name}")
        return "cuda"

    if prefer == "cuda":
        sys.exit(
            "錯誤：指定了 --device cuda，但 torch.cuda.is_available() 為 False。\n"
            "AMD 顯卡請確認已安裝 ROCm 版 PyTorch（見 setup_amd_gpu.ps1 / README）。"
        )
    _info("找不到可用 GPU，改用 CPU（速度較慢）。")
    return "cpu"


# --------------------------------------------------------------------------- #
# 功能 1：人聲分離（去背景雜音 / 音樂）
# --------------------------------------------------------------------------- #
# Demucs 的 tqdm 進度列，例如 " 95%|████▌   | 1117.35/1175.85 [00:39<00:01]"
_TQDM_RE = re.compile(r"(\d{1,3})(?:\.\d+)?%\|")


def _run_demucs(cmd: list[str]) -> int:
    """
    執行 Demucs 子程序。

    終端機：直接讓它畫自己的進度條。
    被 GUI 讀取時：把 tqdm 進度列轉成本工具的進度回報，人聲分離只是整個流程
    的其中一步時，百分比才能換算成整體進度。
    """
    if _is_tty():
        return subprocess.run(cmd, stdin=subprocess.DEVNULL,
                              creationflags=_NO_WINDOW).returncode
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    with subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8",
            errors="replace", env=env, creationflags=_NO_WINDOW) as proc:
        # 文字模式下 tqdm 用的 \r 也算換行，進度列會一行一行進來
        for line in proc.stdout:
            line = line.strip()
            m = _TQDM_RE.search(line)
            if m:
                _progress(int(m.group(1)), line.rsplit("|", 1)[-1].strip())
            elif line:
                print(line, flush=True)
    _progress_end()
    return proc.returncode


def separate_vocals(
    input_path: str,
    output_dir: str,
    model: str = "htdemucs",
    mp3: bool = True,
    device: str = "auto",
    name: str = "",
) -> str:
    """
    使用 Demucs 把人聲從背景音樂 / 雜音中分離出來。

    name 是結果子資料夾的名稱，留空 = 輸入檔名。
    回傳分離後「人聲」檔案的路徑。
    """
    in_path = Path(input_path)
    if not in_path.is_file():
        sys.exit(f"錯誤：找不到輸入檔 {in_path}")

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 確認 demucs 可用
    try:
        import demucs  # noqa
    except ImportError:
        sys.exit("錯誤：缺少 demucs。請執行：py -m pip install demucs")

    # 裝置由子程序自己判斷（見 _demucs_entry）：在這裡判斷的話得先載入一次
    # torch，子程序又要再載入一次，每個檔案白等一兩秒。
    _info(f"開始用 Demucs ({model}, device={device}) 分離人聲，"
          f"第一次會自動下載模型，請稍候…")

    # 不直接跑「python -m demucs」，而是透過本檔的隱藏入口 _demucs：
    # torchaudio 2.9 存 WAV/FLAC 會走 torchcodec，與本機 ffmpeg 8 不相容，
    # 入口會把 Demucs 的存檔函式換成純標準庫的 WAV 寫入（見 _demucs_entry），
    # 這樣 --wav 才是真正無損，而不是「先存 MP3 再解回 WAV」。
    # --two-stems=vocals 只輸出「人聲」與「其餘」兩軌
    fmt_args = (["--mp3", "--mp3-bitrate", "320"] if mp3 else ["--int24"])
    name = name or in_path.stem
    # Demucs 會對樣板做 str.format，檔名本身的大括號要跳脫
    template = name.replace("{", "{{").replace("}", "}}") + "/{stem}.{ext}"
    cmd = [
        _python_exe(), str(Path(__file__).resolve()), "_demucs",
        "-n", model,
        "--two-stems", "vocals",
        "-d", device,
        "--filename", template,
        *fmt_args,
        "-o", str(out_dir),
        str(in_path),
    ]

    if _run_demucs(cmd) != 0:
        sys.exit("錯誤：Demucs 執行失敗，請檢查上方訊息。")

    # Demucs 輸出路徑：<out_dir>/<model>/<檔名>/vocals.<mp3|wav>
    ext = "mp3" if mp3 else "wav"
    stem_dir = out_dir / model / name
    vocals_file = stem_dir / f"vocals.{ext}"
    if not vocals_file.is_file():
        sys.exit(f"錯誤：找不到分離後的人聲檔，預期位置 {vocals_file}")

    _info(f"完成！人聲檔：{vocals_file}")
    _info(f"伴奏 / 背景檔同目錄 no_vocals.{ext}")
    return str(vocals_file)


def _save_wav_stdlib(wav, path, samplerate, clip="rescale",
                     bits_per_sample=16, **_ignored) -> None:
    """用標準庫 wave 把 Demucs 的輸出張量寫成 16/24-bit PCM WAV。"""
    import wave

    import torch
    from demucs.audio import prevent_clip

    wav = prevent_clip(wav, mode=clip).detach().cpu().clamp(-1, 1)
    frames = wav.transpose(0, 1).contiguous()          # (取樣點, 聲道) 交錯排列
    if bits_per_sample == 24:
        import numpy as np
        # 用 float64 算（float32 的精度不夠表示 24-bit 整數），
        # 轉成小端 int32 後每個取樣只留低位的 3 個位元組。
        i32 = (frames.double() * (2 ** 23 - 1)).round().to(torch.int32)
        i32 = i32.numpy().astype("<i4")
        data = i32.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()
        width = 3
    else:
        i16 = (frames * (2 ** 15 - 1)).round().to(torch.int16)
        data, width = i16.numpy().astype("<i2").tobytes(), 2

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(wav.shape[0])
        w.setsampwidth(width)
        w.setframerate(samplerate)
        w.writeframes(data)


def _demucs_entry(argv: list[str]) -> None:
    """
    隱藏入口：`audio_tool.py _demucs <demucs 參數…>`。

    等同 `python -m demucs`，但 WAV 改用 _save_wav_stdlib 存檔，
    繞過 torchaudio.save（在本環境會因 torchcodec 失敗）。MP3 維持 Demucs 原本的
    lameenc 路徑。
    """
    argv = list(argv)
    if "-d" in argv:
        i = argv.index("-d") + 1
        argv[i] = detect_device(argv[i])

    import demucs.separate as sep

    original = sep.save_audio

    def save_audio(wav, path, samplerate, **kwargs):
        if str(path).lower().endswith(".wav") and not kwargs.get("as_float"):
            _save_wav_stdlib(wav, path, samplerate, **kwargs)
        else:
            original(wav, path, samplerate, **kwargs)

    # separate.py 是用 `from .audio import save_audio` 匯入，要換它自己的那個名字
    sep.save_audio = save_audio
    sep.main(argv)


# --------------------------------------------------------------------------- #
# 功能 2：去除無聲 / 空白片段
# --------------------------------------------------------------------------- #
def _detect_nonsilent(audio, min_silence_len: int, silence_thresh: float,
                      seek_step: int = 10) -> list[list[int]]:
    """
    pydub.silence.detect_nonsilent 的 numpy 版，判定規則與結果相同，快數倍。

    pydub 每移動一格就重算整個視窗的 RMS；這裡先把所有視窗邊界之間的能量
    加總好，再用累積和相減得到每個視窗的 RMS。沒有 numpy 時退回 pydub。
    """
    try:
        import numpy as np
    except ImportError:
        np = None
    dtype = {2: "<i2", 4: "<i4"}.get(audio.sample_width)
    total_ms = len(audio)
    if np is None or dtype is None or total_ms < min_silence_len:
        _, detect_nonsilent = _import_pydub()
        return detect_nonsilent(audio, min_silence_len=min_silence_len,
                                silence_thresh=silence_thresh,
                                seek_step=seek_step)

    last = total_ms - min_silence_len
    starts = np.arange(0, last + 1, seek_step)
    if last % seek_step:
        starts = np.append(starts, last)

    samples = np.frombuffer(audio.raw_data, dtype=dtype)
    ch = audio.channels
    per_ms = audio.frame_rate / 1000.0
    n_frames = len(samples) // ch
    begin = (starts * per_ms).astype(np.int64)
    end = ((starts + min_silence_len) * per_ms).astype(np.int64)

    # 視窗邊界（影格）→ 從頭到該處的能量；一次只展開一小塊，長檔也不吃記憶體
    edges = np.unique(np.minimum(np.concatenate([[0], begin, end]), n_frames))
    energy = np.zeros(len(edges))
    chunk = 2000
    for i in range(0, len(edges) - 1, chunk):
        part = edges[i:i + chunk + 1]
        block = samples[part[0] * ch:part[-1] * ch].astype(np.float64)
        block *= block
        energy[i + 1:i + len(part)] = np.add.reduceat(
            block, (part[:-1] - part[0]) * ch)
    energy = np.cumsum(energy)

    def upto(frames):
        return energy[np.searchsorted(edges, np.minimum(frames, n_frames))]

    rms = np.floor(np.sqrt((upto(end) - upto(begin)) / ((end - begin) * ch)))
    limit = 10 ** (silence_thresh / 20) * audio.max_possible_amplitude
    silent = _merge_intervals(
        (s, s + min_silence_len) for s in starts[rms <= limit].tolist())
    keep, pos = [], 0
    for s, e in silent:
        if s > pos:
            keep.append([pos, s])
        pos = e
    if pos < total_ms:
        keep.append([pos, total_ms])
    return keep


def trim_silence(
    input_path: str,
    output_path: str,
    silence_thresh: int = -40,
    min_silence_len: int = 500,
    keep_padding: int = 100,
) -> str:
    """
    去除音檔中的靜音片段，只保留有聲音的部分。

    參數：
      silence_thresh : 低於這個音量(dBFS)視為靜音，越小越嚴格 (預設 -40)
      min_silence_len: 連續靜音超過幾毫秒才會被移除 (預設 500ms)
      keep_padding   : 每段有聲片段前後各保留多少毫秒，避免切太死 (預設 100ms)
    """
    _check_ffmpeg()

    in_path = Path(input_path)
    if not in_path.is_file():
        sys.exit(f"錯誤：找不到輸入檔 {in_path}")

    _info(f"讀取 {in_path} …")
    audio = _load_audio(in_path)

    _progress(15, "偵測靜音")

    _info("偵測有聲片段…")
    # 10ms 一步，邊界誤差遠小於 keep_padding
    nonsilent = _detect_nonsilent(audio, min_silence_len, silence_thresh)
    _progress(25, "輸出")

    if not nonsilent:
        sys.exit("警告：整段都被判定為靜音，請調低 --silence-thresh (例如 -50)。")

    # 每段前後加 padding；padding 大到相鄰片段互相重疊時要先合併，
    # 否則重疊的部分會被輸出兩次。
    total_ms = len(audio)
    keep = _merge_intervals(
        (max(0, start - keep_padding), min(total_ms, end + keep_padding))
        for start, end in nonsilent)
    result = _concat_slices(audio, keep)

    removed = (total_ms - len(result)) / 1000.0
    _info(f"原長 {total_ms/1000:.1f}s → 去靜音後 {len(result)/1000:.1f}s "
          f"(移除約 {removed:.1f}s)")

    out_path = Path(output_path)
    _export_audio(result, out_path, lo=25)

    _info(f"完成！輸出：{out_path}")
    return str(out_path)


# --------------------------------------------------------------------------- #
# 功能 3：合併多個音檔 → MP3
# --------------------------------------------------------------------------- #
def merge_audio(
    input_paths: list[str],
    output_path: str,
    crossfade: int = 0,
    bitrate: str = "320k",
) -> str:
    """
    依序把多個音檔串接成一個，格式由輸出副檔名決定（預設 MP3）。

    參數：
      crossfade : 相鄰兩段交叉淡入淡出的毫秒數 (預設 0 = 直接接)
    """
    _check_ffmpeg()

    if len(input_paths) < 1:
        sys.exit("錯誤：至少要提供一個輸入檔。")

    combined = None
    for i, p in enumerate(input_paths):
        path = Path(p)
        if not path.is_file():
            sys.exit(f"錯誤：找不到輸入檔 {path}")
        _info(f"加入 {path} …")
        _progress(40 * i / len(input_paths), "讀取")
        seg = _load_audio(path)
        if combined is None:
            combined = seg
        else:
            # crossfade 不能比任一段還長，否則 pydub 會直接丟例外
            cf = min(crossfade, len(combined), len(seg))
            combined = combined.append(seg, crossfade=cf)

    out_path = Path(output_path)
    if out_path.is_dir():
        # -o 給的是資料夾：把檔案放進去，而不是在旁邊生出「資料夾名.mp3」
        out_path = out_path / "merged.mp3"
    elif out_path.suffix.lower() not in SUPPORTED_OUT_EXTS:
        out_path = out_path.with_suffix(".mp3")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    _info(f"輸出：{out_path} …")
    _export_audio(combined, out_path, bitrate, lo=40)

    _info(f"完成！總長 {len(combined)/1000:.1f}s → {out_path}")
    return str(out_path)


# --------------------------------------------------------------------------- #
# 功能 4：音訊轉檔（也可從影片抽出聲音）
# --------------------------------------------------------------------------- #
def convert_audio(
    input_path: str,
    output_path: str,
    bitrate: str = "320k",
) -> str:
    """
    把任何音檔 / 影片轉成指定的音訊格式，格式由 output_path 副檔名決定。

    支援輸出：mp3 / wav / flac / m4a / aac / ogg / opus
    """
    _check_ffmpeg()
    in_path = Path(input_path)
    if not in_path.is_file():
        sys.exit(f"錯誤：找不到輸入檔 {in_path}")

    out_path = Path(output_path)
    ext = out_path.suffix.lower()
    codec = _codec_args(ext, bitrate, src=in_path)
    if codec is None:
        sys.exit(f"錯誤：不支援的輸出格式 {ext or '(無副檔名)'}，"
                 f"支援：{' '.join(SUPPORTED_OUT_EXTS)}")
    _reject_same_file(in_path, out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    _info(f"轉檔 {in_path.name} → {out_path.name} …")
    rc, _ = _run_ffmpeg(
        ["-y", "-loglevel", "error", "-i", str(in_path), "-vn"]
        + codec + [str(out_path)],
        duration=_media_duration(in_path))
    _progress_end()
    if rc != 0:
        sys.exit("錯誤：ffmpeg 轉檔失敗。")

    _info(f"完成！輸出：{out_path}")
    return str(out_path)


def extract_audio(
    input_path: str,
    output_path: str,
    bitrate: str = "320k",
) -> str:
    """從影片（mp4 / mkv / mov…）抽出聲音；副檔名不支援時改輸出 mp3。"""
    out_path = Path(output_path)
    if out_path.suffix.lower() not in SUPPORTED_OUT_EXTS:
        out_path = out_path.with_suffix(".mp3")
    return convert_audio(input_path, str(out_path), bitrate=bitrate)


# --------------------------------------------------------------------------- #
# 功能 5：剪輯（移除或只保留自選片段）
# --------------------------------------------------------------------------- #
def cut_audio(
    input_path: str,
    output_path: str,
    remove: list[str] | None = None,
    keep: list[str] | None = None,
) -> str:
    """
    剪輯：把 remove 的片段剪掉，或只保留 keep 的片段（兩者擇一），
    剩下的部分依時間順序接起來輸出。

    片段是字串清單，例如 ["0:30-1:00", "2:10-2:45.5"]，
    時間可用 秒 / 分:秒 / 時:分:秒。重疊的片段會自動合併。
    """
    if bool(remove) == bool(keep):
        sys.exit("錯誤：--remove 和 --keep 要指定其中一種，例如 --keep 1:00-2:30")

    _check_ffmpeg()

    in_path = Path(input_path)
    if not in_path.is_file():
        sys.exit(f"錯誤：找不到輸入檔 {in_path}")

    _info(f"讀取 {in_path} …")
    audio = _load_audio(in_path)
    total_ms = len(audio)

    merged = _parse_ranges(remove or keep, total_ms)
    if not merged:
        sys.exit("錯誤：指定的片段都不在音檔範圍內"
                 f"（總長 {total_ms / 1000:.1f} 秒）。")

    if keep:
        kept = merged
    else:
        kept = _subtract_intervals([(0, total_ms)], merged)
    if not kept:
        sys.exit("錯誤：全部片段都被剪掉了，沒有東西可輸出。")
    result = _concat_slices(audio, kept)

    removed_s = (total_ms - len(result)) / 1000.0
    what = (f"保留 {len(merged)} 段" if keep
            else f"剪掉 {len(merged)} 段共 {removed_s:.1f}s")
    _info(f"原長 {total_ms/1000:.1f}s，{what} "
          f"→ 剩 {len(result)/1000:.1f}s")

    _progress(20, "輸出")
    out_path = Path(output_path)
    _export_audio(result, out_path, lo=20)
    _info(f"完成！輸出：{out_path}")
    return str(out_path)


# --------------------------------------------------------------------------- #
# 功能 6：分割音檔
# --------------------------------------------------------------------------- #
def split_audio(
    input_path: str,
    output_dir: str,
    seconds: float = 0,
    parts: int = 0,
    fmt: str = "",
    bitrate: str = "320k",
    name: str = "",
) -> list[str]:
    """
    把音檔切成多段，輸出到資料夾（檔名為 原檔名_000、_001…）。

    參數：
      seconds : 每段長度（秒）
      parts   : 或改成「等分成幾段」（需要 ffprobe 取得總長）
      fmt     : 輸出格式（如 "mp3"），留空 = 與原檔相同
      name    : 輸出檔名前綴，留空 = 原檔名
    """
    _check_ffmpeg()
    in_path = Path(input_path)
    if not in_path.is_file():
        sys.exit(f"錯誤：找不到輸入檔 {in_path}")
    if seconds <= 0 and parts <= 0:
        sys.exit("錯誤：--seconds 或 --parts 至少要指定一個。")

    duration = _media_duration(in_path)
    if parts > 0:
        if duration <= 0:
            sys.exit("錯誤：無法取得音檔長度（需要 ffprobe），請改用 --seconds。")
    else:
        # 總長剛好（或幾乎）是每段長度的整數倍時，等同於等分
        n = round(duration / seconds)
        if n >= 1 and abs(duration - n * seconds) < 0.1:
            parts = n
    if parts > 0:
        # 加一點餘裕，避免編碼與浮點誤差在最後多切出幾毫秒的碎片
        seconds = duration / parts + 0.05

    src_ext = in_path.suffix.lower()
    ext = "." + fmt.lstrip(".").lower() if fmt else (
        src_ext if src_ext in SUPPORTED_OUT_EXTS else ".mp3")
    codec = _codec_args(ext, bitrate, src=in_path)
    if codec is None:
        sys.exit(f"錯誤：不支援的輸出格式 {ext}，支援：{' '.join(SUPPORTED_OUT_EXTS)}")

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    # 這是 ffmpeg 的檔名樣板，路徑本身的 % 要寫成 %%
    prefix = f"{out_dir / (name or in_path.stem)}_"
    pattern = prefix.replace("%", "%%") + f"%03d{ext}"

    # 格式不變的話直接串流複製，不重新編碼（快很多、無損）
    if ext == src_ext:
        codec = ["-c:a", "copy"]

    _info(f"分割 {in_path.name}（每段 {seconds:.0f} 秒）…")
    with tempfile.TemporaryDirectory() as tmp:
        # 由 ffmpeg 列出這次產生的檔案；用萬用字元去找會混進上次留下的段落
        seg_list = Path(tmp) / "segments.txt"
        rc, _ = _run_ffmpeg(
            ["-y", "-loglevel", "error", "-i", str(in_path), "-vn"] + codec
            + ["-f", "segment", "-segment_time", f"{seconds:g}",
               "-segment_list", str(seg_list), "-segment_list_type", "flat",
               "-reset_timestamps", "1", pattern],
            duration=duration)
        _progress_end()
        if rc != 0:
            sys.exit("錯誤：ffmpeg 分割失敗。")
        outputs = [str(out_dir / Path(ln).name) for ln in
                   seg_list.read_text(encoding="utf-8").splitlines() if ln]
    _info(f"完成！共 {len(outputs)} 段，輸出在 {out_dir}")
    return outputs


# --------------------------------------------------------------------------- #
# 功能 7：音量標準化
# --------------------------------------------------------------------------- #
def _media_sample_rate(path) -> int:
    """用 ffprobe 取得取樣率，失敗回傳 44100。"""
    if shutil.which("ffprobe") is None:
        return 44100
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0",
         "-show_entries", "stream=sample_rate", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, creationflags=_NO_WINDOW)
    try:
        return int(r.stdout.strip())
    except (ValueError, AttributeError):
        return 44100


def normalize_audio(
    input_path: str,
    output_path: str,
    mode: str = "lufs",
    lufs: float = -16.0,
    tp: float = -1.5,
    peak_dbfs: float = -1.0,
    bitrate: str = "320k",
) -> str:
    """
    音量標準化。

    mode = "lufs"：EBU R128 響度標準化（兩段式 loudnorm，較精準），
                   lufs 是目標響度（串流平台常用 -14，podcast -16，廣播 -23），
                   tp 是真峰值上限 dBTP。
    mode = "peak"：簡單峰值標準化，把最大音量拉到 peak_dbfs（快，不改動態）。
    """
    _check_ffmpeg()
    in_path = Path(input_path)
    if not in_path.is_file():
        sys.exit(f"錯誤：找不到輸入檔 {in_path}")

    out_path = Path(output_path)
    ext = out_path.suffix.lower()
    codec = _codec_args(ext, bitrate, src=in_path)
    if codec is None:
        sys.exit(f"錯誤：不支援的輸出格式 {ext or '(無副檔名)'}，"
                 f"支援：{' '.join(SUPPORTED_OUT_EXTS)}")
    _reject_same_file(in_path, out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # --- 峰值模式：pydub 直接加增益 ---
    if mode == "peak":
        audio = _load_audio(in_path)
        peak = audio.max_dBFS
        if peak == float("-inf"):
            sys.exit("錯誤：整段都是靜音，無法做峰值標準化。")
        gain = peak_dbfs - peak
        _info(f"峰值 {peak:.1f} dBFS → 目標 {peak_dbfs:.1f} dBFS"
              f"（增益 {gain:+.1f} dB）")
        _export_audio(audio.apply_gain(gain), out_path, bitrate)
        _info(f"完成！輸出：{out_path}")
        return str(out_path)

    # --- LUFS 模式：ffmpeg loudnorm 兩段式 ---
    base_filter = f"loudnorm=I={lufs}:TP={tp}:LRA=11"
    duration = _media_duration(in_path)
    _info(f"第 1 步：量測響度（目標 {lufs} LUFS）…")
    # 兩段各佔進度條的一半
    measure_rc, measure_err = _run_ffmpeg(
        ["-i", str(in_path), "-vn",
         "-af", base_filter + ":print_format=json", "-f", "null", "-"],
        duration=duration, lo=0, hi=50, capture_stderr=True)

    filter_str = base_filter
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", measure_err, re.S)
    if measure_rc == 0 and m:
        try:
            stats = json.loads(m.group(0))
            _info(f"量測結果：{stats['input_i']} LUFS，"
                  f"真峰值 {stats['input_tp']} dBTP")
            filter_str = (
                base_filter
                + f":measured_I={stats['input_i']}"
                + f":measured_TP={stats['input_tp']}"
                + f":measured_LRA={stats['input_lra']}"
                + f":measured_thresh={stats['input_thresh']}"
                + f":offset={stats['target_offset']}"
                + ":linear=true"
            )
        except (json.JSONDecodeError, KeyError):
            _info("量測結果解析失敗，改用單段式 loudnorm。")
    else:
        _info("量測失敗，改用單段式 loudnorm。")

    # loudnorm 內部會升到 192kHz，輸出時降回原取樣率
    # （Opus 只接受 48kHz 體系的取樣率，一律用 48000）
    sr = 48000 if ext == ".opus" else _media_sample_rate(in_path)
    _info("第 2 步：套用標準化並輸出…")
    rc, _ = _run_ffmpeg(
        ["-y", "-loglevel", "error", "-i", str(in_path), "-vn",
         "-af", filter_str, "-ar", str(sr)] + codec + [str(out_path)],
        duration=duration, lo=50, hi=100)
    _progress_end()
    if rc != 0:
        sys.exit("錯誤：ffmpeg 標準化失敗。")

    _info(f"完成！輸出：{out_path}")
    return str(out_path)


# --------------------------------------------------------------------------- #
# 功能 8：分離不同說話人（語者分離）
# --------------------------------------------------------------------------- #
_DIAR_MODEL = "pyannote/speaker-diarization-community-1"

_HF_HELP = (
    "分離說話人需要 Hugging Face token（免費）：\n"
    "  1. 到 https://huggingface.co 註冊帳號\n"
    "  2. 到下面模型頁按「Agree and access repository」接受條款：\n"
    f"       https://huggingface.co/{_DIAR_MODEL}\n"
    "  3. 到 https://huggingface.co/settings/tokens 建立 Read token\n"
    "  4. 把 token 存成本專案資料夾裡的 .hf_token 檔（純文字一行），\n"
    "     或設定環境變數 HF_TOKEN，或用 --token 參數傳入。"
)


def _hf_token(explicit: str = "") -> str:
    """依序找 HF token：--token 參數 > 環境變數 > .hf_token 檔。"""
    if explicit:
        return explicit
    for var in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"):
        if os.environ.get(var):
            return os.environ[var]
    f = Path(__file__).resolve().parent / ".hf_token"
    if f.is_file():
        return f.read_text(encoding="utf-8").strip()
    return ""


def _subtract_intervals(base, cuts):
    """從 base 區間清單中扣掉 cuts 區間（毫秒整數），回傳剩餘片段。"""
    out = []
    for s, e in base:
        pieces = [(s, e)]
        for cs, ce in cuts:
            nxt = []
            for ps, pe in pieces:
                if ce <= ps or cs >= pe:
                    nxt.append((ps, pe))
                    continue
                if cs > ps:
                    nxt.append((ps, cs))
                if ce < pe:
                    nxt.append((ce, pe))
            pieces = nxt
        out.extend(pieces)
    return out


def _merge_intervals(ivs):
    """合併重疊的 (start, end) 區間清單。"""
    merged = []
    for s, e in sorted(ivs):
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return [(s, e) for s, e in merged]


def separate_speakers(
    input_path: str,
    output_dir: str,
    num_speakers: int = 2,
    device: str = "auto",
    token: str = "",
    keep_overlap: bool = False,
    min_segment: int = 200,
    bitrate: str = "320k",
    name: str = "",
    fmt: str = "",
) -> list[str]:
    """
    用 pyannote 語者分離，把不同說話人的段落切開，各自輸出成一個音檔。

    參數：
      num_speakers : 說話人數（0 = 自動偵測）
      keep_overlap : 預設 False = 兩人同時說話的重疊片段直接捨棄
      min_segment  : 短於這個毫秒數的碎片不輸出（預設 200ms）
      name         : 輸出檔名前綴，留空 = 原檔名
      fmt          : 輸出格式（如 "wav"），留空 = 與原檔相同
    """
    _check_ffmpeg()

    in_path = Path(input_path)
    if not in_path.is_file():
        sys.exit(f"錯誤：找不到輸入檔 {in_path}")

    tok = _hf_token(token)
    if not tok:
        sys.exit("錯誤：找不到 Hugging Face token。\n\n" + _HF_HELP)

    try:
        import warnings
        with warnings.catch_warnings():
            # pyannote 匯入時會對 torchcodec 不可用發出長篇警告；
            # 我們用 pydub 解碼、以 waveform dict 傳入，不需要 torchcodec。
            warnings.simplefilter("ignore")
            import torch
            from pyannote.audio import Pipeline
    except ImportError:
        sys.exit("錯誤：缺少 pyannote.audio。請執行：\n"
                 "  .venv312\\Scripts\\python.exe -m pip install pyannote.audio")

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    _info("載入 pyannote 語者分離模型（第一次會下載，請稍候）…")
    try:
        pipe = Pipeline.from_pretrained(_DIAR_MODEL, token=tok)
    except TypeError:
        # 舊版 pyannote 用 use_auth_token 參數
        pipe = Pipeline.from_pretrained(_DIAR_MODEL, use_auth_token=tok)
    except Exception as e:
        sys.exit(f"錯誤：模型載入失敗：{e}\n\n"
                 f"最常見原因是還沒接受模型使用條款或 token 無效。\n\n{_HF_HELP}")
    if pipe is None:
        sys.exit("錯誤：模型載入失敗（回傳 None），通常是還沒在 Hugging Face "
                 "頁面接受使用條款。\n\n" + _HF_HELP)

    dev = detect_device(device)
    pipe.to(torch.device(dev))

    _info(f"讀取並解碼 {in_path.name} …")
    audio = _load_audio(in_path)
    total_ms = len(audio)
    # pyannote 吃 16kHz 單聲道；用 pydub 解碼再轉 tensor，
    # 完全繞過 torchaudio/torchcodec（在 ROCm 環境不可用）
    mono16 = audio.set_channels(1).set_frame_rate(16000).set_sample_width(2)
    waveform = torch.frombuffer(
        bytearray(mono16.raw_data), dtype=torch.int16
    ).float().unsqueeze(0) / 32768.0

    _info("分析說話人（這步最花時間）…")

    # pyannote 會分幾個步驟各自從 0 跑到 100%；對應到整體進度的不同區段，
    # 進度條才不會來回跳。沒列到的步驟很短、也不回報 total。
    spans = {"segmentation": (0, 25), "embeddings": (25, 95)}
    reached = [0.0]

    def hook(name, *args, total=None, completed=None, **kwargs):
        if not total or name not in spans:
            return
        lo, hi = spans[name]
        pct = lo + (hi - lo) * min(1.0, completed / total)
        reached[0] = max(reached[0], pct)      # GPU 失敗重跑時不倒退
        _progress(reached[0], name)

    def _run_diar():
        kw = {"hook": hook}
        if num_speakers and num_speakers > 0:
            kw["num_speakers"] = num_speakers
        return pipe({"waveform": waveform, "sample_rate": 16000}, **kw)

    try:
        result = _run_diar()
    except RuntimeError as e:
        # ROCm on Windows 的 MIOpen 對 InstanceNorm 有已知 bug
        # (miopenStatusUnknownError)，先停用 MIOpen 用 PyTorch 原生
        # 核心重試（仍走 GPU），不行再退回 CPU。
        if dev != "cuda" or "miopen" not in str(e).lower():
            raise
        _progress_end()
        _info("GPU 的 MIOpen 出錯（ROCm on Windows 已知問題），"
              "停用 MIOpen 後重試…")
        torch.backends.cudnn.enabled = False
        try:
            result = _run_diar()
        except RuntimeError:
            _progress_end()
            _info("GPU 仍然失敗，改用 CPU 重跑（較慢但穩定）…")
            pipe.to(torch.device("cpu"))
            result = _run_diar()
    _progress_end()
    # pyannote 4.x 回傳 DiarizeOutput 物件，3.x 直接回傳 Annotation
    diar = getattr(result, "speaker_diarization", result)

    # 整理成 說話人 -> [(start_ms, end_ms)]
    by_spk: dict[str, list] = {}
    for turn, _track, label in diar.itertracks(yield_label=True):
        s = max(0, int(turn.start * 1000))
        e = min(total_ms, int(turn.end * 1000))
        if e > s:
            by_spk.setdefault(label, []).append((s, e))
    if not by_spk:
        sys.exit("錯誤：沒有偵測到任何說話人。")

    labels = sorted(by_spk)
    _info(f"偵測到 {len(labels)} 位說話人。")

    # 找出「兩人以上同時說話」的重疊區，預設直接捨棄
    overlaps = []
    for i, a in enumerate(labels):
        for b in labels[i + 1:]:
            for s1, e1 in by_spk[a]:
                for s2, e2 in by_spk[b]:
                    s, e = max(s1, s2), min(e1, e2)
                    if e > s:
                        overlaps.append((s, e))
    overlaps = _merge_intervals(overlaps)
    overlap_ms = sum(e - s for s, e in overlaps)
    if overlaps and not keep_overlap:
        _info(f"重疊片段共 {overlap_ms / 1000:.1f}s，依設定捨棄。")

    ext = f".{fmt}" if fmt else in_path.suffix.lower()
    if ext not in SUPPORTED_OUT_EXTS:
        ext = ".mp3"

    outputs = []
    for i, label in enumerate(labels, 1):
        segs = _merge_intervals(by_spk[label])
        if overlaps and not keep_overlap:
            segs = _subtract_intervals(segs, overlaps)
        segs = [(s, e) for s, e in sorted(segs) if e - s >= min_segment]
        if not segs:
            _info(f"說話人 {i}（{label}）扣掉重疊後沒有可輸出的片段，跳過。")
            continue
        spk_audio = _concat_slices(audio, segs)
        out_path = out_dir / f"{name or in_path.stem}_speaker{i}{ext}"
        _export_audio(spk_audio, out_path, bitrate, lo=95)
        _info(f"說話人 {i}（{label}）：{len(segs)} 段，"
              f"共 {len(spk_audio) / 1000:.1f}s → {out_path.name}")
        outputs.append(str(out_path))

    _info(f"完成！輸出在 {out_dir}")
    return outputs


# --------------------------------------------------------------------------- #
# 功能 9：批次處理整個資料夾
# --------------------------------------------------------------------------- #
def batch_process(
    input_dir: str,
    output_dir: str,
    op: str = "pipeline",
    device: str = "auto",
    recursive: bool = False,
    silence_thresh: int = -40,
    min_silence_len: int = 500,
    model: str = "htdemucs",
) -> list[str]:
    """
    對資料夾內所有音/視訊檔執行指定操作。

    op:
      extract  : 影片轉音檔 (mp3)
      vocals   : 人聲分離 (輸出資料夾)
      trim     : 去靜音 (mp3)
      pipeline : 分離人聲 → 去靜音 (mp3)
    """
    in_dir = Path(input_dir)
    if not in_dir.is_dir():
        sys.exit(f"錯誤：找不到資料夾 {in_dir}")

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    pattern = "**/*" if recursive else "*"
    # extract 只找影片，其餘找所有媒體
    exts = VIDEO_EXTS if op == "extract" else MEDIA_EXTS
    files = sorted(p for p in in_dir.glob(pattern)
                   if p.is_file() and p.suffix.lower() in exts)

    if not files:
        sys.exit(f"在 {in_dir} 找不到可處理的檔案（{op}）。")

    _info(f"找到 {len(files)} 個檔案，開始批次 {op} …")
    outputs = []
    used = set()
    for i, f in enumerate(files, 1):
        _info(f"--- [{i}/{len(files)}] {f.name} ---")
        # 同一批裡主檔名相同的（a.mp4 和 a.mkv、不同子資料夾）不要互相覆蓋
        stem, k = f.stem, 2
        while stem.lower() in used:
            stem, k = f"{f.stem}_{k}", k + 1
        used.add(stem.lower())
        try:
            if op == "extract":
                out = extract_audio(str(f), str(out_dir / (stem + ".mp3")))
            elif op == "vocals":
                out = separate_vocals(str(f), str(out_dir),
                                      model=model, device=device, name=stem)
            elif op == "trim":
                out = trim_silence(str(f), str(out_dir / (stem + "_clean.mp3")),
                                   silence_thresh=silence_thresh,
                                   min_silence_len=min_silence_len)
            elif op == "pipeline":
                out = pipeline(str(f), str(out_dir / (stem + "_vocal_clean.mp3")),
                               model=model, device=device,
                               silence_thresh=silence_thresh,
                               min_silence_len=min_silence_len)
            else:
                sys.exit(f"錯誤：不支援的批次操作 {op}")
            outputs.append(out)
        except (SystemExit, Exception) as e:
            # 單一檔失敗（含損毀檔讓 pydub 丟出的例外）不中斷整批
            _info(f"  跳過 {f.name}：{e}")

    _info(f"批次完成，成功 {len(outputs)}/{len(files)} 個。輸出在 {out_dir}")
    return outputs


# --------------------------------------------------------------------------- #
# 整合流程：分離人聲 → 去靜音
# --------------------------------------------------------------------------- #
def pipeline(input_path: str, output_path: str, model: str = "htdemucs",
             silence_thresh: int = -40, min_silence_len: int = 500,
             device: str = "auto") -> str:
    """一次跑完：分離乾淨人聲 → 去除靜音，輸出成單一檔案。"""
    with tempfile.TemporaryDirectory() as tmp:
        # 中間檔用無損 WAV，整個流程只在最後輸出時編碼一次
        with _stage(0, 90):
            vocals = separate_vocals(input_path, tmp, model=model, mp3=False,
                                     device=device)
        with _stage(90, 100):
            return trim_silence(
                vocals, output_path,
                silence_thresh=silence_thresh,
                min_silence_len=min_silence_len,
            )


# --------------------------------------------------------------------------- #
# 自動組合：勾選多個功能，排好順序一次做完
# --------------------------------------------------------------------------- #
CHAIN_STEPS = ("cut", "vocals", "speakers", "trim", "normalize", "merge", "split")
# 進度條的比重：跑 AI 模型的步驟遠比其他步驟久
_CHAIN_WEIGHT = {"vocals": 10, "speakers": 10}
_CHAIN_LABEL = {
    "cut": "剪輯", "vocals": "人聲分離", "speakers": "分離說話人",
    "trim": "去靜音", "normalize": "音量標準化", "merge": "合併",
    "split": "分割", "encode": "輸出",
}


def chain_order(steps) -> list[str]:
    """
    把勾選的步驟排成合理的執行順序。

    - 剪輯最先：時間點是對著原始檔選的，先剪短後面也比較快。
    - 人聲分離早於去靜音 / 分離說話人：有背景音樂時兩者都判斷不準。
    - 標準化在去靜音之後：靜音會影響響度的量測。
    - 合併在標準化之後，各檔音量才會一致；但要分離說話人時必須先合併，
      否則每個檔案各自編號，同一個人在不同檔案裡號碼會不同。
    - 分割最後。
    """
    unknown = set(steps) - set(CHAIN_STEPS)
    if unknown:
        sys.exit(f"錯誤：不認得的步驟 {'、'.join(sorted(unknown))}，"
                 f"可用：{' '.join(CHAIN_STEPS)}")
    if "speakers" in steps:
        order = ("cut", "vocals", "merge", "speakers", "trim", "normalize",
                 "split")
    else:
        order = ("cut", "vocals", "trim", "normalize", "merge", "split")
    return [s for s in order if s in steps]


def _parse_cut_specs(specs, n_inputs: int) -> dict[int, dict]:
    """'2:keep:0:30-1:00,2:00-3:00' → {1: {"keep": ["0:30-1:00,…"]}}"""
    cuts = {}
    for spec in specs or []:
        num, _, rest = spec.partition(":")
        mode, _, ranges = rest.partition(":")
        if (not num.isdigit() or not 1 <= int(num) <= n_inputs
                or mode not in ("remove", "keep") or not ranges):
            sys.exit(f"錯誤：--cut 格式應為 第幾個檔:remove或keep:片段，"
                     f"例如 1:keep:0:30-1:00，收到 {spec!r}")
        cuts[int(num) - 1] = {mode: [ranges]}
    return cuts


def run_chain(
    input_paths: list[str],
    output_dir: str,
    steps: list[str],
    fmt: str = "mp3",
    bitrate: str = "320k",
    name: str = "",
    cuts: list[str] | None = None,
    device: str = "auto",
    model: str = "htdemucs",
    silence_thresh: int = -40,
    min_silence_len: int = 500,
    num_speakers: int = 2,
    token: str = "",
    norm_mode: str = "lufs",
    lufs: float = -16.0,
    peak_dbfs: float = -1.0,
    seconds: float = 300,
) -> list[str]:
    """
    依 chain_order() 的順序跑完多個步驟，輸出到資料夾。

    中間檔全部用無損 WAV 放在暫存資料夾，只在最後編碼一次。
    cuts 的格式見 _parse_cut_specs；沒有指定片段的檔案不剪。
    name 是輸出檔名前綴（多個輸入又沒有合併時，用各自的檔名）。
    """
    _check_ffmpeg()
    order = chain_order(steps)
    if not order:
        sys.exit("錯誤：至少要選一個步驟。")
    ext = "." + fmt.lstrip(".").lower()
    if ext not in SUPPORTED_OUT_EXTS:
        sys.exit(f"錯誤：不支援的輸出格式 {ext}，"
                 f"支援：{' '.join(SUPPORTED_OUT_EXTS)}")
    for p in input_paths:
        if not Path(p).is_file():
            sys.exit(f"錯誤：找不到輸入檔 {p}")
    cut_specs = _parse_cut_specs(cuts, len(input_paths))
    if "cut" in order and not cut_specs:
        _info("沒有指定要剪的片段，略過剪輯。")
        order.remove("cut")
    if "split" in order and seconds <= 0:
        sys.exit("錯誤：每段長度必須大於 0。")

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 目前手上的檔案：(路徑, 最後要用的檔名前綴)
    single = len(input_paths) == 1 or "merge" in order
    items = []
    for p in input_paths:
        stem = name if name and single else f"{Path(p).stem}_processed"
        k, base = 2, stem
        while not single and any(stem.lower() == n.lower() for _, n in items):
            stem, k = f"{base}_{k}", k + 1
        items.append((str(p), stem))

    # 分割會直接寫出成品，否則最後補一步編碼
    todo = order if order[-1] == "split" else order + ["encode"]
    _info("執行順序：" + " → ".join(_CHAIN_LABEL[s] for s in todo))
    total = sum(_CHAIN_WEIGHT.get(s, 1) for s in todo)
    done = 0
    results = []

    with tempfile.TemporaryDirectory() as tmp:
        for k, step in enumerate(todo, 1):
            _info(f"=== 步驟 {k}/{len(todo)}：{_CHAIN_LABEL[step]} ===")
            weight = _CHAIN_WEIGHT.get(step, 1)
            work = Path(tmp) / f"{k}"
            work.mkdir()
            nxt = []
            with _stage(100 * done / total, 100 * (done + weight) / total):
                if step == "merge":
                    if len(items) > 1:
                        out = merge_audio([p for p, _ in items],
                                          str(work / "merged.wav"))
                        items = [(out, name or "merged")]
                    done += weight
                    continue
                for i, (path, stem) in enumerate(items):
                    # 暫存檔用編號命名，不受原檔名的特殊字元與長度影響
                    dst = str(work / f"{i}.wav")
                    with _stage(100 * i / len(items),
                                100 * (i + 1) / len(items)):
                        if step == "cut":
                            if i in cut_specs:
                                path = cut_audio(path, dst, **cut_specs[i])
                        elif step == "vocals":
                            path = separate_vocals(
                                path, str(work), model=model, mp3=False,
                                device=device, name=str(i))
                        elif step == "trim":
                            path = trim_silence(
                                path, dst, silence_thresh=silence_thresh,
                                min_silence_len=min_silence_len)
                        elif step == "normalize":
                            path = normalize_audio(
                                path, dst, mode=norm_mode, lufs=lufs,
                                peak_dbfs=peak_dbfs)
                        elif step == "speakers":
                            for p in separate_speakers(
                                    path, str(work), num_speakers=num_speakers,
                                    device=device, token=token, name=str(i),
                                    fmt="wav"):
                                tail = Path(p).stem[len(str(i)):]
                                nxt.append((p, stem + tail))
                            continue
                        elif step == "split":
                            results += split_audio(
                                path, str(out_dir), seconds=seconds, fmt=fmt,
                                bitrate=bitrate, name=stem)
                        elif step == "encode":
                            results.append(convert_audio(
                                path, str(out_dir / f"{stem}{ext}"),
                                bitrate=bitrate))
                    nxt.append((path, stem))
            items = nxt
            done += weight

    _info(f"全部步驟完成！共輸出 {len(results)} 個檔案到 {out_dir}")
    return results


# --------------------------------------------------------------------------- #
# GPU 檢查
# --------------------------------------------------------------------------- #
def _gpu_report() -> None:
    """印出 PyTorch / GPU 狀態，方便確認 AMD ROCm 是否生效。"""
    try:
        import torch
    except ImportError:
        print("PyTorch 尚未安裝。")
        print("AMD 顯卡請執行 setup_amd_gpu.ps1 安裝 ROCm 版 PyTorch。")
        return

    print(f"torch 版本      : {torch.__version__}")
    hip = getattr(torch.version, "hip", None)
    cuda = getattr(torch.version, "cuda", None)
    print(f"ROCm/HIP 版本   : {hip}")
    print(f"CUDA 版本       : {cuda}")
    avail = torch.cuda.is_available()
    print(f"GPU 可用        : {avail}")
    if avail:
        for i in range(torch.cuda.device_count()):
            print(f"  [{i}] {torch.cuda.get_device_name(i)}")
        print("→ Demucs 會用 -d cuda 走 GPU 加速。")
    else:
        print("→ 目前只能用 CPU。AMD 顯卡請確認已照 setup_amd_gpu.ps1 安裝 ROCm 版 PyTorch，")
        print("  且顯卡驅動為 AMD 要求的版本 (PyTorch on Windows 7.2.1 需 26.2.2 以上)。")


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="音訊處理工具：人聲分離 / 去靜音 / 合併成 MP3",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # vocals
    p_v = sub.add_parser("vocals", help="分離人聲，去除背景雜音與音樂")
    p_v.add_argument("input", help="輸入音檔")
    p_v.add_argument("-o", "--output", default="separated",
                     help="輸出資料夾 (預設 separated/)")
    p_v.add_argument("-m", "--model", default="htdemucs",
                     help="Demucs 模型名稱 (預設 htdemucs)")
    p_v.add_argument("--wav", action="store_true",
                     help="輸出 wav 而非 mp3")
    p_v.add_argument("-d", "--device", default="auto",
                     choices=["auto", "cuda", "cpu"],
                     help="運算裝置：auto 自動偵測 / cuda 用 GPU(含AMD ROCm) / cpu")
    p_v.add_argument("--name", default="",
                     help="結果子資料夾名稱，預設為輸入檔名")

    # trim
    p_t = sub.add_parser("trim", help="去除無聲 / 空白片段")
    p_t.add_argument("input", help="輸入音檔")
    p_t.add_argument("-o", "--output", required=True,
                     help="輸出檔 (副檔名決定格式，例如 clean.mp3)")
    p_t.add_argument("--silence-thresh", type=int, default=-40,
                     help="靜音門檻 dBFS，越小越嚴格 (預設 -40)")
    p_t.add_argument("--min-silence-len", type=int, default=500,
                     help="連續靜音幾毫秒才移除 (預設 500)")
    p_t.add_argument("--keep-padding", type=int, default=100,
                     help="每段前後保留毫秒數 (預設 100)")

    # merge
    p_m = sub.add_parser("merge", help="合併多個音檔成一個 MP3")
    p_m.add_argument("inputs", nargs="+", help="多個輸入音檔 (依順序)")
    p_m.add_argument("-o", "--output", required=True, help="輸出 MP3 路徑")
    p_m.add_argument("--crossfade", type=int, default=0,
                     help="相鄰段落交叉淡化毫秒數 (預設 0)")
    p_m.add_argument("--bitrate", default="320k", help="MP3 位元率 (預設 320k)")

    # pipeline
    p_p = sub.add_parser("pipeline", help="分離人聲 → 去靜音 一次完成")
    p_p.add_argument("input", help="輸入音檔")
    p_p.add_argument("-o", "--output", required=True, help="輸出檔 (例如 out.mp3)")
    p_p.add_argument("-m", "--model", default="htdemucs", help="Demucs 模型")
    p_p.add_argument("--silence-thresh", type=int, default=-40)
    p_p.add_argument("--min-silence-len", type=int, default=500)
    p_p.add_argument("-d", "--device", default="auto",
                     choices=["auto", "cuda", "cpu"],
                     help="運算裝置：auto / cuda / cpu")

    # extract
    p_e = sub.add_parser("extract", help="影片轉音檔（抽出聲音）")
    p_e.add_argument("input", help="輸入影片檔")
    p_e.add_argument("-o", "--output", required=True,
                     help="輸出音檔 (.mp3 或 .wav)")
    p_e.add_argument("--bitrate", default="320k", help="MP3 位元率 (預設 320k)")

    # convert
    p_c = sub.add_parser("convert", help="音訊轉檔 (mp3/wav/flac/m4a/ogg/opus)")
    p_c.add_argument("input", help="輸入音檔或影片")
    p_c.add_argument("-o", "--output", required=True,
                     help="輸出檔，副檔名決定格式 (例如 out.flac)")
    p_c.add_argument("--bitrate", default="320k", help="有損格式位元率 (預設 320k)")

    # cut
    p_x = sub.add_parser("cut", help="剪輯：剪掉自選的時間片段，或只保留它們")
    p_x.add_argument("input", help="輸入音檔")
    p_x.add_argument("-o", "--output", required=True,
                     help="輸出檔 (副檔名決定格式，例如 cut.mp3)")
    g_x = p_x.add_mutually_exclusive_group(required=True)
    g_x.add_argument("--keep", action="append", metavar="START-END",
                     help="只保留這些片段，其餘剪掉（寫法同 --remove）")
    g_x.add_argument("--remove", action="append", metavar="START-END",
                     help="要剪掉的片段，可重複指定或用逗號分隔多段，"
                          "例如 --remove 0:30-1:00 --remove 2:10-2:45.5")

    # split
    p_s = sub.add_parser("split", help="分割音檔成多段")
    p_s.add_argument("input", help="輸入音檔")
    p_s.add_argument("-o", "--output", required=True, help="輸出資料夾")
    p_s.add_argument("--seconds", type=float, default=0,
                     help="每段長度（秒）")
    p_s.add_argument("--parts", type=int, default=0,
                     help="或等分成幾段（與 --seconds 擇一）")
    p_s.add_argument("--fmt", default="",
                     help="輸出格式（如 mp3），預設與原檔相同")
    p_s.add_argument("--bitrate", default="320k", help="有損格式位元率 (預設 320k)")
    p_s.add_argument("--name", default="",
                     help="輸出檔名前綴，預設為輸入檔名")

    # batch
    p_b = sub.add_parser("batch", help="批次處理整個資料夾")
    p_b.add_argument("input_dir", help="輸入資料夾")
    p_b.add_argument("-o", "--output", required=True, help="輸出資料夾")
    p_b.add_argument("--op", default="pipeline",
                     choices=["extract", "vocals", "trim", "pipeline"],
                     help="要執行的操作 (預設 pipeline)")
    p_b.add_argument("-d", "--device", default="auto",
                     choices=["auto", "cuda", "cpu"], help="運算裝置")
    p_b.add_argument("-r", "--recursive", action="store_true",
                     help="連同子資料夾一起處理")
    p_b.add_argument("--silence-thresh", type=int, default=-40)
    p_b.add_argument("--min-silence-len", type=int, default=500)
    p_b.add_argument("-m", "--model", default="htdemucs", help="Demucs 模型")

    # normalize
    p_n = sub.add_parser("normalize", help="音量標準化（LUFS 響度 或 峰值）")
    p_n.add_argument("input", help="輸入音檔")
    p_n.add_argument("-o", "--output", required=True,
                     help="輸出檔 (副檔名決定格式)")
    p_n.add_argument("--mode", default="lufs", choices=["lufs", "peak"],
                     help="lufs=響度標準化(預設) / peak=峰值標準化")
    p_n.add_argument("--lufs", type=float, default=-16.0,
                     help="目標響度 LUFS：串流 -14 / 通用 -16 / 廣播 -23 (預設 -16)")
    p_n.add_argument("--tp", type=float, default=-1.5,
                     help="真峰值上限 dBTP (預設 -1.5)")
    p_n.add_argument("--peak-dbfs", type=float, default=-1.0,
                     help="peak 模式的目標峰值 dBFS (預設 -1.0)")
    p_n.add_argument("--bitrate", default="320k", help="有損格式位元率 (預設 320k)")

    # speakers
    p_k = sub.add_parser("speakers", help="分離不同說話人（需 Hugging Face token）")
    p_k.add_argument("input", help="輸入音檔")
    p_k.add_argument("-o", "--output", required=True, help="輸出資料夾")
    p_k.add_argument("--speakers", type=int, default=2,
                     help="說話人數，0 = 自動偵測 (預設 2)")
    p_k.add_argument("-d", "--device", default="auto",
                     choices=["auto", "cuda", "cpu"], help="運算裝置")
    p_k.add_argument("--token", default="",
                     help="Hugging Face token（也可用 HF_TOKEN 環境變數或 .hf_token 檔）")
    p_k.add_argument("--keep-overlap", action="store_true",
                     help="保留兩人同時說話的重疊片段（預設捨棄）")
    p_k.add_argument("--min-segment", type=int, default=200,
                     help="短於這個毫秒數的碎片不輸出 (預設 200)")
    p_k.add_argument("--bitrate", default="320k", help="有損格式位元率 (預設 320k)")
    p_k.add_argument("--name", default="",
                     help="輸出檔名前綴，預設為輸入檔名")

    # chain
    p_h = sub.add_parser(
        "chain", help="選多個功能，自動排好順序一次做完")
    p_h.add_argument("inputs", nargs="+", help="一個或多個輸入檔")
    p_h.add_argument("-o", "--output", required=True, help="輸出資料夾")
    p_h.add_argument("--steps", required=True,
                     help="要做的功能，逗號分隔、順序不拘：" + ",".join(CHAIN_STEPS))
    p_h.add_argument("--cut", action="append", metavar="N:MODE:RANGES",
                     help="剪輯步驟的片段：第幾個檔:remove 或 keep:片段，"
                          "例如 1:keep:0:30-1:00,2:00-3:00")
    p_h.add_argument("--fmt", default="mp3", help="輸出格式 (預設 mp3)")
    p_h.add_argument("--bitrate", default="320k", help="有損格式位元率 (預設 320k)")
    p_h.add_argument("--name", default="", help="輸出檔名前綴")
    p_h.add_argument("-d", "--device", default="auto",
                     choices=["auto", "cuda", "cpu"], help="運算裝置")
    p_h.add_argument("-m", "--model", default="htdemucs", help="Demucs 模型")
    p_h.add_argument("--silence-thresh", type=int, default=-40)
    p_h.add_argument("--min-silence-len", type=int, default=500)
    p_h.add_argument("--speakers", type=int, default=2,
                     help="說話人數，0 = 自動偵測 (預設 2)")
    p_h.add_argument("--token", default="", help="Hugging Face token")
    p_h.add_argument("--mode", default="lufs", choices=["lufs", "peak"],
                     help="標準化方式 (預設 lufs)")
    p_h.add_argument("--lufs", type=float, default=-16.0)
    p_h.add_argument("--peak-dbfs", type=float, default=-1.0)
    p_h.add_argument("--seconds", type=float, default=300,
                     help="分割時每段長度（秒，預設 300）")

    # gpu
    sub.add_parser("gpu", help="檢查 GPU / PyTorch 是否可用")

    return parser


def main(argv=None) -> None:
    if argv is None:
        argv = sys.argv[1:]
    # 導向檔案或舊式主控台時編碼可能是 cp950，檔名裡有它沒有的字（’、emoji…）
    # 就會讓 print 丟例外、整個中斷；改成印不出來的字用 ? 代替。
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    # 隱藏入口：separate_vocals 用它在子程序裡跑 Demucs（不列在 --help）
    if argv and argv[0] == "_demucs":
        _demucs_entry(list(argv[1:]))
        return
    args = build_parser().parse_args(argv)

    if args.command == "gpu":
        _gpu_report()
    elif args.command == "vocals":
        separate_vocals(args.input, args.output, model=args.model,
                        mp3=not args.wav, device=args.device,
                        name=args.name)
    elif args.command == "trim":
        trim_silence(args.input, args.output,
                     silence_thresh=args.silence_thresh,
                     min_silence_len=args.min_silence_len,
                     keep_padding=args.keep_padding)
    elif args.command == "merge":
        merge_audio(args.inputs, args.output,
                    crossfade=args.crossfade, bitrate=args.bitrate)
    elif args.command == "pipeline":
        pipeline(args.input, args.output, model=args.model,
                 silence_thresh=args.silence_thresh,
                 min_silence_len=args.min_silence_len,
                 device=args.device)
    elif args.command == "extract":
        extract_audio(args.input, args.output, bitrate=args.bitrate)
    elif args.command == "convert":
        convert_audio(args.input, args.output, bitrate=args.bitrate)
    elif args.command == "cut":
        cut_audio(args.input, args.output, remove=args.remove,
                  keep=args.keep)
    elif args.command == "normalize":
        normalize_audio(args.input, args.output, mode=args.mode,
                        lufs=args.lufs, tp=args.tp,
                        peak_dbfs=args.peak_dbfs, bitrate=args.bitrate)
    elif args.command == "speakers":
        separate_speakers(args.input, args.output,
                          num_speakers=args.speakers, device=args.device,
                          token=args.token, keep_overlap=args.keep_overlap,
                          min_segment=args.min_segment, bitrate=args.bitrate,
                          name=args.name)
    elif args.command == "split":
        split_audio(args.input, args.output, seconds=args.seconds,
                    parts=args.parts, fmt=args.fmt, bitrate=args.bitrate,
                    name=args.name)
    elif args.command == "chain":
        run_chain(args.inputs, args.output,
                  [s.strip() for s in args.steps.split(",") if s.strip()],
                  fmt=args.fmt, bitrate=args.bitrate, name=args.name,
                  cuts=args.cut, device=args.device, model=args.model,
                  silence_thresh=args.silence_thresh,
                  min_silence_len=args.min_silence_len,
                  num_speakers=args.speakers, token=args.token,
                  norm_mode=args.mode, lufs=args.lufs,
                  peak_dbfs=args.peak_dbfs, seconds=args.seconds)
    elif args.command == "batch":
        batch_process(args.input_dir, args.output, op=args.op,
                      device=args.device, recursive=args.recursive,
                      silence_thresh=args.silence_thresh,
                      min_silence_len=args.min_silence_len,
                      model=args.model)


if __name__ == "__main__":
    main()
