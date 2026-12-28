# -*- coding: utf-8 -*-
"""
audio_tool.py 的測試（不需要 GPU，也不跑 AI 模型）。

  .venv312\\Scripts\\python.exe -m unittest discover tests
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
from pydub import AudioSegment
from pydub.silence import detect_nonsilent

import audio_tool


def make_audio(seconds, rate=44100, channels=2, width=2, seed=0):
    """忽大忽小的雜訊，中間夾著長短不一的靜音。"""
    rng = np.random.default_rng(seed)
    n = int(seconds * rate)
    gain = np.repeat(rng.choice([0, 0.003, 0.01, 0.3], int(seconds * 4) + 1),
                     rate // 4 + 1)[:n]
    data = rng.uniform(-1, 1, (n, channels)) * gain[:, None]
    raw = (data * (2 ** (8 * width - 1) - 1)).astype(f"<i{width}").tobytes()
    return AudioSegment(raw, frame_rate=rate, channels=channels,
                        sample_width=width)


def probe(path, entry):
    return subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", entry, "-of", "csv=p=0",
         str(path)], capture_output=True, text=True).stdout.strip()


class DetectNonsilent(unittest.TestCase):
    def test_same_as_pydub(self):
        cases = [(44100, 2, 2), (48000, 1, 2), (22050, 2, 4), (11025, 1, 4)]
        for seed, (rate, ch, width) in enumerate(cases):
            audio = make_audio(12.347, rate, ch, width, seed)
            for min_len, thresh in ((500, -40), (333, -45), (1000, -30)):
                with self.subTest(rate=rate, ch=ch, width=width, m=min_len):
                    self.assertEqual(
                        audio_tool._detect_nonsilent(audio, min_len, thresh),
                        detect_nonsilent(audio, min_len, thresh, 10))

    def test_all_silent_none_silent_and_short(self):
        silent = AudioSegment.silent(3000, 44100)
        self.assertEqual(audio_tool._detect_nonsilent(silent, 500, -40), [])
        loud = make_audio(3, seed=1)
        self.assertEqual(audio_tool._detect_nonsilent(loud, 500, -120),
                         [[0, 3000]])
        self.assertEqual(audio_tool._detect_nonsilent(loud[:200], 500, -40),
                         [[0, 200]])


class Chain(unittest.TestCase):
    def test_order(self):
        order = audio_tool.chain_order
        self.assertEqual(order(["split", "merge", "normalize", "trim", "vocals", "cut"]),
                         ["cut", "vocals", "trim", "normalize", "merge", "split"])
        self.assertEqual(order(audio_tool.CHAIN_STEPS),
                         ["cut", "vocals", "merge", "speakers", "trim",
                          "normalize", "split"])
        with self.assertRaises(SystemExit):
            order(["nope"])

    def test_nested_stage_progress(self):
        seen = []
        with mock.patch.object(audio_tool, "_is_tty", lambda: False), \
                mock.patch("builtins.print", lambda *a, **k: seen.append(a[0])):
            with audio_tool._stage(50, 100), audio_tool._stage(0, 50):
                audio_tool._progress(0)
                audio_tool._progress(100)
            audio_tool._progress(100)
            audio_tool._progress_end()
        self.assertEqual(seen, [f"[progress] {n}" for n in (50, 75, 100)])


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def wav(self, name, **kw):
        p = self.dir / name
        make_audio(kw.pop("seconds", 6), **kw).export(p, format="wav").close()
        return p

    def test_split_special_names(self):
        for name in ("[MV] a.wav", "100% b.wav", "{c}.wav"):
            with self.subTest(name=name):
                out = audio_tool.split_audio(
                    str(self.wav(name)), str(self.dir / "o"), seconds=2)
                self.assertGreaterEqual(len(out), 3)
                for p in out:
                    self.assertTrue(Path(p).is_file(), p)

    def test_split_ignores_old_segments(self):
        src, out = str(self.wav("a.wav")), str(self.dir / "o")
        many = audio_tool.split_audio(src, out, seconds=1)
        few = audio_tool.split_audio(src, out, seconds=3)
        self.assertLess(len(few), len(many))

    def test_every_format_mono_and_stereo(self):
        for ch in (1, 2):
            src = self.wav(f"s{ch}.wav", channels=ch, seconds=2)
            for ext in audio_tool.SUPPORTED_OUT_EXTS:
                with self.subTest(ext=ext, ch=ch):
                    for fn, tag in ((audio_tool.convert_audio, "c"),
                                    (audio_tool.normalize_audio, "n")):
                        out = self.dir / f"{tag}{ch}{ext}"
                        fn(str(src), str(out))
                        self.assertGreater(len(AudioSegment.from_file(out)), 1800)

    def test_trim_every_format(self):
        src = self.wav("a.wav")
        for ext in audio_tool.SUPPORTED_OUT_EXTS:
            with self.subTest(ext=ext):
                out = self.dir / f"t{ext}"
                audio_tool.trim_silence(str(src), str(out))
                self.assertGreater(audio_tool._media_duration(out), 0.5)

    def test_24bit_wav_stays_24bit(self):
        src = self.wav("a.wav", width=4, seconds=2)
        audio_tool.normalize_audio(str(src), str(self.dir / "n.wav"))
        self.assertEqual(probe(self.dir / "n.wav", "stream=codec_name"),
                         "pcm_s24le")
        src = self.wav("b.wav", seconds=2)
        audio_tool.convert_audio(str(src), str(self.dir / "c.wav"))
        self.assertEqual(probe(self.dir / "c.wav", "stream=codec_name"),
                         "pcm_s16le")

    def test_same_file_is_refused(self):
        src = self.wav("a.wav", seconds=1)
        before = src.read_bytes()
        with self.assertRaisesRegex(SystemExit, "同一個檔案"):
            audio_tool.convert_audio(str(src), str(src))
        self.assertEqual(src.read_bytes(), before)

    def test_merge_and_cut_length(self):
        a, b = self.wav("a.wav", seconds=2), self.wav("b.wav", seconds=3)
        out = audio_tool.merge_audio([str(a), str(b)], str(self.dir / "m.mp3"))
        self.assertAlmostEqual(audio_tool._media_duration(out), 5, delta=0.1)
        out = audio_tool.cut_audio(str(b), str(self.dir / "x.wav"), ["0:01-0:02"])
        self.assertAlmostEqual(audio_tool._media_duration(out), 2, delta=0.01)

    def test_name_outside_console_codepage(self):
        src = self.wav("a\u2019\U0001f600.wav", seconds=1)
        env = dict(os.environ, PYTHONIOENCODING="cp950")
        r = subprocess.run(
            [sys.executable, audio_tool.__file__, "convert", str(src),
             "-o", str(self.dir / "o.mp3")], capture_output=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_cut_keep(self):
        src = str(self.wav("b.wav", seconds=5))
        out = audio_tool.cut_audio(src, str(self.dir / "k.wav"),
                                   keep=["0:03-0:04", "0:01-0:02,0:01.5-0:02.5"])
        got, full = AudioSegment.from_file(out), AudioSegment.from_file(src)
        self.assertEqual(got.raw_data,
                         full[1000:2500].raw_data + full[3000:4000].raw_data)
        for kw in ({}, {"keep": ["1-2"], "remove": ["1-2"]}, {"keep": ["8-9"]}):
            with self.assertRaises(SystemExit):
                audio_tool.cut_audio(src, str(self.dir / "z.wav"), **kw)

    def test_chain_speakers_after_merge(self):
        """順序、檔名與中間格式；語者模型用假的代替。"""
        calls = []

        def fake(path, out_dir, name, fmt, **kw):
            calls.append(audio_tool._media_duration(path))
            outs = []
            for i in (1, 2):
                p = Path(out_dir) / f"{name}_speaker{i}.{fmt}"
                make_audio(4, seed=i).export(p, format="wav").close()
                outs.append(str(p))
            return outs
        files = [str(self.wav(f"{n}.wav", seconds=3)) for n in "ab"]
        with mock.patch.object(audio_tool, "separate_speakers", fake):
            out = audio_tool.run_chain(
                files, str(self.dir / "o"), ["split", "speakers", "merge", "cut"],
                fmt="mp3", name="n", cuts=["2:keep:0-1"], seconds=2)
        self.assertAlmostEqual(calls[0], 4, delta=0.02)     # 3 秒 + 保留 1 秒
        self.assertEqual({Path(p).name for p in out},
                         {f"n_speaker{i}_{k:03d}.mp3" for i in (1, 2) for k in (0, 1)})

    def test_batch_same_stem_and_broken_file(self):
        src = self.dir / "in"
        src.mkdir()
        for ext in ("wav", "flac"):
            make_audio(3).export(src / f"a.{ext}", format=ext).close()
        (src / "broken.mp3").write_bytes(b"not audio")
        out = audio_tool.batch_process(str(src), str(self.dir / "o"), op="trim")
        self.assertEqual(sorted(Path(p).name for p in out),
                         ["a_2_clean.mp3", "a_clean.mp3"])


if __name__ == "__main__":
    unittest.main()
