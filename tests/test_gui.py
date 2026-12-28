# -*- coding: utf-8 -*-
"""gui.py 的測試：視窗全程隱藏，對話框換成記錄用的假函式。"""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_audio_tool import make_audio

import audio_tool
import gui


class Gui(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.dialogs = []
        for name in ("showinfo", "showwarning", "showerror", "askyesno"):
            p = mock.patch.object(
                gui.messagebox, name,
                lambda *a, _n=name, **k: self.dialogs.append((_n, a)) or True)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(gui, "CONFIG_FILE", self.dir / "settings.json")
        p.start()
        self.addCleanup(p.stop)
        self.app = self.new_app()

    def new_app(self):
        root = gui.TkinterDnD.Tk() if gui._DND else gui.tk.Tk()
        root.withdraw()
        root.bell = lambda *a, **k: None
        app = gui.App(root)
        app._notify_done = lambda: None

        def close():
            try:
                root.destroy()
            except gui.tk.TclError:
                pass
        self.addCleanup(close)
        return app

    def wav(self, name, seconds=6):
        p = self.dir / name
        p.parent.mkdir(exist_ok=True)
        make_audio(seconds).export(p, format="wav").close()
        return p

    def wait(self, cond, timeout=40):
        end = time.time() + timeout
        while not cond():
            self.assertLess(time.time(), end, "等待逾時")
            self.app.root.update()
            time.sleep(0.01)

    def commands(self, op, **options):
        """選好操作後按開始，回傳會執行的命令（不真的執行）。"""
        app, got = self.app, []
        app.op_var.set(gui.T("op_" + op))
        app._on_op_change()
        for k, v in options.items():
            getattr(app, k).set(v)
        with mock.patch.object(app, "_start_cmds",
                               lambda cmds, *a: got.extend(cmds)), \
                mock.patch.object(gui, "has_hf_token", lambda: True):
            app._run()
        return got

    def test_output_names_never_collide(self):
        self.app.out_var.set(str(self.dir / "o"))
        for d in ("x", "y"):
            self.app._add_path(str(self.wav(f"{d}/same.wav", 1)))
        for op in ("extract", "convert", "trim", "pipeline", "normalize"):
            with self.subTest(op=op):
                outs = {c[c.index("-o") + 1] for c in self.commands(op)}
                self.assertEqual(len(outs), 2)
        for op in ("vocals", "split", "speakers"):
            with self.subTest(op=op):
                names = {a for c in self.commands(op) for a in c
                         if a.startswith("--name=")}
                self.assertEqual(names, {"--name=same", "--name=same_2"})

    def test_options_reach_the_command(self):
        self.app.out_var.set(str(self.dir / "o"))
        self.app._add_path(str(self.wav("a.wav", 1)))
        cmd, = self.commands("trim", th_var="-55", ms_var="800", fmt_var="flac")
        args = audio_tool.build_parser().parse_args(cmd[2:])
        self.assertEqual((args.silence_thresh, args.min_silence_len), (-55, 800))
        self.assertTrue(args.output.endswith("a_clean.flac"))
        cmd, = self.commands("vocals", fmt_var="wav")
        self.assertTrue(audio_tool.build_parser().parse_args(cmd[2:]).wav)
        self.assertEqual(self.commands("trim", th_var="abc"), [])
        self.assertEqual(self.dialogs[-1][0], "showwarning")

    def test_drop_folder_keeps_media_only(self):
        self.wav("d/a.wav", 1)
        (self.dir / "d" / "cover.jpg").write_bytes(b"x")
        self.app._on_drop(SimpleNamespace(data="{%s}" % (self.dir / "d").as_posix()))
        self.assertEqual([Path(f).name for f in self.app.files], ["a.wav"])

    def test_settings_survive_restart_and_language_switch(self):
        app = self.app
        app.op_var.set(gui.T("op_split"))
        app.seg_var.set("7")
        app.step_vars["merge"].set(True)
        app.norm_var.set(gui.T("norm_b23"))
        app.lang_var.set("English")
        app._on_lang_change()
        self.assertEqual((app._op(), app.seg_var.get()), ("split", "7"))
        app._on_close()
        self.app = self.new_app()
        self.assertEqual(self.app.lang, "en")
        self.assertEqual(self.app._options()["norm"], "b23")
        self.assertEqual(self.app._steps(), ["merge"])
        self.assertEqual((self.app._op(), self.app.seg_var.get()), ("split", "7"))

    def test_chain_commands(self):
        self.app.out_var.set(str(self.dir / "o"))
        for d in ("x", "y"):
            self.app._add_path(str(self.wav(f"{d}/same.wav", 1)))
        self.assertEqual(self.commands("chain"), [])        # 沒勾任何功能
        self.assertEqual(self.dialogs[-1][0], "showwarning")
        for step in ("split", "trim"):
            self.app.step_vars[step].set(True)
        cmds = self.commands("chain", th_var="-50", seg_var="2")
        args = [audio_tool.build_parser().parse_args(c[2:]) for c in cmds]
        self.assertEqual([a.name for a in args],
                         ["same_processed", "same_processed_2"])
        self.assertEqual((args[0].silence_thresh, args[0].seconds), (-50, 120))
        self.app.step_vars["merge"].set(True)
        cmd, = self.commands("chain")
        self.assertEqual(len(audio_tool.build_parser().parse_args(cmd[2:]).inputs), 2)
        self.assertIn(" → ".join(gui.T("st_" + s) for s in ("trim", "merge", "split")),
                      self.app.order_lbl.cget("text"))

    def finish_editor(self, action):
        """等自動組合開出來的剪輯視窗載入完，再對它做 action。"""
        ed = self.app.chain_editor
        self.wait(lambda: ed.peaks is not None or ed.load_error)
        action(ed)

    def test_chain_with_cut_end_to_end(self):
        app = self.app
        app.out_var.set(str(self.dir / "o"))
        for n in ("a.wav", "b.wav"):
            app._add_path(str(self.wav(n)))
        for step in ("cut", "merge"):
            app.step_vars[step].set(True)
        app.fmt_var.set("wav")
        app.op_var.set(gui.T("op_chain"))
        app._on_op_change()
        app._run()

        def keep_two_seconds(ed):
            ed.mode_var.set("keep")
            ed.segs = [(1, 2), (4, 5)]
            ed._export()
        self.finish_editor(keep_two_seconds)
        self.assertFalse(app.running)
        self.finish_editor(lambda ed: ed._export())         # 第二個檔不剪
        self.assertTrue(app.running)
        self.wait(lambda: not app.running)
        self.assertEqual(self.dialogs, [])
        self.assertAlmostEqual(
            audio_tool._media_duration(self.dir / "o" / "merged.wav"), 8, delta=0.02)

    def test_chain_cancel_in_editor(self):
        self.app.out_var.set(str(self.dir / "o"))
        self.app._add_path(str(self.wav("a.wav")))
        self.app.step_vars["cut"].set(True)
        self.app.op_var.set(gui.T("op_chain"))
        self.app._run()
        self.finish_editor(lambda ed: ed._close())
        self.assertIsNone(self.app.chain_editor)
        self.assertFalse(self.app.running)

    def test_editor_result_length(self):
        ed = self.editor()
        ed.segs = [(1, 3), (2, 4)]
        ed.mode_var.set("remove")
        self.assertAlmostEqual(ed._result_len(), 3, delta=0.05)
        ed.mode_var.set("keep")
        self.assertAlmostEqual(ed._result_len(), 3)
        ed.mode_var.set("remove")
        ed.segs = [(0, ed.duration)]
        ed._export()
        self.assertTrue(ed.winfo_exists())
        self.assertEqual(self.dialogs[-1][0], "showwarning")

    def test_real_run(self):
        self.app.out_var.set(str(self.dir / "o"))
        self.app._add_path(str(self.wav("a.wav")))
        self.app.op_var.set(gui.T("op_trim"))
        self.app._on_op_change()
        self.app._run()
        self.wait(lambda: not self.app.running)
        self.assertTrue((self.dir / "o" / "a_clean.mp3").is_file())
        self.assertEqual(self.dialogs, [])
        self.assertEqual(self.app.last_out, self.dir / "o")

    def editor(self, seconds=6):
        ed = gui.CutEditor(self.app, str(self.wav("e.wav", seconds)), self.dir)
        ed.withdraw()
        self.wait(lambda: ed.peaks is not None or ed.load_error)
        self.assertIsNone(ed.load_error)
        ed.canvas.winfo_width = lambda: 750
        ed.canvas.winfo_height = lambda: 150
        return ed

    def test_fmt_time(self):
        self.assertEqual(gui.fmt_time(59.97), "1:00.0")
        self.assertEqual(gui.fmt_time(83.456, 2), "1:23.46")
        self.assertEqual(gui.fmt_time(3723.4), "1:02:03.4")

    def test_editor_zoom(self):
        ed = self.editor(20)
        self.assertAlmostEqual(ed.duration, 20, delta=0.05)
        before = ed._x2t(300)
        ed._on_wheel(SimpleNamespace(delta=120, x=300))
        self.assertAlmostEqual(ed._x2t(300), before, places=6)
        for _ in range(40):
            ed._on_wheel(SimpleNamespace(delta=120, x=300))
        self.assertAlmostEqual(ed.view[1] - ed.view[0], ed.MIN_VIEW)
        self.assertAlmostEqual(ed._t2x(ed._x2t(123)), 123, places=6)
        ed._on_scrollbar("moveto", "1.0")
        self.assertAlmostEqual(ed.view[1], ed.duration)
        for _ in range(40):
            ed._on_wheel(SimpleNamespace(delta=-120, x=10))
        self.assertAlmostEqual(ed.view[1] - ed.view[0], ed.duration)

    def test_editor_keeps_list_when_busy(self):
        ed = self.editor()
        ed.sel = (1, 2)
        ed._add_seg()
        self.app.running = True
        ed._export()
        self.app.running = False
        self.assertTrue(ed.winfo_exists())
        self.assertEqual(ed.segs, [(1, 2)])


if __name__ == "__main__":
    unittest.main()
