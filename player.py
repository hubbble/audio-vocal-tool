# -*- coding: utf-8 -*-
"""
剪輯視窗用的播放器：從已解碼的 PCM 檔播放指定的時間片段，並回報播到哪裡。

不用 ffplay 的原因：它對影片只能跳到前一個關鍵影格，會從選取點之前好幾秒
開始播，也沒辦法知道目前播到第幾秒。這裡直接照取樣點讀資料，起訖都是準的。

Windows 用系統內建的 waveOut（不需要額外套件）；其他系統退回 ffplay，
但餵的是已經切好的 WAV，所以起訖一樣準確，只有播放位置是用時鐘估的。
"""
import ctypes
import os
import subprocess
import tempfile
import threading
import time
import wave

RATE = 44100
CHANNELS = 2
FRAME = CHANNELS * 2            # 16-bit
_BUF_FRAMES = RATE // 10        # 每個緩衝區 100ms
_BUF_COUNT = 4


class PlayerError(Exception):
    pass


class Player:
    def __init__(self, pcm_path):
        self.path = pcm_path
        self._stop = threading.Event()
        self._thread = None
        self._pos = None
        self._ranges = []

    @property
    def playing(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def position(self):
        """目前播到原始檔的第幾秒；還沒播過是 None。"""
        return self._pos

    def play(self, ranges):
        """依序播放多個 (開始秒, 結束秒)，中間無縫接起來。"""
        self.stop()
        total = os.path.getsize(self.path) // FRAME
        self._ranges = []
        for a, b in ranges:
            a, b = max(0, round(a * RATE)), min(total, round(b * RATE))
            if b > a:
                self._ranges.append((a, b))
        if not self._ranges:
            return
        self._pos = self._ranges[0][0] / RATE
        self._stop.clear()
        if os.name == "nt":
            target, args = self._run_waveout, (_WaveOut(),)
        else:
            target, args = self._run_ffplay, ()
        self._thread = threading.Thread(target=target, args=args, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None

    def _source_time(self, played: int) -> float:
        """已播放的影格數 → 對應到原始檔的秒數。"""
        for a, b in self._ranges:
            if played < b - a:
                return (a + played) / RATE
            played -= b - a
        return self._ranges[-1][1] / RATE

    def _chunks(self, f):
        for a, b in self._ranges:
            f.seek(a * FRAME)
            left = b - a
            while left > 0:
                data = f.read(min(left, _BUF_FRAMES) * FRAME)
                if not data:
                    break
                left -= len(data) // FRAME
                yield data

    def _run_waveout(self, out):
        try:
            with open(self.path, "rb") as f:
                chunks = self._chunks(f)
                more = True
                while not self._stop.is_set():
                    while more and out.has_room():
                        data = next(chunks, None)
                        if data is None:
                            more = False
                        else:
                            out.write(data)
                    self._pos = self._source_time(out.played_frames())
                    if not more and out.idle():
                        break
                    time.sleep(0.01)
        finally:
            out.close()

    def _run_ffplay(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "play.wav")
            with open(self.path, "rb") as f, wave.open(path, "wb") as w:
                w.setnchannels(CHANNELS)
                w.setsampwidth(2)
                w.setframerate(RATE)
                for data in self._chunks(f):
                    w.writeframesraw(data)
            try:
                proc = subprocess.Popen(
                    ["ffplay", "-v", "error", "-nodisp", "-autoexit", path],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL)
            except OSError:
                return
            begin = time.monotonic()
            while proc.poll() is None and not self._stop.is_set():
                self._pos = self._source_time(
                    int((time.monotonic() - begin) * RATE))
                time.sleep(0.02)
            if proc.poll() is None:
                proc.terminate()


# ------------------------------------------------------------ Windows waveOut
class _WAVEFORMATEX(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("wFormatTag", ctypes.c_uint16), ("nChannels", ctypes.c_uint16),
                ("nSamplesPerSec", ctypes.c_uint32),
                ("nAvgBytesPerSec", ctypes.c_uint32),
                ("nBlockAlign", ctypes.c_uint16),
                ("wBitsPerSample", ctypes.c_uint16), ("cbSize", ctypes.c_uint16)]


class _WAVEHDR(ctypes.Structure):
    _fields_ = [("lpData", ctypes.c_void_p), ("dwBufferLength", ctypes.c_uint32),
                ("dwBytesRecorded", ctypes.c_uint32), ("dwUser", ctypes.c_size_t),
                ("dwFlags", ctypes.c_uint32), ("dwLoops", ctypes.c_uint32),
                ("lpNext", ctypes.c_void_p), ("reserved", ctypes.c_size_t)]


class _MMTIME(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("wType", ctypes.c_uint32), ("value", ctypes.c_uint32),
                ("pad", ctypes.c_uint32)]


class _WaveOut:
    """waveOut 的最小包裝；open 之後只在播放執行緒裡使用。"""
    _DONE = 1
    _TIME_SAMPLES = 2
    _TIME_BYTES = 4

    def __init__(self):
        self.lib = ctypes.WinDLL("winmm")
        self.handle = ctypes.c_void_p()
        fmt = _WAVEFORMATEX(1, CHANNELS, RATE, RATE * FRAME, FRAME, 16, 0)
        rc = self.lib.waveOutOpen(
            ctypes.byref(self.handle), ctypes.c_uint32(0xFFFFFFFF),
            ctypes.byref(fmt), ctypes.c_size_t(0), ctypes.c_size_t(0),
            ctypes.c_uint32(0))
        if rc:
            raise PlayerError(f"waveOutOpen {rc}")
        self.queued = []        # [(header, 資料)]，資料要留著直到播完

    def _call(self, name, hdr):
        return getattr(self.lib, name)(self.handle, ctypes.byref(hdr),
                                       ctypes.sizeof(hdr))

    def _reap(self):
        while self.queued and self.queued[0][0].dwFlags & self._DONE:
            self._call("waveOutUnprepareHeader", self.queued.pop(0)[0])

    def has_room(self) -> bool:
        self._reap()
        return len(self.queued) < _BUF_COUNT

    def idle(self) -> bool:
        self._reap()
        return not self.queued

    def write(self, data: bytes):
        buf = ctypes.create_string_buffer(data, len(data))
        hdr = _WAVEHDR(ctypes.addressof(buf), len(data))
        if (self._call("waveOutPrepareHeader", hdr)
                or self._call("waveOutWrite", hdr)):
            raise PlayerError("waveOutWrite")
        self.queued.append((hdr, buf))

    def played_frames(self) -> int:
        t = _MMTIME(self._TIME_SAMPLES)
        self.lib.waveOutGetPosition(self.handle, ctypes.byref(t),
                                    ctypes.sizeof(t))
        return t.value // FRAME if t.wType == self._TIME_BYTES else t.value

    def close(self):
        self.lib.waveOutReset(self.handle)
        for hdr, _ in self.queued:
            self._call("waveOutUnprepareHeader", hdr)
        self.queued.clear()
        self.lib.waveOutClose(self.handle)
