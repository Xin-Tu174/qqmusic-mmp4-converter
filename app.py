"""QQ 音乐 mmp4 → MP3 批量转换器（GUI + CLI）

图形界面：双击启动。
命令行：
    app.py 文件1 文件夹1 …            带文件启动，自动加入输入列表
    app.py --cli <文件/文件夹…> [--outdir D] [--bitrate 320k] [--jobs 3] [--no-tags]
"""
import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import core

VERSION = "1.1.0"
TITLE = "QQ音乐 mmp4 → MP3 批量转换器 v" + VERSION
BITRATES = ["320k", "256k", "192k", "128k"]


def settings_path():
    return os.path.join(core.data_dir(), "settings.json")


def load_settings():
    defaults = {"outdir_mode": "same", "outdir": "", "bitrate": "320k",
                "overwrite": True, "jobs": core.default_jobs(), "write_tags": True}
    try:
        with open(settings_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            defaults.update({k: v for k, v in data.items() if k in defaults})
    except (OSError, ValueError):
        pass
    return defaults


def save_settings(data):
    try:
        with open(settings_path(), "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass


class App(tk.Tk):
    def __init__(self, initial_files=()):
        tk.Tk.__init__(self)
        self.title(TITLE)
        self.geometry("1000x680")
        self.minsize(860, 580)

        self.settings = load_settings()
        self.files = []
        self.iid_map = {}
        self.results = []
        self.results_lock = threading.Lock()
        self.stop_flag = threading.Event()
        self.log_queue = queue.Queue()
        self.ui_queue = queue.Queue()
        self.workers = []
        self.converter = None
        self.done_count = 0
        self.ok_count = 0
        self.fail_count = 0

        self._build_ui()
        self._apply_settings()
        self._poll_queues()
        self.after(150, self._startup_check)
        if initial_files:
            self.add_paths(list(initial_files))

    # ------------------------------------------------------------ UI
    def _build_ui(self):
        pad = {"padx": 8, "pady": 4}

        header = ttk.Frame(self)
        header.pack(fill="x", **pad)
        ttk.Label(header, text="QQ音乐 mmp4 → MP3 批量转换器",
                  font=("Microsoft YaHei UI", 13, "bold")).pack(side="left")
        ttk.Label(header, text="  v" + VERSION, foreground="#888").pack(side="left")
        self.env_label = ttk.Label(header, text="正在检查环境…", foreground="#666")
        self.env_label.pack(side="right")

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True, **pad)

        left = ttk.LabelFrame(body, text="输入端 · 待转换文件（.mmp4 / .mgg / .mflac）")
        left.pack(side="left", fill="both", expand=True, padx=(0, 6))

        bar = ttk.Frame(left)
        bar.pack(fill="x", padx=6, pady=6)
        ttk.Button(bar, text="添加文件…", command=self.pick_files).pack(side="left")
        ttk.Button(bar, text="添加文件夹…", command=self.pick_folder).pack(side="left", padx=4)
        ttk.Button(bar, text="移除选中", command=self.remove_selected).pack(side="left")
        ttk.Button(bar, text="清空", command=self.clear_list).pack(side="left", padx=4)

        tree_wrap = ttk.Frame(left)
        tree_wrap.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        self.tree = ttk.Treeview(tree_wrap, columns=("name", "status", "note"),
                                 show="headings", selectmode="extended")
        self.tree.heading("name", text="文件")
        self.tree.heading("status", text="状态")
        self.tree.heading("note", text="标签 / 说明")
        self.tree.column("name", width=330, anchor="w")
        self.tree.column("status", width=110, anchor="w")
        self.tree.column("note", width=250, anchor="w")
        yscroll = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=yscroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        yscroll.pack(side="right", fill="y")
        self.tree.tag_configure("ok", foreground="#0a7a26")
        self.tree.tag_configure("fail", foreground="#c02626")
        self.tree.tag_configure("busy", foreground="#1a5fb4")
        self.tree.bind("<Double-1>", self._open_selected_result)

        right = ttk.LabelFrame(body, text="输出端")
        right.pack(side="right", fill="y", padx=(6, 0))

        self.mode_var = tk.StringVar(value="same")
        ttk.Radiobutton(right, text="与源文件同目录", value="same", variable=self.mode_var,
                        command=self._on_mode).pack(anchor="w", padx=10, pady=(8, 2))
        ttk.Radiobutton(right, text="指定输出目录：", value="custom", variable=self.mode_var,
                        command=self._on_mode).pack(anchor="w", padx=10, pady=(2, 2))
        dirrow = ttk.Frame(right)
        dirrow.pack(fill="x", padx=10)
        self.outdir_var = tk.StringVar()
        self.outdir_entry = ttk.Entry(dirrow, textvariable=self.outdir_var, width=28)
        self.outdir_entry.pack(side="left", fill="x", expand=True)
        self.outdir_btn = ttk.Button(dirrow, text="…", width=3, command=self.pick_outdir)
        self.outdir_btn.pack(side="left", padx=(4, 0))
        ttk.Button(right, text="打开输出目录", command=self.open_outdir).pack(anchor="w",
                                                                            padx=10, pady=6)

        ttk.Separator(right).pack(fill="x", padx=10, pady=6)

        opt = ttk.Frame(right)
        opt.pack(fill="x", padx=10)
        ttk.Label(opt, text="MP3 码率").grid(row=0, column=0, sticky="w", pady=3)
        self.bitrate_var = tk.StringVar(value=self.settings["bitrate"])
        ttk.Combobox(opt, textvariable=self.bitrate_var, values=BITRATES, width=8,
                     state="readonly").grid(row=0, column=1, sticky="w", padx=6)
        ttk.Label(opt, text="并发数").grid(row=1, column=0, sticky="w", pady=3)
        self.jobs_var = tk.StringVar(value=str(self.settings["jobs"]))
        ttk.Combobox(opt, textvariable=self.jobs_var, values=["1", "2", "3", "4", "6"],
                     width=8, state="readonly").grid(row=1, column=1, sticky="w", padx=6)

        self.write_tags_var = tk.BooleanVar(value=self.settings["write_tags"])
        ttk.Checkbutton(right, text="写入 ID3 标签（.lrc / 文件名）",
                        variable=self.write_tags_var).pack(anchor="w", padx=10, pady=(8, 2))
        self.overwrite_var = tk.BooleanVar(value=self.settings["overwrite"])
        ttk.Checkbutton(right, text="目标同名 MP3 已存在时覆盖",
                        variable=self.overwrite_var).pack(anchor="w", padx=10, pady=(2, 2))

        ttk.Label(right, justify="left", foreground="#666",
                  text="提示：需保持 QQ 音乐已登录运行，\n程序从进程内存读取登录令牌换取\n解密密钥，全程本机完成。"
                  ).pack(anchor="w", padx=10, pady=(10, 4))

        ttk.Separator(right).pack(fill="x", padx=10, pady=6)

        self.start_btn = ttk.Button(right, text="开始转换", command=self.start)
        self.start_btn.pack(fill="x", padx=10, pady=(2, 4))
        self.stop_btn = ttk.Button(right, text="停止", command=self.stop, state="disabled")
        self.stop_btn.pack(fill="x", padx=10, pady=(0, 8))
        ttk.Button(right, text="关于", command=self.show_about).pack(fill="x", padx=10,
                                                                   pady=(0, 8))

        bottom = ttk.Frame(self)
        bottom.pack(fill="both", padx=8, pady=(0, 8))
        self.progress = ttk.Progressbar(bottom, mode="determinate")
        self.progress.pack(fill="x")
        self.status_label = ttk.Label(bottom, text="就绪")
        self.status_label.pack(anchor="w", pady=(2, 4))
        log_wrap = ttk.Frame(bottom)
        log_wrap.pack(fill="both", expand=True)
        self.log_text = tk.Text(log_wrap, height=9, wrap="word", state="disabled",
                                font=("Consolas", 9))
        self.log_text.pack(side="left", fill="both", expand=True)
        logscroll = ttk.Scrollbar(log_wrap, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=logscroll.set)
        logscroll.pack(side="right", fill="y")

    def _apply_settings(self):
        self.mode_var.set(self.settings.get("outdir_mode", "same"))
        self.outdir_var.set(self.settings.get("outdir", ""))
        self._on_mode()

    def _on_mode(self):
        state = "normal" if self.mode_var.get() == "custom" else "disabled"
        self.outdir_entry.configure(state=state)
        self.outdir_btn.configure(state=state)

    def show_about(self):
        messagebox.showinfo(
            "关于",
            "QQ音乐 mmp4 → MP3 批量转换器 v%s\n\n"
            "支持 .mmp4 / .mgg / .mflac（musicex 加密容器）\n"
            "解密：qmunlock（MIT）  转码：FFmpeg + libmp3lame\n"
            "数据目录：%s\n\n"
            "仅供对自己已购买或已下载的本地文件做格式转换。" % (VERSION, core.data_dir()))

    # ------------------------------------------------------------ 环境
    def _startup_check(self):
        def work():
            ok, msg = core.check_environment()
            self._ui(lambda: self._env_done(ok, msg))
        threading.Thread(target=work, daemon=True).start()

    def _env_done(self, ok, msg):
        self.env_label.configure(text="● " + msg,
                                 foreground="#0a7a26" if ok else "#c02626")
        self.log("环境检查" + ("通过：" if ok else "未通过：") + msg)

    # ------------------------------------------------------------ 列表
    def add_paths(self, paths):
        found = core.collect_files(paths)
        added = 0
        for path in found:
            if path in self.files:
                continue
            self.files.append(path)
            iid = self.tree.insert("", "end", values=(os.path.basename(path), "等待中", ""))
            self.iid_map[path] = iid
            added += 1
        if added:
            self.log("已加入 %d 个文件，共 %d 个待转换。" % (added, len(self.files)))
        elif found:
            self.log("这些文件已经在列表里了。")
        else:
            self.log("没有发现可转换的文件（支持 .mmp4 / .mgg / .mflac）。")
        self._refresh_status()

    def pick_files(self):
        paths = filedialog.askopenfilenames(
            title="选择要转换的加密音频",
            filetypes=[("QQ音乐加密音频", "*.mmp4 *.mgg *.mflac"), ("所有文件", "*.*")])
        if paths:
            self.add_paths(list(paths))

    def pick_folder(self):
        folder = filedialog.askdirectory(title="选择包含加密音频的文件夹")
        if folder:
            self.add_paths([folder])

    def pick_outdir(self):
        folder = filedialog.askdirectory(title="选择输出目录")
        if folder:
            self.outdir_var.set(folder)
            self.mode_var.set("custom")
            self._on_mode()

    def remove_selected(self):
        for iid in self.tree.selection():
            for path, mapped in list(self.iid_map.items()):
                if mapped == iid:
                    if path in self.files:
                        self.files.remove(path)
                    del self.iid_map[path]
                    break
            self.tree.delete(iid)
        self._refresh_status()

    def clear_list(self):
        if any(w.is_alive() for w in self.workers):
            messagebox.showinfo(TITLE, "正在转换中，请先停止。")
            return
        self.files = []
        self.iid_map = {}
        with self.results_lock:
            self.results = []
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.progress.configure(value=0, maximum=1)
        self._refresh_status()

    def _set_row(self, path, status, tag="", note=None):
        iid = self.iid_map.get(path)
        if not iid:
            return
        values = list(self.tree.item(iid, "values"))
        name = values[0] if values else os.path.basename(path)
        old_note = values[2] if len(values) > 2 else ""
        self.tree.item(iid, values=(name, status, old_note if note is None else note),
                       tags=(tag,) if tag else ())

    def _refresh_status(self):
        text = "共 %d 个文件" % len(self.files)
        if self.done_count:
            text += "，已处理 %d，成功 %d，失败 %d" % (self.done_count, self.ok_count,
                                                       self.fail_count)
        self.status_label.configure(text=text)

    def _open_selected_result(self, _event=None):
        sel = self.tree.selection()
        if not sel:
            return
        for path, iid in self.iid_map.items():
            if iid == sel[0]:
                with self.results_lock:
                    results = list(self.results)
                for res in results:
                    if res.path == path and res.out_path and os.path.exists(res.out_path):
                        subprocess.Popen(["explorer", "/select,", res.out_path])
                        return

    # ------------------------------------------------------------ 队列
    def log(self, message):
        self.log_queue.put(message)

    def _ui(self, fn):
        self.ui_queue.put(fn)

    def _poll_queues(self):
        try:
            while True:
                fn = self.ui_queue.get_nowait()
                try:
                    fn()
                except Exception:
                    pass
        except queue.Empty:
            pass
        try:
            while True:
                message = self.log_queue.get_nowait()
                self.log_text.configure(state="normal")
                self.log_text.insert("end", message + "\n")
                self.log_text.see("end")
                self.log_text.configure(state="disabled")
        except queue.Empty:
            pass
        self.after(100, self._poll_queues)

    # ------------------------------------------------------------ 转换
    def _collect_outdir(self):
        if self.mode_var.get() == "custom":
            outdir = self.outdir_var.get().strip()
            if not outdir:
                return None, "请选择输出目录，或改用“与源文件同目录”。"
            return outdir, ""
        return "", ""

    def start(self):
        if any(w.is_alive() for w in self.workers):
            return
        if not self.files:
            messagebox.showinfo(TITLE, "请先添加要转换的文件。")
            return
        outdir, err = self._collect_outdir()
        if err:
            messagebox.showwarning(TITLE, err)
            return
        if outdir:
            try:
                os.makedirs(outdir, exist_ok=True)
            except OSError as exc:
                messagebox.showerror(TITLE, "输出目录不可用：%s" % exc)
                return

        jobs = int(self.jobs_var.get() or 1)
        bitrate = self.bitrate_var.get()
        write_tags = self.write_tags_var.get()
        overwrite = self.overwrite_var.get()
        self.settings = {"outdir_mode": self.mode_var.get(), "outdir": self.outdir_var.get(),
                         "bitrate": bitrate, "overwrite": overwrite, "jobs": jobs,
                         "write_tags": write_tags}
        save_settings(self.settings)

        with self.results_lock:
            self.results = []
        self.done_count = self.ok_count = self.fail_count = 0
        self.stop_flag.clear()
        self.progress.configure(value=0, maximum=len(self.files))
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        for path in self.files:
            self._set_row(path, "等待中", "", note="")
        self.log("=" * 62)
        self.log("开始转换 %d 个文件（并发 %d，码率 %s，ID3 %s）"
                 % (len(self.files), jobs, bitrate, "开" if write_tags else "关"))

        try:
            self.converter = core.Converter(bitrate=bitrate, write_tags=write_tags,
                                            log=self.log)
        except Exception as exc:
            self._batch_failed("初始化失败：%s" % exc)
            return

        pending = list(enumerate(self.files, 1))
        lock = threading.Lock()
        self.workers = []
        for _ in range(min(jobs, len(pending))):
            t = threading.Thread(target=self._worker,
                                 args=(pending, lock, outdir, overwrite, len(self.files)),
                                 daemon=True)
            self.workers.append(t)
            t.start()
        threading.Thread(target=self._watch_workers, args=(len(self.files),),
                         daemon=True).start()

    def stop(self):
        self.stop_flag.set()
        self.log("已请求停止：正在处理的文件会先完成…")
        self.stop_btn.configure(state="disabled")

    def _worker(self, pending, lock, outdir, overwrite, total):
        while True:
            with lock:
                if not pending or self.stop_flag.is_set():
                    return
                index, path = pending.pop(0)
            label = "[%d/%d]" % (index, total)
            self._ui(lambda p=path, lb=label: (self._set_row(p, "转换中…", "busy"),
                                              self.status_label.configure(
                                                  text="%s 正在处理 %s"
                                                  % (lb, os.path.basename(p)))))
            self.log("%s %s" % (label, os.path.basename(path)))
            target_dir = outdir or os.path.dirname(path)
            result = self.converter.convert_one(path, target_dir, overwrite=overwrite,
                                                label=label)
            with self.results_lock:
                self.results.append(result)
                self.done_count += 1
                if result.ok:
                    self.ok_count += 1
                else:
                    self.fail_count += 1
                done = self.done_count
            if result.ok:
                note = core.tags_summary(result.tags) if result.tags else result.message
                self._ui(lambda p=path, n=note: self._set_row(p, "完成", "ok", n))
                self.log("%s   ✓ %s" % (label, os.path.basename(result.out_path or "")))
            else:
                msg = (result.message or "未知错误").replace("\n", " ")
                self._ui(lambda p=path, m=msg: self._set_row(p, "失败", "fail", m))
                self.log("%s   ✗ %s" % (label, msg))
            self._ui(lambda v=done: (self.progress.configure(value=v),
                                     self._refresh_status()))

    def _watch_workers(self, total):
        while any(w.is_alive() for w in self.workers):
            threading.Event().wait(0.2)
        if self.stop_flag.is_set() and self.done_count < total:
            self.log("已停止：%d 个完成，%d 个未处理。"
                     % (self.done_count, total - self.done_count))
        self._ui(lambda: self._batch_done(total))

    def _batch_done(self, total):
        self.start_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")
        self.log("-" * 62)
        self.log("结束：成功 %d 个，失败 %d 个。"
                 % (self.ok_count, self.fail_count))
        self._refresh_status()
        if self.fail_count:
            messagebox.showwarning(TITLE, "完成，但有 %d 个文件失败。\n详情见日志区。"
                                   % self.fail_count)
        elif self.done_count:
            messagebox.showinfo(TITLE, "全部完成，共 %d 个文件。" % self.ok_count)

    def _batch_failed(self, message):
        self.start_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")
        self.log(message)
        messagebox.showerror(TITLE, message)

    def open_outdir(self):
        if self.mode_var.get() == "custom" and self.outdir_var.get().strip():
            target = self.outdir_var.get().strip()
        elif self.files:
            target = os.path.dirname(self.files[0])
        else:
            target = core.app_dir()
        try:
            os.makedirs(target, exist_ok=True)
            subprocess.Popen(["explorer", target])
        except OSError as exc:
            messagebox.showerror(TITLE, "无法打开：%s" % exc)


# ---------------------------------------------------------------- CLI
def run_cli(argv):
    if sys.stdout is not None:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    else:
        log_path = os.path.join(core.data_dir(), "cli.log")
        fh = open(log_path, "a", encoding="utf-8", buffering=1)
        sys.stdout = fh
        sys.stderr = fh

    import argparse
    ap = argparse.ArgumentParser(description="批量解密 QQ 音乐 mmp4 并转 MP3")
    ap.add_argument("inputs", nargs="+", help="文件或目录")
    ap.add_argument("--outdir", default="", help="输出目录（默认与源文件同目录）")
    ap.add_argument("--bitrate", default="320k")
    ap.add_argument("--jobs", type=int, default=core.default_jobs())
    ap.add_argument("--no-tags", action="store_true", help="不写入 ID3 标签")
    args = ap.parse_args(argv)

    files = core.collect_files(args.inputs)
    if not files:
        print("没有找到可转换的文件")
        return 2
    conv = core.Converter(bitrate=args.bitrate, write_tags=not args.no_tags,
                          log=lambda m: print("   " + m))
    import threading
    pending = list(enumerate(files, 1))
    lock = threading.Lock()
    stats = {"ok": 0, "fail": 0}
    stats_lock = threading.Lock()

    def worker(idx):
        while True:
            with lock:
                if not pending:
                    return
                index, path = pending.pop(0)
            label = "[%d/%d]" % (index, len(files))
            print("%s %s" % (label, os.path.basename(path)))
            r = conv.convert_one(path, args.outdir or os.path.dirname(path), label=label)
            with stats_lock:
                if r.ok:
                    stats["ok"] += 1
                else:
                    stats["fail"] += 1
            print("%s   %s %s" % (label, "OK" if r.ok else "FAIL",
                                  os.path.basename(r.out_path or "") if r.ok else r.message))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(max(1, args.jobs))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    print("完成：成功 %d，失败 %d" % (stats["ok"], stats["fail"]))
    return 0 if stats["fail"] == 0 else 1


def main():
    argv = sys.argv[1:]
    if argv and argv[0] in ("--version", "-V"):
        print("QQMusicMP3 " + VERSION)
        return
    if argv and argv[0] == "--cli":
        sys.exit(run_cli(argv[1:]))
    auto = "--auto" in argv
    initial = [a for a in argv if not a.startswith("--") and os.path.exists(a)]
    window = App(initial_files=initial)
    if auto and initial:
        # 把文件拖到快捷方式/exe 上时，直接开跑
        window.after(1200, window.start)
    window.mainloop()


if __name__ == "__main__":
    main()